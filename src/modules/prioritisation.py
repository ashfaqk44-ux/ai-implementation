"""M2 Response prioritisation (gap 7; design v4.4, section 2).

A reasoning module, not an agent: one structured LLM call, no loop, and it never writes to
Pixxi. Agents 2 and 3 call it and put the result in their own note or reminder, which C4
commits as usual.

- Code computes the facts: hours since the lead arrived, days since its last update and since
  the last human activity, reminder count, source, data layer, the score from Agent 2, and the
  assigned real estate agent's workload (number of active leads).
- The LLM judges: priority tier (urgent, standard, low), contact window in hours, a short
  rationale, and optionally a reassignment *suggestion* (a human decides; the system never
  reassigns).
- Code enforces the window bounds of each tier (TIER_WINDOWS) and drops a reassignment
  suggestion when workload is unknown. Every adjustment is recorded in the result.

With `m2_enabled = false` (settings), M2 returns the baseline (standard tier, the configured
baseline window, no LLM call). The evaluation compares runs with and without M2 this way.

The LLM sees facts only: no name, contact details, nationality, gender or agent identity.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.config import Settings, get_settings
from src.llm.service import LLMService, load_prompt
from src.pixxi.models import PIXXI_TZ, Lead

MODULE_ID = "m2_prioritisation"
PROMPT_NAME = "m2_prioritisation_v1"

Tier = Literal["urgent", "standard", "low"]
# Contact window allowed per tier, in hours (inclusive). Urgent matches the evaluation target
# of 4 hours or less for high-intent leads; the 24 to 72 hour baseline falls in standard/low.
TIER_WINDOWS: dict[str, tuple[int, int]] = {"urgent": (1, 4), "standard": (4, 24), "low": (24, 168)}


class PriorityInputs(BaseModel):
    """The facts M2 reasons over. Built by code (see priority_inputs)."""

    lead_id: int
    client_type: str | None = None  # BUY | RENT
    source: str | None = None
    layer: int = 1  # 1 = portal hypothesis, 2 = confirmed profile
    score: int | None = Field(default=None, ge=0, le=100)  # from Agent 2
    score_confidence: Literal["low", "medium", "high"] | None = None
    intent: Literal["high", "medium", "low", "unknown"] = "unknown"
    hours_since_created: float | None = None
    days_since_updated: float | None = None
    days_since_human_activity: float | None = None
    reminder_count: int | None = None
    dormant: bool = False
    agent_active_leads: int | None = None  # workload of the assigned real estate agent; None = unknown


class PriorityAssessment(BaseModel):
    """What the LLM returns (structured output)."""

    tier: Tier
    contact_within_hours: int = Field(description="Recommended contact window in hours from now")
    rationale: str = Field(description="2-3 sentences naming the facts used")
    reassignment_suggestion: str | None = Field(
        default=None, description="Only if the assigned agent's workload makes a delay likely; a suggestion "
                                  "for a human manager, never an instruction")


class PriorityResult(BaseModel):
    """M2 output for the calling agent: the assessment plus how it was produced."""

    module_id: str = MODULE_ID
    source: Literal["llm", "baseline"]
    tier: Tier
    contact_within_hours: int
    rationale: str
    reassignment_suggestion: str | None = None
    adjustments: list[str] = Field(default_factory=list)  # what code changed in the LLM answer
    inputs: PriorityInputs
    prompt: str | None = None
    model: str | None = None

    def as_decision(self) -> dict[str, Any]:
        """Compact form for a note's `decision` field."""
        return {"priority_tier": self.tier, "contact_within_hours": self.contact_within_hours,
                "priority_source": self.source, "reassignment_suggested": self.reassignment_suggestion is not None}


def _hours(since: datetime | None, now: datetime) -> float | None:
    return None if since is None else round((now - since).total_seconds() / 3600, 1)


def priority_inputs(lead: Lead, *, score: int | None = None, score_confidence: str | None = None,
                    intent: str = "unknown", layer: int = 1, last_human_activity: datetime | None = None,
                    agent_active_leads: int | None = None, dormancy_days: int = 30,
                    now: datetime | None = None) -> PriorityInputs:
    """Compute M2's facts from a lead. Uses no personal fields."""
    now = now or datetime.now(PIXXI_TZ)
    human = _hours(last_human_activity, now)
    updated = _hours(lead.updateTime, now)
    recency_hours = human if human is not None else updated  # human activity wins when known
    return PriorityInputs(
        lead_id=lead.id,
        client_type=lead.clientType,
        source=lead.clientSource,
        layer=layer,
        score=score,
        score_confidence=score_confidence,
        intent=intent,
        hours_since_created=_hours(lead.createTime, now),
        days_since_updated=None if updated is None else round(updated / 24, 1),
        days_since_human_activity=None if human is None else round(human / 24, 1),
        reminder_count=lead.reminderCount,
        dormant=recency_hours is not None and recency_hours / 24 > dormancy_days,
        agent_active_leads=agent_active_leads,
    )


def agent_workload(tools: Any, agent_id: int | None) -> int | None:
    """Active leads assigned to one real estate agent (Pixxi has no workload endpoint;
    api_findings check 6). Reads every active lead page, so call it once per run."""
    if agent_id is None:
        return None
    return sum(1 for lead in tools.iter_leads(status="ACTIVE") if lead.agentId == agent_id)


def enforce_rules(assessment: PriorityAssessment, inputs: PriorityInputs) -> tuple[PriorityAssessment, list[str]]:
    """Code guardrails on the LLM answer. Returns the corrected assessment and what changed."""
    changes: list[str] = []
    low, high = TIER_WINDOWS[assessment.tier]
    window = assessment.contact_within_hours
    if not low <= window <= high:
        clamped = min(max(window, low), high)
        changes.append(f"window {window} h is outside {assessment.tier} ({low}-{high} h); set to {clamped} h")
        window = clamped
    suggestion = (assessment.reassignment_suggestion or "").strip() or None
    if suggestion and inputs.agent_active_leads is None:
        changes.append("reassignment suggestion dropped: workload unknown")
        suggestion = None
    return assessment.model_copy(update={"contact_within_hours": window,
                                         "reassignment_suggestion": suggestion}), changes


class ResponsePrioritisation:
    module_id = MODULE_ID

    def __init__(self, llm: LLMService | None = None, settings: Settings | None = None):
        self.llm = llm
        self.settings = settings or get_settings()
        self.prompt = load_prompt(PROMPT_NAME)

    def assess(self, inputs: PriorityInputs, *, run_id: str, llm: Any = None, scenario_id: str | None = None,
               tracer: Any = None) -> PriorityResult:
        """One assessment. `llm` is the calling agent's traced LLM service (so the call is
        traced under that agent); `tracer` records M2's result as a decision event."""
        if not self.settings.m2_enabled:
            result = PriorityResult(source="baseline", tier="standard",
                                    contact_within_hours=self.settings.m2_baseline_window_hours,
                                    rationale="M2 disabled: baseline window for every lead.", inputs=inputs)
        else:
            llm = llm or self.llm
            if llm is None:
                raise RuntimeError("M2 needs an LLM service when m2_enabled is true")
            answer, record = llm.structured(self.prompt, {"facts": inputs.model_dump(mode="json"),
                                                          "tiers": TIER_WINDOWS},
                                            PriorityAssessment, run_id=run_id, agent_id=MODULE_ID,
                                            scenario_id=scenario_id)
            answer, changes = enforce_rules(answer, inputs)
            result = PriorityResult(source="llm", tier=answer.tier, contact_within_hours=answer.contact_within_hours,
                                    rationale=answer.rationale.strip(),
                                    reassignment_suggestion=answer.reassignment_suggestion,
                                    adjustments=changes, inputs=inputs, prompt=record.prompt, model=record.model)
        if tracer is not None:
            tracer.emit("decision", name=MODULE_ID,
                        payload={"source": result.source, "tier": result.tier,
                                 "contact_within_hours": result.contact_within_hours,
                                 "reassignment_suggested": result.reassignment_suggestion is not None,
                                 "adjustments": result.adjustments, "rationale": result.rationale})
        return result

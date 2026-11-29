"""Agent 2 Scoring and re-prioritisation (gap 6; design v4.4, section 2).

Scores a lead 0-100 from its Layer 1 profile (M1) and re-scores when a Layer 2 profile
(Agent 1) appears, then asks M2 for the priority tier and contact window. Runs on ADD_LEADS
after M1, and on ADD_LEAD_NOTE after Agent 1 (rules in src/orchestrator/policy.py).
Built on the shared loop (src/agents/loop.py).

- perceive (code): portal facts (no identity, contact or protected attributes, no assigned
  agent details), the Layer 1 and Layer 2 profiles (from this run's state when M1 or Agent 1
  just ran, else from their notes), days since the last human activity, and its own last score.
- precheck (code): abstain without an LLM call if there is no Layer 1 profile, or nothing new
  since the last score.
- reason (LLM): may read the enquired listing, contact/viewing logs, the assigned agent's
  workload or its earlier score; then proposes score, confidence, intent and factors.
- check (code): score 0-100; 1-6 factors; no factor may use nationality, gender or similar
  attributes; Layer 1 alone cannot give high confidence; with Layer 2 the intent must match the
  confirmed intent (Layer 2 weighs more); score and intent must not contradict each other.
- act: M2 gives tier and contact window (one retry; without M2 the score is still written).
  One note with score and priority; for an urgent lead also one reminder for the assigned real
  estate agent at the end of the contact window. C4 commits both.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agents.base import AgentResult, ReminderRequest
from src.agents.loop import NO_REASON, BaseAgent, LoopContext, ReadOption
from src.agents.reads import contact_and_viewing_logs, enquired_listing
from src.audit.note import LEAD_UPDATE_SEEN, AgentNote, parse_message, seen_update_time
from src.audit.privacy import redact
from src.modules.prioritisation import PriorityResult, ResponsePrioritisation, agent_workload, priority_inputs
from src.modules.profile_bootstrap import BOOTSTRAP_IDS, portal_facts
from src.pixxi.models import PIXXI_TZ

AGENT_ID = "agent_2_scoring"
PROMPT_NAME = "agent_2_scoring_v1"
QUALIFICATION_ID = "agent_1_qualification"
# Whole words only, so "mortgage" or "international" do not match.
PROTECTED = re.compile(r"\b(nationality|nationals?|gender|male|female|religion|religious|ethnic\w*|race|"
                       r"birth\w*|age|aged)\b", re.IGNORECASE)


class Factor(BaseModel):
    factor: str = Field(description="Short fact used, e.g. 'confirmed cash buyer'")
    effect: Literal["raises", "lowers"]
    weight: Literal["small", "medium", "large"]


class ScoreProposal(BaseModel):
    score: int = Field(description="0 (no chance) to 100 (ready to transact now)")
    confidence: Literal["low", "medium", "high"]
    intent: Literal["high", "medium", "low", "unknown"]
    factors: list[Factor] = Field(description="1 to 6 factors that moved the score")
    headline: str = Field(description="One line, max 90 characters")


def check_score(p: ScoreProposal, layer: int, confirmed_intent: str | None) -> list[str]:
    """Code checks of a proposed score."""
    problems = []
    if not 0 <= p.score <= 100:
        problems.append(f"score {p.score} is outside 0-100")
    if not 1 <= len(p.factors) <= 6:
        problems.append("give 1 to 6 factors")
    for f in p.factors:
        if PROTECTED.search(f.factor):
            problems.append(f"factor {f.factor!r} uses a protected attribute; scoring must not use it")
    if layer < 2 and p.confidence == "high":
        problems.append("only unconfirmed Layer 1 data is available: confidence cannot be high")
    if layer >= 2 and confirmed_intent not in (None, "unknown") and p.intent != confirmed_intent:
        problems.append(f"the confirmed Layer 2 intent is {confirmed_intent}; use it (Layer 2 weighs more)")
    if p.intent == "high" and p.score < 40:
        problems.append("high intent with a score below 40 is contradictory")
    if p.intent == "low" and p.score > 70:
        problems.append("low intent with a score above 70 is contradictory")
    return problems


# -- read menu -------------------------------------------------------------------------------

def _workload(tools: Any, ctx: LoopContext) -> dict:
    count = agent_workload(tools, ctx.facts["_lead"].agentId)
    ctx.facts["_workload"] = count
    return {"assigned_agent_active_leads": count}


def _earlier_score(tools: Any, ctx: LoopContext) -> dict:
    earlier = ctx.facts.get("_earlier")
    return {"earlier_score": earlier.decision if earlier else None,
            "written": earlier.timestamp.isoformat() if earlier else None}


class ScoringAgent(BaseAgent[ScoreProposal]):
    agent_id = AGENT_ID
    Proposal = ScoreProposal
    PROMPT_NAME = PROMPT_NAME
    read_menu = {
        "enquired_listing": ReadOption(
            "The listing the lead enquired about and the code check of its price against the budget",
            enquired_listing),
        "contact_and_viewing_logs": ReadOption(
            "Calls, messages and viewings the real estate agent logged (text masked)", contact_and_viewing_logs),
        "assigned_agent_workload": ReadOption(
            "How many active leads the assigned real estate agent has (for the priority)", _workload),
        "earlier_score": ReadOption("This agent's previous score of the lead, if any", _earlier_score),
    }

    def __init__(self, llm=None, settings=None, prioritisation: ResponsePrioritisation | None = None,
                 clock=None):
        super().__init__(llm, settings)
        self.m2 = prioritisation or ResponsePrioritisation(llm, settings)
        # "now" for recency and M2's timing facts; the evaluation harness sets the batch reference time.
        self.clock = clock or (lambda: datetime.now(PIXXI_TZ))

    def perceive(self, ctx: LoopContext) -> None:
        lead = ctx.tools.find_lead(ctx.lead_id)
        if lead is None:
            ctx.facts = {"_missing": True}
            return
        layer1 = layer2 = earlier = None
        layer1_at = layer2_at = None
        last_human = None
        for log in ctx.tools.iter_activity_logs(ctx.lead_id):
            note = parse_message(log.message)
            if note is None:
                if log.createTime and (last_human is None or log.createTime > last_human):
                    last_human = log.createTime
            elif note.agent_id in BOOTSTRAP_IDS:
                layer1, layer1_at = note.decision, note.timestamp
            elif note.agent_id == QUALIFICATION_ID:
                layer2, layer2_at = note.decision, note.timestamp
            elif note.agent_id == AGENT_ID:
                earlier = note
        # A profile made earlier in this run is newer than anything in Pixxi (not committed yet).
        fresh = False
        if ctx.state.get("layer") == 2 and ctx.state.get("profile"):
            layer2, fresh = ctx.state["profile"], True
        elif ctx.state.get("layer") == 1 and ctx.state.get("profile"):
            layer1, fresh = ctx.state["profile"], True
        layer = 2 if layer2 else (1 if layer1 else 0)
        latest_profile_at = max((t for t in (layer1_at, layer2_at) if t is not None), default=None)
        portal = portal_facts(lead)
        portal["portal_notes"] = redact(portal.get("portal_notes"), [lead.name]) or None
        now = self.clock()
        ctx.facts = {
            "client_type": lead.clientType,
            "layer": layer,
            "portal_facts": portal,
            "layer1_profile": layer1,
            "layer2_profile": layer2,
            "days_since_human_activity": None if last_human is None else round((now - last_human).days, 0),
            "reminder_count": lead.reminderCount,
            # underscore keys are for code only and are not sent to the LLM
            "_lead": lead, "_client_name": lead.name, "_earlier": earlier, "_last_human": last_human,
            "_tolerance": getattr(self.settings, "budget_tolerance", 0.10), "_workload": None, "_now": now,
            "_new_input": fresh or earlier is None or (latest_profile_at is not None
                                                       and latest_profile_at > earlier.timestamp),
        }

    def precheck(self, ctx: LoopContext) -> str | None:
        if ctx.facts.get("_missing"):
            return f"lead {ctx.lead_id} not found"
        if ctx.facts["layer"] < 1:
            return "no Layer 1 profile yet (M1 has not run)"
        if not ctx.facts["_new_input"]:
            return "no new profile since the last score"
        return None

    def loop_variables(self, ctx: LoopContext) -> dict[str, Any]:
        visible = {k: v for k, v in ctx.facts.items() if not k.startswith("_")}
        return {**super().loop_variables(ctx), "facts": visible}

    def check(self, ctx: LoopContext, proposal: ScoreProposal) -> list[str]:
        layer2 = ctx.facts.get("layer2_profile") or {}
        return check_score(proposal, ctx.facts["layer"], layer2.get("intent_level"))

    def act(self, ctx: LoopContext, proposal: ScoreProposal, reason: str) -> AgentResult:
        lead = ctx.facts["_lead"]
        priority: PriorityResult | None = None
        inputs = priority_inputs(
            lead, score=proposal.score, score_confidence=proposal.confidence, intent=proposal.intent,
            layer=ctx.facts["layer"], last_human_activity=ctx.facts["_last_human"],
            agent_active_leads=ctx.facts["_workload"],
            dormancy_days=getattr(self.settings, "dormancy_days", 30), now=ctx.facts["_now"])

        def call_m2() -> None:
            nonlocal priority
            priority = self.m2.assess(inputs, run_id=ctx.run_id, llm=ctx.llm, scenario_id=ctx.scenario_id,
                                      tracer=ctx.tracer)

        m2_error = self._retry(call_m2, ctx, "M2 prioritisation")

        headline = re.sub(r"\s+", " ", proposal.headline).strip().rstrip(".")[:90]
        summary = f"Score {proposal.score} ({proposal.confidence} confidence)"
        if priority is not None:
            summary += f" · {priority.tier}, contact within {priority.contact_within_hours} h"
        summary += f": {headline}"
        decision = {"score": proposal.score, "confidence": proposal.confidence, "intent": proposal.intent,
                    "layer": ctx.facts["layer"],
                    "factors": [f.model_dump() for f in proposal.factors]}
        factors_text = "; ".join(f"{'+' if f.effect == 'raises' else '-'} {f.factor}" for f in proposal.factors)
        # Without a reason from the LLM, the factors explain the score.
        rationale = reason if reason != NO_REASON else f"Factors: {factors_text}."
        actions: list[str] = []
        if priority is not None:
            decision.update(priority.as_decision())
            rationale += f" Priority: {priority.rationale}"
            if priority.reassignment_suggestion:
                actions.append(f"Suggestion for a manager (not done by the system): {priority.reassignment_suggestion}")
        else:
            decision["priority_error"] = m2_error
        note = AgentNote(
            agent_id=AGENT_ID, run_id=ctx.run_id, lead_id=ctx.lead_id, summary=summary, rationale=rationale,
            action_items=actions, decision=decision,
            input_signals={
                "layer": ctx.facts["layer"],
                "reads": sorted(ctx.observations),
                "loop_steps": ctx.step,
                LEAD_UPDATE_SEEN: seen_update_time(lead),
                "prompt": self.prompt.ref,
                "model": getattr(ctx.llm, "model_name", None),
                "m2": None if priority is None else {
                    "source": priority.source, "prompt": priority.prompt, "adjustments": priority.adjustments,
                    "inputs": priority.inputs.model_dump(mode="json")},
            },
        )
        reminders = []
        if priority is not None and priority.tier == "urgent" and lead.agentId is not None:
            due = ctx.facts["_now"] + timedelta(hours=priority.contact_within_hours)
            reminders.append(ReminderRequest(
                agent_id=AGENT_ID, run_id=ctx.run_id, lead_id=ctx.lead_id,
                client_type="RENT" if (lead.clientType or "").upper() == "RENT" else "BUY",
                participants=[lead.agentId], start_time=due,
                title=f"Contact urgent lead {ctx.lead_id} (score {proposal.score})",
                rationale=priority.rationale,
                input_signals={"score": proposal.score, "layer": ctx.facts["layer"]},
                decision=priority.as_decision()))
        state = {"score": {"value": proposal.score, "confidence": proposal.confidence, "intent": proposal.intent}}
        if priority is not None:
            state["priority"] = priority.as_decision()
        return AgentResult(notes=[note], reminders=reminders, state_updates=state)

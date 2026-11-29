"""Agent 1 Qualification (gap 5; design v4.4, section 2).

Turns what real estate agents wrote after talking to the client (human notes) into a confirmed
profile, the Layer 2 profile. Runs on ADD_LEAD_NOTE, and only when a human note exists (rule in
src/orchestrator/policy.py). Built on the shared loop (src/agents/loop.py).

- perceive (code): the lead's portal facts (no identity or protected attributes), M1's Layer 1
  profile, and the human notes, with phone numbers, e-mail addresses and the client's name masked.
- precheck (code): abstain without an LLM call if there is no human note, or no new human
  note since this agent's last qualification of the lead.
- reason (LLM): may read contact and viewing logs, the enquired listing or its own earlier
  qualification, then proposes the profile or abstains.
- check (code): every confirmed value must quote the notes it came from (the quote must really
  appear in a note), budget min <= max, and the profile must fit the lead type (a RENT lead is a
  tenant and has no mortgage). Problems go back to the LLM, which can re-plan.
- act: one AI-tagged note with the profile, the evidence count and questions still open.
  C4 commits it. The profile fields are categories, so they can be compared with the ground
  truth of the evaluation batches (precision and recall, README section 9).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agents.base import AgentResult
from src.agents.loop import BaseAgent, LoopContext, ReadOption
from src.audit.note import AgentNote, parse_message
from src.audit.privacy import redact
from src.modules.profile_bootstrap import BOOTSTRAP_IDS, check_listing, listing_facts, portal_facts
from src.pixxi.read_tools import PixxiError

AGENT_ID = "agent_1_qualification"
PROMPT_NAME = "agent_1_qualification_v1"
MAX_NOTES = 10  # newest human notes sent to the LLM

EVIDENCE_FIELDS = ("purpose", "budget", "budget_flexibility", "timeline", "financing", "motivation")


class Evidence(BaseModel):
    field: Literal["purpose", "budget", "budget_flexibility", "timeline", "financing", "motivation"]
    quote: str = Field(description="Exact words copied from a human note or a contact/viewing log")


class QualificationProposal(BaseModel):
    """The Layer 2 profile the LLM proposes. 'unknown' when the notes do not say."""

    purpose: Literal["end_user", "investor", "tenant", "unknown"]
    budget_min_aed: int | None = Field(default=None, description="Confirmed minimum budget, AED")
    budget_max_aed: int | None = Field(default=None, description="Confirmed maximum budget, AED")
    budget_flexibility: Literal["flexible", "firm", "unknown"]
    timeline: Literal["immediate", "within_3_months", "3_to_6_months", "over_6_months", "unknown"]
    financing: Literal["cash", "mortgage_approved", "mortgage_needed", "not_applicable", "unknown"]
    motivation: str | None = Field(default=None, description="Short phrase, e.g. 'family relocating for school'")
    intent_level: Literal["high", "medium", "low", "unknown"] = Field(
        description="Your judgment of how ready the client is to transact, from the notes")
    evidence: list[Evidence] = Field(description="One quote per confirmed (not unknown) field")
    headline: str = Field(description="One line, max 110 characters")
    to_confirm: list[str] = Field(default_factory=list, description="0 to 4 questions still open")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def confirmed_fields(p: QualificationProposal) -> list[str]:
    """Fields the proposal claims as confirmed (each needs evidence)."""
    fields = []
    if p.purpose != "unknown":
        fields.append("purpose")
    if p.budget_min_aed is not None or p.budget_max_aed is not None:
        fields.append("budget")
    if p.budget_flexibility != "unknown":
        fields.append("budget_flexibility")
    if p.timeline != "unknown":
        fields.append("timeline")
    if p.financing not in ("unknown", "not_applicable"):
        fields.append("financing")
    if p.motivation:
        fields.append("motivation")
    return fields


def check_profile(p: QualificationProposal, corpus: list[str], client_type: str | None) -> list[str]:
    """Code checks of a proposed Layer 2 profile. `corpus` = the texts the agent has seen."""
    problems: list[str] = []
    texts = [_norm(t) for t in corpus]
    quoted = {}
    for ev in p.evidence:
        quote = _norm(ev.quote)
        if not quote or not any(quote in t for t in texts):
            problems.append(f"evidence for {ev.field} is not a quote from the notes: {ev.quote!r}")
        else:
            quoted[ev.field] = True
    for f in confirmed_fields(p):
        if f not in quoted:
            problems.append(f"{f} is given as confirmed but has no quote from the notes; quote it or use unknown")
    for v in (p.budget_min_aed, p.budget_max_aed):
        if v is not None and v <= 0:
            problems.append("budget must be a positive amount in AED")
    if p.budget_min_aed is not None and p.budget_max_aed is not None and p.budget_min_aed > p.budget_max_aed:
        problems.append("budget_min_aed is larger than budget_max_aed")
    rent = (client_type or "").upper() == "RENT"
    if rent and p.financing in ("cash", "mortgage_approved", "mortgage_needed"):
        problems.append("a RENT lead has no purchase financing; use not_applicable")
    if rent and p.purpose in ("end_user", "investor"):
        problems.append("a RENT lead is a tenant; use tenant or unknown")
    if not rent and p.purpose == "tenant":
        problems.append("a BUY lead is not a tenant")
    return problems


# -- read menu -------------------------------------------------------------------------------

def _contact_logs(tools: Any, ctx: LoopContext) -> list[dict]:
    names = [ctx.facts.get("_client_name")]
    out = []
    for log_type in ("Contact", "Viewing"):
        for log in tools.iter_activity_logs(ctx.lead_id, log_type=log_type):
            if parse_message(log.message) is None:
                out.append({"type": log.type, "date": log.createTime.isoformat() if log.createTime else None,
                            "text": redact(log.message, names)})
    return out[-MAX_NOTES:]


def _enquired_listing(tools: Any, ctx: LoopContext) -> dict:
    lead = ctx.facts["_lead"]
    ref = (lead.interested_property or {}).get("id")
    if ref is None:
        return {"listing": None, "reason": "the lead did not enquire about a listing"}
    try:
        listing = tools.get_listing(ref)
    except PixxiError:
        return {"listing": None, "reason": "listing not found (withdrawn or unknown)"}
    return {"listing": listing_facts(listing), "price_check": check_listing(lead, listing, ctx.facts["_tolerance"])}


def _earlier_qualification(tools: Any, ctx: LoopContext) -> dict:
    earlier = ctx.facts.get("_earlier")
    return {"earlier_profile": earlier.decision if earlier else None,
            "written": earlier.timestamp.isoformat() if earlier else None}


class QualificationAgent(BaseAgent[QualificationProposal]):
    agent_id = AGENT_ID
    Proposal = QualificationProposal
    PROMPT_NAME = PROMPT_NAME
    read_menu = {
        "contact_and_viewing_logs": ReadOption(
            "Calls, messages and viewings the real estate agent logged (text masked)", _contact_logs),
        "enquired_listing": ReadOption(
            "The listing the lead enquired about and the code check of its price against the portal budget",
            _enquired_listing),
        "earlier_qualification": ReadOption(
            "This agent's previous Layer 2 profile of the lead, if any (to update rather than restart)",
            _earlier_qualification),
    }

    def perceive(self, ctx: LoopContext) -> None:
        lead = ctx.tools.find_lead(ctx.lead_id)
        if lead is None:
            ctx.facts = {"_missing": True}
            return
        human, layer1, earlier = [], None, None
        for log in ctx.tools.iter_activity_logs(ctx.lead_id, log_type="Note"):
            note = parse_message(log.message)
            if note is None:
                human.append(log)
            elif note.agent_id in BOOTSTRAP_IDS:
                layer1 = note.decision
            elif note.agent_id == AGENT_ID:
                earlier = note
        human = human[-MAX_NOTES:]
        names = [lead.name]
        portal = portal_facts(lead)
        portal["portal_notes"] = redact(portal.get("portal_notes"), names) or None
        tolerance = getattr(self.settings, "budget_tolerance", 0.10)
        ctx.facts = {
            "client_type": lead.clientType,
            "portal_facts": portal,
            "layer1_profile": layer1,
            "human_notes": [{"id": log.id, "date": log.createTime.isoformat() if log.createTime else None,
                             "text": redact(log.message, names)} for log in human],
            # underscore keys are for code only and are not sent to the LLM
            "_lead": lead, "_client_name": lead.name, "_earlier": earlier, "_tolerance": tolerance,
            "_used_before": set((earlier.input_signals or {}).get("note_ids", [])) if earlier else set(),
        }

    def precheck(self, ctx: LoopContext) -> str | None:
        if ctx.facts.get("_missing"):
            return f"lead {ctx.lead_id} not found"
        notes = ctx.facts["human_notes"]
        if not notes:
            return "no human-written note on this lead yet"
        if {n["id"] for n in notes} <= ctx.facts["_used_before"]:
            return "no new human note since the last qualification"
        return None

    def loop_variables(self, ctx: LoopContext) -> dict[str, Any]:
        visible = {k: v for k, v in ctx.facts.items() if not k.startswith("_")}
        return {**super().loop_variables(ctx), "facts": visible}

    def _corpus(self, ctx: LoopContext) -> list[str]:
        texts = [n["text"] for n in ctx.facts["human_notes"]]
        for value in ctx.observations.values():
            if isinstance(value, list):
                texts += [item.get("text", "") for item in value if isinstance(item, dict)]
        return texts

    def check(self, ctx: LoopContext, proposal: QualificationProposal) -> list[str]:
        return check_profile(proposal, self._corpus(ctx), ctx.facts["client_type"])

    def act(self, ctx: LoopContext, proposal: QualificationProposal, reason: str) -> AgentResult:
        headline = proposal.headline.strip().rstrip(".")
        if len(headline) > 110:
            headline = headline[:107].rstrip() + "..."
        note_ids = sorted({n["id"] for n in ctx.facts["human_notes"]} | ctx.facts["_used_before"])
        decision = {
            "layer": 2,
            "purpose": proposal.purpose,
            "budget_min_aed": proposal.budget_min_aed,
            "budget_max_aed": proposal.budget_max_aed,
            "budget_flexibility": proposal.budget_flexibility,
            "timeline": proposal.timeline,
            "financing": proposal.financing,
            "motivation": proposal.motivation,
            "intent_level": proposal.intent_level,
            "confirmed_fields": confirmed_fields(proposal),
        }
        note = AgentNote(
            agent_id=AGENT_ID,
            run_id=ctx.run_id,
            lead_id=ctx.lead_id,
            summary=f"Layer 2 profile ({proposal.intent_level} intent): {headline}",
            rationale=reason,
            action_items=[q.strip() for q in proposal.to_confirm if q.strip()][:4],
            input_signals={
                "layer": 2,
                "note_ids": note_ids,
                "notes_used": len(ctx.facts["human_notes"]),
                "reads": sorted(ctx.observations),
                "evidence": [e.model_dump() for e in proposal.evidence],
                "loop_steps": ctx.step,
                "prompt": self.prompt.ref,
                "model": getattr(ctx.llm, "model_name", None),
            },
            decision=decision,
        )
        return AgentResult(notes=[note], state_updates={"layer": 2, "profile": decision})

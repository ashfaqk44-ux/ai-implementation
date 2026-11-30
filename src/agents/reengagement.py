"""Agent 3 Re-engagement (gap 8; design v4.4, section 2).

Finds dormant leads and drafts a personalised message for a human to send. Runs on timer runs
(SCHEDULER, from C1 / `Orchestrator.sweep`), first by rule. Built on the shared loop.

The system never contacts a lead: the draft goes into an AI note, plus a reminder for the
assigned real estate agent to review and send it themselves.

- perceive (code): last human activity (activity logs and reminders that are not AI-tagged,
  and the lead's updateTime unless an AI note explains it), days dormant, lead status, Layer 1 / Layer 2 profiles, the latest
  score, the last few human notes (masked), and its own last draft.
- precheck (code): abstain without an LLM call if the lead is not ACTIVE, not dormant (more than
  `dormancy_days` without human activity), or already has a draft with no human activity since and
  less than another dormancy period since that draft.
- reason (LLM): may read the enquired listing, contact/viewing logs or Pixxi's own matching
  listings (a fitting new listing is a good reason to get in touch); then drafts or abstains.
- check (code): length; no contact details or masked placeholders; no protected attributes; every
  amount in the draft must match an amount in the data (budget or a listing price, within the
  budget tolerance); every personalisation it claims must exist in the data.
- act: M2 (dormant lead) sets the tier and window; one note with the draft and an empty rubric
  score for the human evaluation (README section 9), and one reminder for the real estate agent.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agents.base import AgentResult, ReminderRequest
from src.agents.loop import NO_REASON, BaseAgent, LoopContext, ReadOption
from src.agents.reads import contact_and_viewing_logs, enquired_listing
from src.agents.scoring import PROTECTED
from src.audit.note import AI_TITLE_PREFIX, LEAD_UPDATE_SEEN, AgentNote, parse_message, seen_update_time
from src.audit.privacy import redact
from src.modules.prioritisation import PriorityResult, ResponsePrioritisation, priority_inputs
from src.modules.profile_bootstrap import BOOTSTRAP_IDS, listing_facts, portal_facts
from src.pixxi.models import PIXXI_TZ
from src.pixxi.read_tools import PixxiError

AGENT_ID = "agent_3_reengagement"
PROMPT_NAME = "agent_3_reengagement_v1"
QUALIFICATION_ID = "agent_1_qualification"
SCORING_ID = "agent_2_scoring"
MAX_NOTES = 3  # newest human notes shown to the LLM for context
MASKED = ("[client]", "[phone]", "[email]")

Personalisation = Literal["budget", "property_type", "location", "bedrooms", "purpose", "timeline", "financing",
                          "enquired_listing", "matching_listing", "last_conversation"]


class DraftProposal(BaseModel):
    channel: Literal["whatsapp", "email", "phone_call"] = Field(
        description="How the real estate agent should get in touch (phone_call = a short call script)")
    message: str = Field(description="The draft, 2-5 sentences, written as the real estate agent. "
                                     "Address the client as {first_name}; the agent fills it in")
    hook: str = Field(description="One sentence: why getting in touch now makes sense")
    # Plain strings, checked by code (check_draft: only facts available for the lead), so one unexpected
    # value cannot throw the whole draft away (see Agent 1's evidence fix).
    personalisation_used: list[str] = Field(
        description="Which facts about the lead the draft uses, from: " + ", ".join(Personalisation.__args__))
    headline: str = Field(description="One line, max 90 characters")


# -- code checks -----------------------------------------------------------------------------

# "1,700,000", "1.5", "900" plus an optional unit (M, mn, million, K, thousand)
AMOUNT = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(m|mn|million|k|thousand)?\b", re.IGNORECASE)


def amounts_in(text: str) -> list[float]:
    """Money amounts in a draft: '1.5M', 'AED 900K', 'AED 1,700,000'. Small numbers (bedrooms,
    months, cheques) are ignored."""
    out = []
    for m in AMOUNT.finditer(text):
        raw, unit = m.group(1).replace(",", ""), (m.group(2) or "").lower()
        if not raw.replace(".", "").isdigit():
            continue
        value = float(raw) * (1e6 if unit in ("m", "mn", "million") else 1e3 if unit in ("k", "thousand") else 1)
        if value >= 10_000:
            out.append(value)
    return out


def check_draft(p: DraftProposal, allowed_amounts: list[float], available: set[str], tolerance: float) -> list[str]:
    problems = []
    if not 40 <= len(p.message) <= 700:
        problems.append("the message must be 40 to 700 characters")
    if any(token in p.message for token in MASKED):
        problems.append("do not use [client], [phone] or [email]; address the client as {first_name}")
    if redact(p.message) != p.message:
        problems.append("the draft must not contain phone numbers or e-mail addresses")
    if PROTECTED.search(p.message) or PROTECTED.search(p.hook):
        problems.append("the draft must not refer to nationality, gender, religion, age or similar attributes")
    for value in amounts_in(p.message):
        if not any(abs(value - a) <= tolerance * a for a in allowed_amounts):
            problems.append(f"the amount {value:,.0f} is not in the data (budget or a listing price); "
                            "remove it or use an amount from the data")
    if not p.personalisation_used:
        problems.append("the draft must be personalised: use at least one fact about the lead")
    for item in p.personalisation_used:
        if item not in available:
            problems.append(f"personalisation {item!r} is claimed but that fact is not available for this lead")
    return problems


# -- read menu --------------------------------------------------------------------------------

def _matching_listings(tools: Any, ctx: LoopContext) -> dict:
    """Pixxi's own lead-to-listing matching, best 3, with the listing facts."""
    try:
        matches = sorted(tools.get_matches(lead_ids=[ctx.lead_id], size=20).items,
                         key=lambda m: m.matchRate or 0, reverse=True)[:3]
    except PixxiError:
        return {"matches": [], "reason": "matching not available"}
    out = []
    for m in matches:
        try:
            info = listing_facts(tools.get_listing(m.propertyId))
        except PixxiError:
            continue
        out.append({"match_rate": m.matchRate, "listing": info})
    ctx.facts["_matched_prices"] = [x["listing"]["price_aed"] for x in out if x["listing"].get("price_aed")]
    return {"matches": out}


def _enquired(tools: Any, ctx: LoopContext) -> dict:
    result = enquired_listing(tools, ctx)
    if result.get("listing") and result["listing"].get("price_aed"):
        ctx.facts["_matched_prices"] = [*ctx.facts.get("_matched_prices", []), result["listing"]["price_aed"]]
    return result


class ReengagementAgent(BaseAgent[DraftProposal]):
    agent_id = AGENT_ID
    Proposal = DraftProposal
    PROMPT_NAME = PROMPT_NAME
    read_menu = {
        "enquired_listing": ReadOption("The listing the lead first enquired about, with the price check", _enquired),
        "contact_and_viewing_logs": ReadOption(
            "Calls, messages and viewings the real estate agent logged (text masked)", contact_and_viewing_logs),
        "matching_listings": ReadOption(
            "Pixxi's best current listing matches for this lead (a fitting listing is a reason to get in touch)",
            _matching_listings),
    }

    def __init__(self, llm=None, settings=None, prioritisation: ResponsePrioritisation | None = None,
                 clock: Callable[[], datetime] | None = None):
        super().__init__(llm, settings)
        self.m2 = prioritisation or ResponsePrioritisation(llm, settings)
        self.clock = clock or (lambda: datetime.now(PIXXI_TZ))

    @property
    def dormancy_days(self) -> int:
        return int(getattr(self.settings, "dormancy_days", 30))

    def perceive(self, ctx: LoopContext) -> None:
        lead = ctx.tools.find_lead(ctx.lead_id)
        if lead is None:
            ctx.facts = {"_missing": True}
            return
        now = self.clock()
        human_times, human_notes, ai_times, seen_times = [], [], [], []
        layer1 = layer2 = score = earlier = None
        for log in ctx.tools.iter_activity_logs(ctx.lead_id):
            note = parse_message(log.message)
            if note is None:
                if log.createTime:
                    human_times.append(log.createTime)
                if (log.type or "Note") == "Note":
                    human_notes.append(log)
                continue
            if log.createTime:
                ai_times.append(log.createTime)  # an AI write; it explains an updateTime bump
            seen = (note.input_signals or {}).get(LEAD_UPDATE_SEEN)
            if seen:
                seen_times.append(datetime.fromisoformat(seen))
            if note.agent_id in BOOTSTRAP_IDS:
                layer1 = note.decision
            elif note.agent_id == QUALIFICATION_ID:
                layer2 = note.decision
            elif note.agent_id == SCORING_ID:
                score = note.decision
            elif note.agent_id == AGENT_ID and (earlier is None or note.timestamp > earlier.timestamp):
                earlier = note
        # Reminders a human created on this lead count as activity (AI reminders do not).
        for r in ctx.tools.list_reminders(size=500).items:
            if r.object_id == ctx.lead_id and not (r.title or "").startswith(AI_TITLE_PREFIX) and r.reminder_start_time:
                human_times.append(min(r.reminder_start_time, now))
        # updateTime counts as human activity unless our own AI write explains it (an AI note within
        # 5 minutes): Pixxi may bump updateTime on our writes (check 3, unverified; mock: yes).
        # The updateTime values earlier AI notes saw before writing count the same way: one that no
        # earlier AI write explains was a human change, even if our later writes moved updateTime since.
        for t in [lead.updateTime, *seen_times]:
            if t and not any(abs((t - a).total_seconds()) <= 300 for a in ai_times):
                human_times.append(t)
        last_human = max(human_times, default=None)
        since = last_human or lead.createTime
        dormant_days = None if since is None else (now - since).days
        names = [lead.name]
        portal = portal_facts(lead)
        portal["portal_notes"] = redact(portal.get("portal_notes"), names) or None
        budgets = [v for v in (lead.budget_min, lead.budget_max,
                               (layer2 or {}).get("budget_min_aed"), (layer2 or {}).get("budget_max_aed")) if v]
        available = {"last_conversation"} if human_notes else set()
        if lead.budget or (layer2 or {}).get("budget_max_aed"):
            available.add("budget")
        if lead.houseType:
            available.add("property_type")
        if lead.region or lead.community:
            available.add("location")
        if lead.rooms:
            available.add("bedrooms")
        if (lead.interested_property or {}).get("id") is not None:
            available.add("enquired_listing")
        for f in ("purpose", "timeline", "financing"):
            if (layer2 or {}).get(f) not in (None, "unknown", "not_applicable"):
                available.add(f)
        ctx.facts = {
            "client_type": lead.clientType,
            "dormant_days": dormant_days,
            "dormancy_threshold_days": self.dormancy_days,
            "last_human_activity": last_human.isoformat() if last_human else None,
            "portal_facts": portal,
            "layer1_profile": layer1,
            "layer2_profile": layer2,
            "latest_score": None if score is None else {k: score.get(k) for k in ("score", "intent", "priority_tier")},
            "recent_human_notes": [{"date": n.createTime.isoformat() if n.createTime else None,
                                    "text": redact(n.message, names)} for n in human_notes[-MAX_NOTES:]],
            "personalisation_available": sorted(available),
            # underscore keys are for code only and are not sent to the LLM
            "_lead": lead, "_client_name": lead.name, "_earlier": earlier, "_last_human": last_human,
            "_tolerance": getattr(self.settings, "budget_tolerance", 0.10), "_budgets": budgets,
            "_available": available, "_now": now, "_score": score,
        }

    def precheck(self, ctx: LoopContext) -> str | None:
        f = ctx.facts
        if f.get("_missing"):
            return f"lead {ctx.lead_id} not found"
        lead = f["_lead"]
        if (lead.status or "ACTIVE").upper() != "ACTIVE":
            return f"lead status is {lead.status}, not ACTIVE"
        days = f["dormant_days"]
        if days is None or days <= self.dormancy_days:
            return f"not dormant ({days} days since human activity; threshold {self.dormancy_days})"
        earlier, last_human = f["_earlier"], f["_last_human"]
        if earlier is not None:
            no_activity_since = last_human is None or last_human <= earlier.timestamp
            if no_activity_since and (f["_now"] - earlier.timestamp) <= timedelta(days=self.dormancy_days):
                return f"a draft was already written on {earlier.timestamp.date()} and nobody has acted since"
        return None

    def loop_variables(self, ctx: LoopContext) -> dict[str, Any]:
        visible = {k: v for k, v in ctx.facts.items() if not k.startswith("_")}
        return {**super().loop_variables(ctx), "facts": visible}

    def check(self, ctx: LoopContext, proposal: DraftProposal) -> list[str]:
        f = ctx.facts
        available = set(f["_available"])
        if (ctx.observations.get("matching_listings") or {}).get("matches"):
            available.add("matching_listing")
        allowed = [*f["_budgets"], *f.get("_matched_prices", [])]
        return check_draft(proposal, allowed, available, f["_tolerance"])

    def act(self, ctx: LoopContext, proposal: DraftProposal, reason: str) -> AgentResult:
        f, lead = ctx.facts, ctx.facts["_lead"]
        score = f["_score"] or {}
        inputs = priority_inputs(
            lead, score=score.get("score"), intent=score.get("intent") or "unknown",
            layer=2 if f["layer2_profile"] else 1, last_human_activity=f["_last_human"],
            dormancy_days=self.dormancy_days, now=f["_now"])
        priority: PriorityResult | None = None

        def call_m2() -> None:
            nonlocal priority
            priority = self.m2.assess(inputs, run_id=ctx.run_id, llm=ctx.llm, scenario_id=ctx.scenario_id,
                                      tracer=ctx.tracer)

        m2_error = self._retry(call_m2, ctx, "M2 prioritisation")
        headline = re.sub(r"\s+", " ", proposal.headline).strip().rstrip(".")[:90]
        summary = f"Re-engagement draft (dormant {f['dormant_days']} days)"
        if priority is not None:
            summary += f" · {priority.tier}, send within {priority.contact_within_hours} h"
        summary += f": {headline}"
        rationale = proposal.hook.strip()
        if reason != NO_REASON:
            rationale += f" {reason}"
        if priority is not None:
            rationale += f" Priority: {priority.rationale}"
        decision = {
            "dormant_days": f["dormant_days"],
            "channel": proposal.channel,
            "draft": proposal.message.strip(),
            "personalisation_used": proposal.personalisation_used,
            "rubric_score": None,  # filled by the human evaluator (README section 9: 1-5)
        }
        if priority is not None:
            decision.update(priority.as_decision())
        else:
            decision["priority_error"] = m2_error
        note = AgentNote(
            agent_id=AGENT_ID, run_id=ctx.run_id, lead_id=ctx.lead_id, summary=summary, rationale=rationale,
            action_heading=(f"Draft message for you to review and send yourself ({proposal.channel}); "
                            "the system never contacts the client:"),
            action_items=[proposal.message.strip()],
            decision=decision,
            input_signals={
                "dormancy_signal": {"days": f["dormant_days"], "last_human_activity": f["last_human_activity"],
                                    "threshold_days": self.dormancy_days},
                "reads": sorted(ctx.observations), "loop_steps": ctx.step,
                LEAD_UPDATE_SEEN: seen_update_time(lead),
                "prompt": self.prompt.ref, "model": getattr(ctx.llm, "model_name", None),
                "m2": None if priority is None else {"source": priority.source, "prompt": priority.prompt,
                                                     "adjustments": priority.adjustments},
            },
        )
        reminders = []
        if lead.agentId is not None:
            hours = priority.contact_within_hours if priority is not None else 24
            reminders.append(ReminderRequest(
                agent_id=AGENT_ID, run_id=ctx.run_id, lead_id=ctx.lead_id,
                client_type="RENT" if (lead.clientType or "").upper() == "RENT" else "BUY",
                participants=[lead.agentId], start_time=f["_now"] + timedelta(hours=hours),
                title=f"Re-engage dormant lead {ctx.lead_id}: review the draft in the notes and send it",
                rationale=rationale, input_signals={"dormant_days": f["dormant_days"]},
                decision={"channel": proposal.channel, **({} if priority is None else priority.as_decision())}))
        return AgentResult(notes=[note], reminders=reminders,
                           state_updates={"reengagement": {"dormant_days": f["dormant_days"],
                                                           "channel": proposal.channel}})

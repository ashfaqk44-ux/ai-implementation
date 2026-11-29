"""Agent 4 Property recommendation (gap 9; design v4.4, section 2).

Two modes, built on the shared loop (src/agents/loop.py):

- Forward match (ADD_LEAD_NOTE, after Agent 1): lead -> listings. Needs a Layer 2 (confirmed)
  profile. Code finds the listings of the right type within the budget tolerance (+/- 10%,
  Section 3.12) and ranks them by bedrooms, property type and area; the LLM picks 1 to 3 and says
  why, or abstains.
- Reverse match (ADD_LISTINGS): new listing -> leads. C4 first finds the leads whose budget fits
  the listing (fan-out, `Orchestrator.match_new_listing`) and starts one run per lead; in each,
  Agent 4 judges whether that one listing suits that lead. Layer 1 (portal data) is enough.

- precheck (code): abstain without an LLM call if forward has no Layer 2 profile, if no listing is
  within the tolerance, or if everything was already recommended and nothing changed.
- check (code): 1 to 3 picks (reverse: exactly the new listing); every pick must be one of the
  in-tolerance candidates code found; no duplicates; no protected attributes; amounts in the
  reasons must come from the data.
- act: one note with the listings to suggest. Pixxi's own matching result for the lead is stored
  next to it as the evaluation baseline (the LLM does not see it). `relevance_rating` is left
  empty for the human review (README section 9: 85 percent within tolerance, 90 percent relevant).

The system never contacts the client: a real estate agent decides what to send.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agents.base import AgentResult
from src.agents.loop import NO_REASON, BaseAgent, LoopContext, ReadOption
from src.agents.reads import contact_and_viewing_logs
from src.agents.reengagement import amounts_in
from src.agents.scoring import PROTECTED
from src.audit.note import LEAD_UPDATE_SEEN, AgentNote, parse_message, seen_update_time
from src.audit.privacy import redact
from src.modules.profile_bootstrap import BOOTSTRAP_IDS, listing_facts, portal_facts
from src.pixxi.models import Lead, Listing, parse_range
from src.pixxi.read_tools import PixxiError

AGENT_ID = "agent_4_recommendation"
PROMPT_NAME = "agent_4_recommendation_v1"
QUALIFICATION_ID = "agent_1_qualification"
MAX_CANDIDATES = 8
MAX_PICKS = 3


# -- deterministic fit (code) --------------------------------------------------------------------

def listing_types_for(client_type: str | None) -> list[str]:
    """Which Pixxi listing types suit a lead: RENT leads rent; BUY leads buy new or resale."""
    return ["RENT"] if (client_type or "").upper() == "RENT" else ["NEW", "SELL"]


def budget_band(lead: Lead, layer2: dict | None) -> tuple[float | None, float | None, str]:
    """The budget to match against: the confirmed Layer 2 budget if there is one, else the portal budget.
    A confirmed "up to" amount has no minimum; then the portal minimum is kept, so listings far below
    what the client looks for are not suggested."""
    l2 = layer2 or {}
    if l2.get("budget_max_aed"):
        return l2.get("budget_min_aed") or lead.budget_min, float(l2["budget_max_aed"]), "layer2"
    return lead.budget_min, lead.budget_max, "portal"


def _bed_range(lead: Lead) -> tuple[int | None, int | None]:
    low, high = parse_range((lead.rooms or "").replace("Studio", "0"))
    as_int = lambda v: int(float(v)) if v not in (None, "") else None  # noqa: E731
    return as_int(low), as_int(high if high not in (None, "") else low)


def fit(lead: Lead, listing: Listing, low: float | None, high: float | None, tolerance: float) -> dict[str, Any]:
    """Code check of one listing against a lead: the facts the evaluation reports per pick."""
    price = listing.price
    band = [round((low or 0) * (1 - tolerance)), round(high * (1 + tolerance))] if high else None
    within = bool(band and price is not None and band[0] <= price <= band[1])
    beds_low, beds_high = _bed_range(lead)
    beds = listing.bedRooms
    checks = {
        "within_tolerance": within,
        "type": (listing.listingType or "") in listing_types_for(lead.clientType),
        "bedrooms": None if beds_low is None or beds is None or beds < 0 else beds_low <= beds <= (beds_high or beds_low),
        "property_type": None if not lead.houseType else bool(set(lead.houseType) & set(listing.propertyType or [])),
        "area": None if not lead.region else (listing.region or "").lower() == lead.region.lower(),
    }
    score = sum(1 for k in ("bedrooms", "property_type", "area") if checks[k])
    return {"listing_id": listing.id, "price_aed": price, "budget_band_aed": band, "tolerance": tolerance,
            "fit_points": score, **checks}


class Pick(BaseModel):
    listing_id: int
    fit: Literal["strong", "good", "partial"]
    why: str = Field(description="One or two sentences for the real estate agent: why this listing suits the client")


class RecommendationProposal(BaseModel):
    recommendations: list[Pick] = Field(description="1 to 3 listings from the candidates, best first")
    headline: str = Field(description="One line, max 90 characters")


def check_picks(p: RecommendationProposal, candidates: dict[int, dict], allowed_amounts: list[float],
                tolerance: float, reverse_listing: int | None) -> list[str]:
    problems = []
    ids = [r.listing_id for r in p.recommendations]
    if not 1 <= len(ids) <= MAX_PICKS:
        problems.append(f"recommend 1 to {MAX_PICKS} listings")
    if len(set(ids)) != len(ids):
        problems.append("a listing is recommended twice")
    if reverse_listing is not None and ids != [reverse_listing]:
        problems.append(f"this run is about the new listing {reverse_listing}: recommend exactly that one or abstain")
    for r in p.recommendations:
        if r.listing_id not in candidates:
            problems.append(f"listing {r.listing_id} is not one of the candidates within the budget tolerance")
        if not 10 <= len(r.why.strip()) <= 300:
            problems.append(f"the reason for listing {r.listing_id} must be 10 to 300 characters")
        if PROTECTED.search(r.why):
            problems.append("reasons must not refer to nationality, gender, religion, age or similar attributes")
        for value in amounts_in(r.why):
            if not any(abs(value - a) <= tolerance * a for a in allowed_amounts):
                problems.append(f"the amount {value:,.0f} in a reason is not in the data")
    return problems


# -- read menu --------------------------------------------------------------------------------------

def _listing_details(tools: Any, ctx: LoopContext, listing_id: int | None = None) -> dict:
    if listing_id is None or int(listing_id) not in ctx.facts["_candidates"]:
        return {"error": "give listing_id of one of the candidates"}
    try:
        listing = tools.get_listing(int(listing_id))
    except PixxiError:
        return {"error": "listing not found"}
    extra = listing.model_extra or {}
    return {**listing_facts(listing), "developer": listing.developer, "status": listing.status,
            "description": redact(str(extra.get("description") or ""))[:400] or None}


class RecommendationAgent(BaseAgent[RecommendationProposal]):
    agent_id = AGENT_ID
    Proposal = RecommendationProposal
    PROMPT_NAME = PROMPT_NAME
    read_menu = {
        "listing_details": ReadOption("More detail on one candidate listing; read_args: {\"listing_id\": <id>}",
                                      _listing_details),
        "contact_and_viewing_logs": ReadOption(
            "Calls, messages and viewings the real estate agent logged (text masked)", contact_and_viewing_logs),
    }

    def perceive(self, ctx: LoopContext) -> None:
        lead = ctx.tools.find_lead(ctx.lead_id)
        if lead is None:
            ctx.facts = {"_missing": True}
            return
        tolerance = getattr(self.settings, "budget_tolerance", 0.10)
        layer1 = layer2 = None
        recommended_before: set[int] = set()
        for log in ctx.tools.iter_activity_logs(ctx.lead_id, log_type="Note"):
            note = parse_message(log.message)
            if note is None:
                continue
            if note.agent_id in BOOTSTRAP_IDS:
                layer1 = note.decision
            elif note.agent_id == QUALIFICATION_ID:
                layer2 = note.decision
            elif note.agent_id == AGENT_ID:
                recommended_before |= {r.get("listing_id") for r in note.decision.get("recommendations", [])}
        fresh = ctx.state.get("layer") == 2 and bool(ctx.state.get("profile"))
        if fresh:
            layer2 = ctx.state["profile"]
        reverse = ctx.state.get("listing_id")
        low, high, source = budget_band(lead, layer2)

        if reverse is not None:
            try:
                pool = [ctx.tools.get_listing(int(reverse))]
            except PixxiError:
                pool = []
        else:
            pool = []
            for listing_type in listing_types_for(lead.clientType):
                if high is None:
                    break
                pool += ctx.tools.list_listings(listing_type=listing_type, start_price=(low or 0) * (1 - tolerance),
                                                end_price=high * (1 + tolerance), size=100).items
        checked = [(l, fit(lead, l, low, high, tolerance)) for l in pool]
        good = [(l, f) for l, f in checked if f["within_tolerance"] and f["type"]]
        good.sort(key=lambda lf: (-lf[1]["fit_points"], abs((lf[0].price or 0) - (high or 0))))
        good = good[:MAX_CANDIDATES]
        candidates = {l.id: {"listing": listing_facts(l), "fit": f} for l, f in good}
        try:  # Pixxi's own matching: the evaluation baseline (not shown to the LLM)
            baseline = [m.propertyId for m in sorted(ctx.tools.get_matches(lead_ids=[ctx.lead_id], size=20).items,
                                                     key=lambda m: m.matchRate or 0, reverse=True)[:5]]
        except PixxiError:
            baseline = []
        portal = portal_facts(lead)
        portal["portal_notes"] = redact(portal.get("portal_notes"), [lead.name]) or None
        ctx.facts = {
            "mode": "reverse" if reverse is not None else "forward",
            "client_type": lead.clientType,
            "budget_used": {"min_aed": low, "max_aed": high, "source": source, "tolerance": tolerance},
            "portal_facts": portal,
            "layer1_profile": layer1,
            "layer2_profile": layer2,
            "candidates": list(candidates.values()),
            "already_recommended": sorted(i for i in recommended_before if i is not None),
            # underscore keys are for code only and are not sent to the LLM
            "_lead": lead, "_client_name": lead.name, "_candidates": candidates, "_tolerance": tolerance,
            "_reverse": int(reverse) if reverse is not None else None, "_baseline": baseline,
            "_recommended_before": recommended_before, "_fresh": fresh, "_considered": len(pool),
            "_budgets": [v for v in (low, high) if v],
        }

    def precheck(self, ctx: LoopContext) -> str | None:
        f = ctx.facts
        if f.get("_missing"):
            return f"lead {ctx.lead_id} not found"
        if f["mode"] == "forward" and not f["layer2_profile"]:
            return "forward match needs a Layer 2 profile (Agent 1) first"
        if f["budget_used"]["max_aed"] is None:
            return "no budget to match against"
        if not f["_candidates"]:
            if f["mode"] == "reverse":
                return f"the new listing {f['_reverse']} is not within the budget tolerance or type of this lead"
            return f"no listing within ±{f['_tolerance']:.0%} of the budget and of the right type"
        if f["mode"] == "reverse" and f["_reverse"] in f["_recommended_before"]:
            return f"listing {f['_reverse']} was already recommended to this lead"
        if f["mode"] == "forward" and not f["_fresh"] and set(f["_candidates"]) <= f["_recommended_before"]:
            return "nothing new to recommend: all fitting listings were recommended before"
        return None

    def loop_variables(self, ctx: LoopContext) -> dict[str, Any]:
        visible = {k: v for k, v in ctx.facts.items() if not k.startswith("_")}
        return {**super().loop_variables(ctx), "facts": visible}

    def check(self, ctx: LoopContext, proposal: RecommendationProposal) -> list[str]:
        f = ctx.facts
        prices = [c["listing"]["price_aed"] for c in f["_candidates"].values() if c["listing"].get("price_aed")]
        return check_picks(proposal, f["_candidates"], [*f["_budgets"], *prices], f["_tolerance"], f["_reverse"])

    def act(self, ctx: LoopContext, proposal: RecommendationProposal, reason: str) -> AgentResult:
        f = ctx.facts
        picks = []
        lines = []
        for r in proposal.recommendations:
            c = f["_candidates"][r.listing_id]
            info, fitness = c["listing"], c["fit"]
            picks.append({"listing_id": r.listing_id, "reference": info.get("reference"), "title": info.get("title"),
                          "price_aed": info.get("price_aed"), "fit": r.fit, "why": r.why.strip(),
                          "within_tolerance": fitness["within_tolerance"],
                          "checks": {k: fitness[k] for k in ("type", "bedrooms", "property_type", "area")}})
            price = f"AED {info['price_aed']:,.0f}" if info.get("price_aed") else "price n/a"
            beds = info.get("bedrooms")
            lines.append(f"{info.get('title') or info.get('reference')} · {price}"
                         + (f" · {beds} BR" if beds is not None and beds >= 0 else "")
                         + f" · {info.get('region') or '-'} ({r.fit} fit): {r.why.strip()}")
        headline = re.sub(r"\s+", " ", proposal.headline).strip().rstrip(".")[:90]
        if f["mode"] == "reverse":
            summary = f"New listing match ({picks[0]['fit']} fit): {headline}"
        else:
            summary = f"Property recommendation: {len(picks)} listing(s) within budget ±{f['_tolerance']:.0%}: {headline}"
        baseline = f["_baseline"]
        note = AgentNote(
            agent_id=AGENT_ID, run_id=ctx.run_id, lead_id=ctx.lead_id, summary=summary,
            rationale=reason if reason != NO_REASON else "Listings chosen from the candidates within the budget tolerance.",
            action_heading="Listings to suggest to the client (review first; the system never contacts the client):",
            action_items=lines,
            decision={"mode": f["mode"], "recommendations": picks, "budget_used": f["budget_used"],
                      "relevance_rating": None},  # filled by the human reviewer (README section 9)
            input_signals={
                "mode": f["mode"], "budget_source": f["budget_used"]["source"],
                "listings_considered": f["_considered"], "candidates": sorted(f["_candidates"]),
                "pixxi_baseline": baseline,
                LEAD_UPDATE_SEEN: seen_update_time(f["_lead"]),
                "overlap_with_pixxi_baseline": sorted(set(baseline) & {p["listing_id"] for p in picks}),
                "reads": sorted(ctx.observations), "loop_steps": ctx.step,
                "prompt": self.prompt.ref, "model": getattr(ctx.llm, "model_name", None),
            },
        )
        return AgentResult(notes=[note], state_updates={
            "recommendation": {"mode": f["mode"], "listing_ids": [p["listing_id"] for p in picks]}})

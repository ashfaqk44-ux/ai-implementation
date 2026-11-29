"""Scripted LLM for DRY RUNS of the evaluation harness only. Not evidence, never in results.

It answers every prompt of the system with a plausible, mostly correct answer built from the
prompt itself (for Agent 1 it reads the generator's own note phrases back). With it the harness
runs end to end for free, and the metrics come out close to 100 percent, which checks the harness
(replay, collection, scoring) rather than the agents. Plugs into LLMService(chat_model=...).
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any

from data.synthetic.batches import FINANCING, FLEX, INTENT, MOTIVATIONS, PURPOSE, TIMELINE


def _json_after(text: str, start: str, end: str) -> Any:
    try:
        return json.loads(text.split(start, 1)[1].split(end, 1)[0].strip())
    except (IndexError, ValueError):
        return None


def _amount(raw: str, unit: str) -> int:
    return int(round(float(raw) * (1e6 if unit.upper() == "M" else 1e3)))


def qualification(user: str) -> dict:
    facts = _json_after(user, "Facts (computed by code):", "\n\nRead so far") or {}
    text = " ".join(n.get("text", "") for n in facts.get("human_notes", []))
    low_text = text.lower()
    found: dict[str, Any] = {}
    evidence = []

    def hit(field: str, phrase: str) -> bool:
        if phrase.lower() in low_text:
            evidence.append({"field": field, "quote": phrase})
            return True
        return False

    purpose = next((p for p, phs in PURPOSE.items() for ph in phs if hit("purpose", ph)), "unknown")
    if facts.get("client_type") == "RENT" and purpose != "unknown":
        purpose = "tenant"
    m = re.search(r"budget between AED ([\d.]+)([MK])(?: per year)? and AED ([\d.]+)([MK])", text, re.I)
    if m:
        found.update(budget_min_aed=_amount(m[1], m[2]), budget_max_aed=_amount(m[3], m[4]))
        evidence.append({"field": "budget", "quote": m[0]})
    elif m := re.search(r"budget up to AED ([\d.]+)([MK])", text, re.I):
        found.update(budget_max_aed=_amount(m[1], m[2]))
        evidence.append({"field": "budget", "quote": m[0]})
    flex = next((k for k, ph in FLEX.items() if hit("budget_flexibility", ph)), "unknown")
    timeline = next((k for k, ph in TIMELINE.items() if hit("timeline", ph)), "unknown")
    financing = next((k for k, ph in FINANCING.items() if hit("financing", ph)), "unknown")
    if facts.get("client_type") == "RENT":
        financing = "not_applicable"
    motivation = next((ph for phs in MOTIVATIONS.values() for ph in phs if hit("motivation", ph)), None)
    intent = next((k for k, ph in INTENT.items() if ph.lower() in low_text), "unknown")
    if not evidence:
        return {"action": "abstain", "reason": "The notes say nothing about the client's needs."}
    return {"action": "propose", "reason": "Values quoted from the notes.", "proposal": {
        "purpose": purpose, "budget_flexibility": flex, "timeline": timeline, "financing": financing,
        "motivation": motivation, "intent_level": intent, "evidence": evidence, "headline": "Profile from notes",
        "to_confirm": [], **found}}


def scoring(user: str) -> dict:
    facts = _json_after(user, "Facts (computed by code):", "\n\nRead so far") or {}
    l2 = facts.get("layer2_profile") or {}
    if l2:
        intent = l2.get("intent_level") or "medium"
        ready = l2.get("financing") in ("cash", "mortgage_approved", "not_applicable")
        score = {"high": 82 if ready else 60, "medium": 55, "low": 25}.get(intent, 50)
        confidence = "high"
    else:
        sparse = not (facts.get("portal_facts") or {}).get("budget_aed")
        intent, score, confidence = ("low", 30, "low") if sparse else ("medium", 50, "medium")
    if intent == "unknown":
        intent = "medium"
    return {"action": "propose", "reason": "Scored from the profile.", "proposal": {
        "score": score, "confidence": confidence, "intent": intent, "headline": f"Score {score}",
        "factors": [{"factor": "profile completeness", "effect": "raises", "weight": "medium"}]}}


def prioritisation(user: str) -> dict:
    facts = _json_after(user, "Facts about the lead (computed by code):", "\n\nAllowed contact") or {}
    score = facts.get("score") or 0
    if facts.get("dormant"):
        return {"tier": "standard", "contact_within_hours": 24, "rationale": "Dormant lead."}
    if score >= 70:
        return {"tier": "urgent", "contact_within_hours": 3, "rationale": "High score, fresh signal."}
    return {"tier": "standard", "contact_within_hours": 12, "rationale": "Standard lead."}


def reengagement(user: str) -> dict:
    facts = _json_after(user, "Facts (computed by code):", "\n\nRead so far") or {}
    available = facts.get("personalisation_available") or []
    return {"action": "propose", "reason": "Dormant lead; a short check-in.", "proposal": {
        "channel": "whatsapp", "hook": "Several weeks without contact.",
        "message": "Hi {first_name}, it has been a while since we spoke. Are you still looking? "
                   "I would be glad to share a few options that fit what you described.",
        "personalisation_used": available[:1] or ["last_conversation"], "headline": "Friendly check-in"}}


def recommendation(user: str) -> dict:
    facts = _json_after(user, "Facts (computed by code):", "\n\nRead so far") or {}
    candidates = facts.get("candidates") or []
    if not candidates:
        return {"action": "abstain", "reason": "No candidate fits."}
    picks = candidates[:1] if facts.get("mode") == "reverse" else candidates[:3]
    return {"action": "propose", "reason": "Best fit on the code checks.", "proposal": {
        "headline": "Listings within budget", "recommendations": [
            {"listing_id": c["listing"]["listing_id"], "fit": "good",
             "why": "Within the budget tolerance and of the right type."} for c in picks]}}


def supervisor(user: str) -> dict:
    allowed = _json_after(user, "Allowed options (agent id: what it does):", "\n\nNot allowed now") or {}
    return {"next": next(iter(allowed), "finish") if isinstance(allowed, dict) else "finish",
            "reason": "First eligible option."}


def bootstrap(user: str) -> dict:
    return {"buyer_type": "unknown", "completion_preference": "unknown", "financing": "unknown",
            "listing_fit": "no_listing", "confidence": "medium", "headline": "Layer 1 profile from portal data",
            "rationale": "Portal data only.", "to_confirm": ["Timeline?", "Budget confirmed?"]}


ANSWERS = {
    "SupervisorChoice": supervisor, "ProfileHypothesis": bootstrap,
    "QualificationAgentDecision": qualification, "ScoringAgentDecision": scoring,
    "PriorityAssessment": prioritisation, "ReengagementAgentDecision": reengagement,
    "RecommendationAgentDecision": recommendation,
}


class ScriptedChatModel:
    """Chat model stand-in: with_structured_output(schema).invoke(messages) -> {raw, parsed}."""

    def with_structured_output(self, schema, **_):
        def invoke(messages):
            answer = ANSWERS[schema.__name__](messages[-1][1])
            raw = SimpleNamespace(usage_metadata={"input_tokens": 0, "output_tokens": 0})
            return {"raw": raw, "parsed": schema.model_validate(answer), "parsing_error": None}
        return SimpleNamespace(invoke=invoke)

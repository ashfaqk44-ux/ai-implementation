"""Read-menu items shared by several agents (src/agents/loop.py ReadOption functions).

Each returns JSON-friendly data for the LLM without personal data. They expect these code-only
keys in ctx.facts (set by the agent's perceive): `_lead` (the Lead), `_client_name`,
`_tolerance` (budget tolerance).
"""

from __future__ import annotations

from typing import Any

from src.agents.loop import LoopContext
from src.audit.note import parse_message
from src.audit.privacy import redact
from src.modules.profile_bootstrap import check_listing, listing_facts
from src.pixxi.read_tools import PixxiError

MAX_LOGS = 10


def contact_and_viewing_logs(tools: Any, ctx: LoopContext) -> list[dict]:
    """Calls, messages and viewings logged by people (masked), newest last."""
    names = [ctx.facts.get("_client_name")]
    out = []
    for log_type in ("Contact", "Viewing"):
        for log in tools.iter_activity_logs(ctx.lead_id, log_type=log_type):
            if parse_message(log.message) is None:
                out.append({"type": log.type, "date": log.createTime.isoformat() if log.createTime else None,
                            "text": redact(log.message, names)})
    out.sort(key=lambda x: x["date"] or "")
    return out[-MAX_LOGS:]


def enquired_listing(tools: Any, ctx: LoopContext) -> dict:
    """The listing the lead enquired about, with the code check of its price against the budget."""
    lead = ctx.facts["_lead"]
    ref = (lead.interested_property or {}).get("id")
    if ref is None:
        return {"listing": None, "reason": "the lead did not enquire about a listing"}
    try:
        listing = tools.get_listing(ref)
    except PixxiError:
        return {"listing": None, "reason": "listing not found (withdrawn or unknown)"}
    return {"listing": listing_facts(listing), "price_check": check_listing(lead, listing, ctx.facts["_tolerance"])}

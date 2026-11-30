"""The "My day" tab: what a real estate agent should do now, built from the AI notes already in Pixxi.

No Streamlit and no Pixxi calls here: the dashboard reads the leads, notes and reminders and passes
them in, so every function is testable. Nothing here writes anything.

Sections (each from one agent's newest note on a lead):
- Call these first: M2 priority (in Agent 2's or Agent 3's note), with Agent 2's score and factors.
- Drafts ready for you to send: Agent 3 drafts with no human note logged after them.
- New listing matches: Agent 4 recommendation notes.
- Please confirm with the client: open questions from Agent 1 (or M1 if Agent 1 has not run yet),
  with no human note logged after them.
- New leads today, reminders due today.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from src.modules.profile_bootstrap import BOOTSTRAP_IDS
from src.pixxi.models import PIXXI_TZ, Lead, Reminder
from ui.data import PRIORITY_RANK, NoteView, latest_priority

AGENT_1 = "agent_1_qualification"
AGENT_2 = "agent_2_scoring"
AGENT_3 = "agent_3_reengagement"
AGENT_4 = "agent_4_recommendation"
CALL_FIRST_TIERS = ("urgent", "standard")  # low-priority leads are not on the call list


@dataclass
class CallItem:
    lead_id: int
    tier: str
    hours: int | None
    hours_left: float | None  # negative = overdue
    score: int | None
    why: list[str] = field(default_factory=list)  # Agent 2 factors, e.g. "▲ budget fits"
    reassignment: bool = False


@dataclass
class NoteItem:
    lead_id: int
    when: datetime | None
    summary: str
    items: list[str] = field(default_factory=list)  # questions, listing lines
    draft: str | None = None
    channel: str | None = None


@dataclass
class MyDay:
    call_first: list[CallItem]
    drafts: list[NoteItem]
    matches: list[NoteItem]
    to_confirm: list[NoteItem]
    new_today: list[NoteItem]
    reminders: list[Reminder]

    def counts(self) -> dict[str, int]:
        return {"urgent": sum(1 for c in self.call_first if c.tier == "urgent"), "drafts": len(self.drafts),
                "matches": len(self.matches), "to_confirm": len(self.to_confirm)}


def _oldest() -> datetime:
    return datetime.min.replace(tzinfo=PIXXI_TZ)


def _newest_ai(notes: list[NoteView], agent_ids: set[str] | tuple[str, ...]) -> NoteView | None:
    mine = [n for n in notes if n.ai is not None and n.ai.agent_id in agent_ids]
    return max(mine, key=lambda n: n.created or _oldest(), default=None)


def _human_after(notes: list[NoteView], note: NoteView) -> bool:
    """True if a real estate agent logged a note after this AI note (so it has been dealt with)."""
    t = note.created or _oldest()
    return any(n.ai is None and (n.created or _oldest()) > t for n in notes)


def _hours_left(priority: dict, now: datetime) -> float | None:
    if priority.get("hours") is None or priority.get("at") is None:
        return None
    due = priority["at"] + timedelta(hours=priority["hours"])
    return round((due - now).total_seconds() / 3600, 1)


def countdown(hours_left: float | None) -> str:
    """'2.5 h left', 'overdue by 3 h' or '—'."""
    if hours_left is None:
        return "—"
    if hours_left < 0:
        return f"overdue by {-hours_left:g} h"
    return f"{hours_left:g} h left"


def call_item(lead_id: int, notes: list[NoteView], now: datetime) -> CallItem | None:
    p = latest_priority(notes)
    if not p or p["tier"] not in CALL_FIRST_TIERS:
        return None
    scored = _newest_ai(notes, {AGENT_2})
    d = scored.ai.decision if scored else {}
    why = [f"{'▲' if f.get('effect') == 'raises' else '▼'} {f.get('factor')}" for f in d.get("factors") or []]
    return CallItem(lead_id=lead_id, tier=p["tier"], hours=p.get("hours"), hours_left=_hours_left(p, now),
                    score=d.get("score", p.get("score")), why=why, reassignment=p["reassignment"])


def reminders_due(reminders: list[Reminder], now: datetime) -> list[Reminder]:
    """Reminders that start today (Pixxi time), earliest first."""
    today = now.astimezone(PIXXI_TZ).date()
    due = [r for r in reminders if r.reminder_start_time and r.reminder_start_time.astimezone(PIXXI_TZ).date() == today]
    return sorted(due, key=lambda r: r.reminder_start_time)


def build_my_day(leads: list[Lead], notes: dict[int, list[NoteView]], reminders: list[Reminder] | None = None,
                 now: datetime | None = None) -> MyDay:
    now = now or datetime.now(PIXXI_TZ)
    calls, drafts, matches, confirm, new = [], [], [], [], []
    for lead in leads:
        ns = notes.get(lead.id)
        if ns is None:  # notes not read for this lead
            continue
        item = call_item(lead.id, ns, now)
        if item:
            calls.append(item)

        d3 = _newest_ai(ns, {AGENT_3})
        if d3 and d3.ai.decision.get("draft") and not _human_after(ns, d3):
            drafts.append(NoteItem(lead.id, d3.created, d3.ai.summary, draft=d3.ai.decision["draft"],
                                   channel=d3.ai.decision.get("channel")))

        d4 = _newest_ai(ns, {AGENT_4})
        if d4 and d4.ai.decision.get("recommendations"):
            matches.append(NoteItem(lead.id, d4.created, d4.ai.summary, items=list(d4.ai.action_items)))

        q = _newest_ai(ns, {AGENT_1}) or _newest_ai(ns, BOOTSTRAP_IDS)
        if q and q.ai.action_items and not _human_after(ns, q):
            confirm.append(NoteItem(lead.id, q.created, q.ai.summary, items=list(q.ai.action_items)))

        if lead.createTime and now - lead.createTime <= timedelta(hours=24):
            m1 = _newest_ai(ns, BOOTSTRAP_IDS)
            new.append(NoteItem(lead.id, lead.createTime, m1.ai.summary if m1 else "M1 is still working on this lead…"))

    calls.sort(key=lambda c: (PRIORITY_RANK.get(c.tier, 3),
                              c.hours_left if c.hours_left is not None else float("inf")))
    newest = lambda i: i.when or _oldest()  # noqa: E731
    return MyDay(call_first=calls, drafts=sorted(drafts, key=newest, reverse=True),
                 matches=sorted(matches, key=newest, reverse=True),
                 to_confirm=sorted(confirm, key=newest, reverse=True),
                 new_today=sorted(new, key=newest, reverse=True),
                 reminders=reminders_due(reminders or [], now))


# What a real estate agent can log after a call (same headings as the generator's notes, so Agent 1
# sees the same shapes it was evaluated on). On real Pixxi this is logged in Pixxi itself.
NOTE_KINDS = {"Call summary": "Call summary: ", "Call transcript": "Call transcript:\n",
              "WhatsApp chat (pasted)": "WhatsApp chat (pasted):\n", "Plain note": ""}


def human_note_text(kind: str, text: str) -> str:
    """The note text as logged: the type heading, then what the client said."""
    return NOTE_KINDS.get(kind, "") + text.strip()


def describe_lead(lead: Lead | None) -> str:
    """Short, non-personal description: type, budget, bedrooms, region (no name or contact details)."""
    if lead is None:
        return ""
    parts: list[Any] = [lead.clientType]
    if lead.budget_max:
        parts.append(f"up to AED {lead.budget_max / 1e6:.2f}M" if lead.budget_max >= 1e6
                     else f"up to AED {lead.budget_max / 1e3:.0f}K")
    if lead.rooms:
        parts.append(f"{lead.rooms.replace('|', '–')} BR")
    if lead.region:
        parts.append(lead.region)
    return " · ".join(str(p) for p in parts if p)

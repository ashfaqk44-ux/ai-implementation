"""My day tab (ui/my_day.py): the landing page sections built from AI notes. No LLM, no Streamlit."""

from datetime import datetime, timedelta

from src.audit.note import AgentNote
from src.modules.profile_bootstrap import AGENT_ID as M1
from src.pixxi.models import PIXXI_TZ, Lead, Reminder
from ui.data import NoteView
from ui.my_day import (
    AGENT_1,
    AGENT_2,
    AGENT_3,
    AGENT_4,
    NOTE_KINDS,
    build_my_day,
    countdown,
    describe_lead,
    human_note_text,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=PIXXI_TZ)


def ai(lead_id, agent_id, created, decision=None, items=None, summary="s"):
    note = AgentNote(agent_id=agent_id, run_id="r", lead_id=lead_id, summary=summary, rationale="r",
                     decision=decision or {}, action_items=items or [])
    return NoteView(created=created, created_by=1, text=note.to_message(), ai=note)


def human(created):
    return NoteView(created=created, created_by=5, text="Called the client.", ai=None)


def score(lead_id, created, tier, hours, s=70):
    return ai(lead_id, AGENT_2, created, {"score": s, "priority_tier": tier, "contact_within_hours": hours,
                                          "factors": [{"factor": "budget fits", "effect": "raises"},
                                                      {"factor": "no timeline", "effect": "lowers"}]})


def test_call_first_orders_by_tier_then_time_left_and_skips_low():
    leads = [Lead(id=i) for i in (1, 2, 3, 4)]
    notes = {1: [score(1, NOW - timedelta(hours=1), "standard", 24)],
             2: [score(2, NOW - timedelta(hours=1), "urgent", 4)],
             3: [score(3, NOW - timedelta(hours=5), "urgent", 4)],  # overdue by 1 h
             4: [score(4, NOW, "low", 72)]}
    calls = build_my_day(leads, notes, now=NOW).call_first
    assert [c.lead_id for c in calls] == [3, 2, 1]
    assert [c.hours_left for c in calls] == [-1.0, 3.0, 23.0]
    assert calls[0].why == ["▲ budget fits", "▼ no timeline"] and calls[0].score == 70
    assert (countdown(-1.0), countdown(3.0), countdown(None)) == ("overdue by 1 h", "3 h left", "—")


def test_drafts_and_questions_drop_off_after_a_human_note():
    t = NOW - timedelta(hours=3)
    draft = ai(1, AGENT_3, t, {"draft": "Hello, still looking?", "channel": "whatsapp"})
    questions = ai(2, AGENT_1, t, items=["Budget firm?"])
    open_day = build_my_day([Lead(id=1), Lead(id=2)], {1: [draft], 2: [questions]}, now=NOW)
    assert [(d.lead_id, d.draft, d.channel) for d in open_day.drafts] == [(1, "Hello, still looking?", "whatsapp")]
    assert [q.items for q in open_day.to_confirm] == [["Budget firm?"]]

    later = NOW - timedelta(hours=1)
    done = build_my_day([Lead(id=1), Lead(id=2)], {1: [draft, human(later)], 2: [questions, human(later)]}, now=NOW)
    assert done.drafts == [] and done.to_confirm == []


def test_questions_use_agent_1_over_m1_and_matches_come_from_agent_4():
    t = NOW - timedelta(hours=2)
    notes = {1: [ai(1, M1, t, items=["M1 question"]), ai(1, AGENT_1, t + timedelta(minutes=5), items=["A1 question"]),
                 ai(1, AGENT_4, t, {"recommendations": [{"listing_id": 5}]}, items=["Marina 2BR · AED 1.2M"],
                    summary="New listing match")]}
    day = build_my_day([Lead(id=1)], notes, now=NOW)
    assert [q.items for q in day.to_confirm] == [["A1 question"]]
    assert [(m.summary, m.items) for m in day.matches] == [("New listing match", ["Marina 2BR · AED 1.2M"])]
    assert day.counts() == {"urgent": 0, "drafts": 0, "matches": 1, "to_confirm": 1}


def test_new_leads_today_and_reminders_due_today():
    leads = [Lead(id=1, createTime=NOW - timedelta(hours=2)), Lead(id=2, createTime=NOW - timedelta(days=2)),
             Lead(id=3, createTime=NOW - timedelta(hours=1))]
    notes = {1: [ai(1, M1, NOW - timedelta(hours=1), summary="Layer 1 profile: investor")], 2: [], 3: []}
    reminders = [Reminder(id=1, title="Call back", reminder_start_time=NOW + timedelta(hours=2)),
                 Reminder(id=2, title="Tomorrow", reminder_start_time=NOW + timedelta(days=1)),
                 Reminder(id=3, title="Earlier", reminder_start_time=NOW - timedelta(hours=3))]
    day = build_my_day(leads, notes, reminders, now=NOW)
    assert [(n.lead_id, n.summary) for n in day.new_today] == [(3, "M1 is still working on this lead…"),
                                                               (1, "Layer 1 profile: investor")]
    assert [r.title for r in day.reminders] == ["Earlier", "Call back"]


def test_leads_without_notes_read_are_skipped():
    assert build_my_day([Lead(id=1, createTime=NOW)], {}, now=NOW).new_today == []


def test_lead_description_has_no_personal_data():
    lead = Lead(id=1, name="Synthetic Person", clientType="BUY", budget="1000000|2500000", rooms="2|3",
                region="Dubai Marina")
    text = describe_lead(lead)
    assert text == "BUY · up to AED 2.50M · 2–3 BR · Dubai Marina"
    assert "Synthetic Person" not in text and describe_lead(None) == ""


def test_logged_call_notes_carry_their_type_heading():
    assert human_note_text("Call summary", "  Budget firm at 1.5M. ") == "Call summary: Budget firm at 1.5M."
    assert human_note_text("WhatsApp chat (pasted)", "10:00 Client: hi").startswith("WhatsApp chat (pasted):\n")
    assert human_note_text("Plain note", "x") == "x" and set(NOTE_KINDS) >= {"Call transcript"}

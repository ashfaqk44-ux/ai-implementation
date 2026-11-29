"""Data layer of the live dashboard (ui/data.py). No LLM calls, no Streamlit."""

import json
import random
from datetime import datetime, timedelta

import pytest

from src.modules.profile_bootstrap import AGENT_ID
from src.audit.note import AgentNote
from src.audit.store import MiddlewareStore
from src.pixxi.models import PIXXI_TZ, Lead
from ui.data import (
    MockControl,
    count_ai_notes_written,
    dashboard_settings,
    fetch_leads,
    has_layer1_note,
    lead_notes,
    lead_row,
    llm_usage,
    load_arrivals,
    new_in_last,
    next_arrival,
    NoteView,
    latest_priority,
    priority_badge,
    priority_label,
    read_jsonl_tail,
    read_sqlite_rows,
    sort_urgent_first,
)


def ai_note(lead_id: int, agent_id: str = AGENT_ID) -> AgentNote:
    return AgentNote(agent_id=agent_id, run_id="r1", lead_id=lead_id, summary="Layer 1 profile (medium confidence): x",
                     rationale="because", action_items=["Timeline?"], decision={"layer": 1})


def test_mock_mode_drops_read_spacing(settings):
    assert dashboard_settings(settings.model_copy(update={"pixxi_min_read_interval": 2.0})).pixxi_min_read_interval == 0
    real = settings.model_copy(update={"pixxi_mode": "real", "pixxi_min_read_interval": 2.0})
    assert dashboard_settings(real).pixxi_min_read_interval == 2.0


def test_leads_newest_first_and_rows_hide_personal_data(read_tools):
    leads, total = fetch_leads(read_tools)
    assert total == len(leads) and len(leads) >= 2
    times = [l.createTime for l in leads]
    assert times == sorted(times, reverse=True)
    row = lead_row(leads[0], layer1=True)
    assert row["Layer 1 note"] == "✅"
    for field in ("name", "phone", "email", "nationality", "gender"):
        assert field not in row


def test_notes_split_ai_and_human(read_tools, write_client, mock_client):
    write_client.add_note(ai_note(900001))
    mock_client.post("/mock/leads/900001/notes", json={"message": "Called the client, budget firm."})
    notes = lead_notes(read_tools, 900001)
    ai = [n for n in notes if n.ai is not None]
    human = [n for n in notes if n.ai is None]
    assert len(ai) == 1 and ai[0].human_text.startswith(f"[AI {AGENT_ID}]")
    assert "pixxi-agent-note" not in ai[0].human_text
    assert any(n.text == "Called the client, budget firm." for n in human)
    assert has_layer1_note(notes)
    assert not has_layer1_note([n for n in notes if n.ai is None])


def test_legacy_intake_note_counts_as_layer1(read_tools, write_client):
    write_client.add_note(ai_note(900001, agent_id="agent_1_intake"))  # 9 Nov runs, old id
    assert has_layer1_note(lead_notes(read_tools, 900001))


def test_new_in_last_24h():
    now = datetime(2026, 11, 9, 12, 0, tzinfo=PIXXI_TZ)
    leads = [Lead(id=1, createTime=now - timedelta(hours=2)), Lead(id=2, createTime=now - timedelta(days=3))]
    assert new_in_last(leads, now=now) == 1


def test_sqlite_reader_is_read_only_and_tolerates_missing_files(tmp_path):
    db = tmp_path / "state.sqlite"
    assert read_sqlite_rows(db, "webhook_log") == [] and not db.exists()  # never creates the file
    store = MiddlewareStore(db)
    store.log_webhook("ADD_LEADS", "910001", "accepted", "new event", {"id": 910001})
    store.log_webhook("ADD_LEAD_NOTE", "5", "ignored", "self-write: note carries the AI tag", {})
    store.record_write(910001, "note", AGENT_ID, "r1")
    store.close()
    rows = read_sqlite_rows(db, "webhook_log")
    assert [r["event"] for r in rows] == ["ADD_LEAD_NOTE", "ADD_LEADS"]  # newest first
    assert "payload" not in rows[0]
    assert count_ai_notes_written(db) == 1
    with pytest.raises(ValueError):
        read_sqlite_rows(db, "sqlite_master")


def test_jsonl_tail_and_llm_usage(tmp_path):
    path = tmp_path / "llm_calls.jsonl"
    rows = [{"ok": True, "input_tokens": 1000, "output_tokens": 200, "cost_usd": 0.0007, "model": "gpt-4.1-mini",
             "prompt": "agent_1_intake/v2"},
            {"ok": False, "input_tokens": None, "output_tokens": None, "cost_usd": None, "model": "gpt-4.1-mini",
             "prompt": "agent_1_intake/v2"}]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    usage = llm_usage(path)
    assert usage["calls"] == 2 and usage["errors"] == 1
    assert usage["input_tokens"] == 1000 and usage["cost_usd"] == pytest.approx(0.0007)
    assert usage["last_prompt"] == "agent_1_intake/v2"
    assert read_jsonl_tail(path, limit=5)[0]["ok"] is False  # newest first, bad line skipped
    assert llm_usage(tmp_path / "missing.jsonl")["calls"] == 0


def test_next_arrival_uses_unseen_seed_leads_then_copies():
    arrivals = load_arrivals()
    assert len(arrivals) == 5
    first = next_arrival(arrivals, existing=[])
    assert first["id"] == arrivals[0]["id"] and "createTime" not in first
    second = next_arrival(arrivals, existing=[Lead(id=arrivals[0]["id"])])
    assert second["id"] == arrivals[1]["id"]
    everything = [Lead(id=a["id"], name=a["name"]) for a in arrivals] + [Lead(id=1, name="Synthetic Lead X01")]
    extra = next_arrival(arrivals, existing=everything, rng=random.Random(0))
    assert "id" not in extra and extra["name"] == "Synthetic Lead X02"


def test_mock_control_simulates_humans_and_refuses_real_mode(settings, mock_client, read_tools):
    control = MockControl(settings, client=mock_client)
    created = control.new_lead(next_arrival(load_arrivals(), existing=[]))
    assert created["id"] == load_arrivals()[0]["id"]
    assert read_tools.find_lead(created["id"]) is not None
    control.human_note(created["id"], "Client confirmed budget.")
    assert any(n.text == "Client confirmed budget." for n in lead_notes(read_tools, created["id"]))

    real = MockControl(settings.model_copy(update={"pixxi_mode": "real"}), client=mock_client)
    with pytest.raises(RuntimeError):
        real.new_lead({})


# -- priority (M2 via Agent 2) -----------------------------------------------------------------

def score_note(lead_id, tier, hours, created, source="llm", reassign=False):
    ai = AgentNote(agent_id="agent_2_scoring", run_id="r", lead_id=lead_id, summary=f"Score 70 · {tier}",
                   rationale="r", decision={"score": 70, "priority_tier": tier, "contact_within_hours": hours,
                                            "priority_source": source, "reassignment_suggested": reassign})
    return NoteView(created=created, created_by=1, text=ai.to_message(), ai=ai)


def test_latest_priority_takes_the_newest_score_note():
    t = datetime(2026, 11, 29, 10, 0, tzinfo=PIXXI_TZ)
    notes = [score_note(1, "low", 72, t), score_note(1, "urgent", 3, t + timedelta(hours=1)),
             NoteView(created=t + timedelta(hours=2), created_by=5, text="human note", ai=None)]
    p = latest_priority(notes)
    assert (p["tier"], p["hours"], p["score"]) == ("urgent", 3, 70)
    assert latest_priority([NoteView(created=t, created_by=5, text="x", ai=None)]) is None


def test_priority_label_and_badge():
    assert priority_label({"tier": "urgent", "hours": 3}) == "🔴 urgent · 3 h"
    assert priority_label(None) == "—"
    badge = priority_badge({"priority_tier": "standard", "contact_within_hours": 24, "priority_source": "baseline",
                            "reassignment_suggested": True})
    assert "standard" in badge and "24 h" in badge and "baseline" in badge and "reassignment suggested" in badge
    assert priority_badge({"score": 50}) is None


def test_lead_row_has_a_priority_column(read_tools):
    leads, _ = fetch_leads(read_tools)
    row = lead_row(leads[0], layer1=True, priority={"tier": "low", "hours": 72})
    assert row["Priority"] == "🟢 low · 72 h"
    assert lead_row(leads[0], layer1=True)["Priority"] == "—"


def test_sort_urgent_first_then_newest():
    rows = [{"id": 1, "created": "2026-11-29 09:00"}, {"id": 2, "created": "2026-11-29 11:00"},
            {"id": 3, "created": "2026-11-29 10:00"}, {"id": 4, "created": "2026-11-29 12:00"}]
    pri = {1: {"tier": "urgent"}, 2: {"tier": "low"}, 3: {"tier": "urgent"}, 4: None}
    assert [r["id"] for r in sort_urgent_first(rows, pri)] == [3, 1, 2, 4]


def test_score_note_from_the_mock_shows_its_priority(read_tools, write_client):
    write_client.add_note(score_note(900001, "urgent", 2, None).ai)
    assert latest_priority(lead_notes(read_tools, 900001))["tier"] == "urgent"


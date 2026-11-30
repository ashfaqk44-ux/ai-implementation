"""Dashboard story (ui/story.py): C9 trace events -> plain-English steps and a flow diagram.
Runs real pipelines with the fake LLM to produce real traces; no Streamlit, no real model."""

import json

from src.agents.base import AgentResult
from src.audit.note import AgentNote
from src.audit.store import MiddlewareStore
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMService
from src.modules.profile_bootstrap import AGENT_ID as M1
from src.observability import Tracer
from src.orchestrator.graph import Orchestrator
from tests.conftest import SEED_DIR
from tests.fakes import FakeChatModel
from ui.story import (
    build_flow,
    build_story,
    flow_html,
    agent_loops,
    flow_html_vertical,
    llm_today,
    log_entries,
    read_runs,
    read_trace,
    recent_abstentions,
    recent_lead_ids,
    replay_frames,
    run_label,
    run_summary,
)

HYPOTHESIS = dict(buyer_type="investor", completion_preference="off_plan", financing="unknown",
                  listing_fit="inconsistent", confidence="medium", headline="Investor, off-plan",
                  rationale="r", to_confirm=["Timeline?", "Budget flexible?"])
SCORE = {"action": "propose", "reason": "Budget fits.", "proposal": {
    "score": 62, "confidence": "medium", "intent": "medium", "headline": "Fits budget",
    "factors": [{"factor": "budget fits", "effect": "raises", "weight": "medium"}]}}
M2 = {"tier": "urgent", "contact_within_hours": 3, "rationale": "Fresh lead."}


def new_lead_run(make_pipeline, settings, supervisor_answer):
    fake = FakeChatModel(HYPOTHESIS, supervisor_answer, SCORE, M2)
    p = make_pipeline(llm=LLMService(settings, chat_model=fake, log_path=None))
    arrival = next(l for l in json.loads((SEED_DIR / "arrivals.json").read_text(encoding="utf-8"))
                   if l["id"] == 910008)
    p.mock.post("/mock/leads", json=arrival)
    run = p.orchestrator.runs[0]
    return run, p.store.trace_events(run["run_id"])


def texts(events):
    return [s.text for s in build_story(events)]


def test_new_lead_story_reads_in_order(make_pipeline, settings):
    run, events = new_lead_run(make_pipeline, settings, {"next": "agent_2_scoring", "reason": "Score the new lead."})
    t = texts(events)
    assert t[0].startswith("Pixxi webhook: New lead created (ADD_LEADS), lead 910008. The webhook receiver (C3)")
    assert any("Orchestrator: policy rule, M1 Profile bootstrap runs first (no LLM call)" in x for x in t)
    assert any("Supervisor (LLM) selected the next agent → Agent 2 Scoring" in x for x in t)
    assert any("Agent 2 Scoring submitted a proposal; validation passed" in x for x in t)
    assert any("M2 Response prioritisation (called by Agent 2 Scoring): urgent → contact within 3 h" in x for x in t)
    assert any(x.startswith("Commit check (C4): 3 item(s) validated") for x in t)
    assert sum(x.startswith("Write client (C8) posted to Pixxi") for x in t) == 3  # 2 notes + 1 reminder
    assert t[-1].startswith("Run complete (completed): 2 note(s) and 1 reminder(s)")
    # The LLM is marked exactly on the steps it produced: M1, supervisor, Agent 2, M2.
    assert sum(s.llm for s in build_story(events)) == 4


def test_reads_are_merged_and_explained(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "finish", "reason": "Later."})
    t = texts(events)
    assert any(x.startswith("Orchestrator (C4) read the notes and activity log to evaluate agent eligibility") for x in t)
    m1_reads = [x for x in t if x.startswith("M1 Profile bootstrap read")]
    assert len(m1_reads) == 1 and "the lead" in m1_reads[0]  # several reads, one step


def test_supervisor_finishing_is_explained(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "finish", "reason": "Score after the call."})
    assert any("Supervisor (LLM) selected the next step → finish the run. “Score after the call.”" in x
               for x in texts(events))


def test_flow_lists_the_parts_this_run_went_through(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "agent_2_scoring", "reason": "Score it."})
    flow = [(n.label, n.state) for n in build_flow(events)]
    assert flow == [("📨 Pixxi webhook", "done"), ("🔔 C3 Webhook receiver", "done"), ("🧭 C4 Orchestrator", "done"),
                    ("M1 Profile bootstrap", "done"), ("Agent 2 Scoring", "done"),
                    ("M2 Response prioritisation", "done"), ("🛡️ C4 Commit check", "done"),
                    ("✅ C8 Write client", "done")]
    html = flow_html(build_flow(events))
    assert "Agent 2 Scoring" in html and "→" in html


def test_summary_counts_llm_calls_and_writes(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "agent_2_scoring", "reason": "Score it."})
    s = run_summary(events)
    assert (s["event"], s["outcome"], s["notes"], s["reminders"], s["llm_calls"]) == ("ADD_LEADS", "completed", 2, 1, 4)


class RogueAgent:
    agent_id = M1

    def run(self, state, tools, **_):
        return AgentResult(notes=[AgentNote(agent_id=M1, run_id="x", lead_id=999, summary="s", rationale="r")])


def test_refused_write_is_shown_as_an_error(read_tools, write_client, store):
    orch = Orchestrator(read_tools, write_client, {M1: RogueAgent()}, store=store)
    run = orch.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=900001))
    events = store.trace_events(run["run_id"])
    steps = build_story(events)
    refused = [s for s in steps if s.who == "Commit check"]
    assert refused and refused[0].status == "error" and "REJECTED" in refused[0].text
    assert [n.state for n in build_flow(events)][-2:] == ["error", "idle"]


def test_incomplete_llm_answer_is_explained_simply():
    events = [{"kind": "run_start", "actor": "C4", "ts": "2026-11-29T10:00:00", "payload": {"event": "ADD_LEADS",
                                                                                          "lead_id": 1}},
              {"kind": "error", "actor": "agent_2_scoring", "name": "llm.structured", "ts": "2026-11-29T10:00:01",
               "error": "LLMError: answer did not match ScoringAgentDecision: 1 validation error\nreason\n  Field required",
               "payload": {}}]
    step = build_story(events)[1]
    assert step.text == "Agent 2 Scoring: LLM response incomplete (missing field) → retrying."
    assert "Field required" in step.detail["error"]


def test_read_runs_and_trace_from_a_store_file(tmp_path):
    db = tmp_path / "s.sqlite"
    s = MiddlewareStore(db)
    t = Tracer(s, "add_leads-7-x", lead_id=7)
    t.emit("run_start", name="ADD_LEADS", payload={"event": "ADD_LEADS", "lead_id": 7})
    t.emit("run_end", name="completed", payload={"outcome": "completed"})
    Tracer(s, "add_leads-8-y", lead_id=8).emit("run_start", name="ADD_LEADS", payload={"event": "ADD_LEADS"})
    s.close()
    runs = read_runs(db)
    assert [r["trace_id"] for r in runs] == ["add_leads-8-y", "add_leads-7-x"]  # newest first
    assert [r["trace_id"] for r in read_runs(db, lead_id=7)] == ["add_leads-7-x"]
    assert [e["kind"] for e in read_trace(db, "add_leads-7-x")] == ["run_start", "run_end"]
    assert "New lead · lead 7" in run_label(runs[1])
    assert read_runs(tmp_path / "missing.sqlite") == [] and read_trace(tmp_path / "missing.sqlite", "x") == []


# -- the "Behind the scenes" panel of the My day tab ---------------------------------------------

def test_vertical_flow_has_the_same_boxes_top_to_bottom(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "agent_2_scoring", "reason": "Score it."})
    nodes = build_flow(events)
    html = flow_html_vertical(nodes)
    assert html.count("↓") == len(nodes) - 1 and "→" not in html.split("<div style=\"font-size:12px")[0]
    assert html.index("Pixxi webhook") < html.index("Agent 2 Scoring") < html.index("C8 Write client")
    assert "No run yet" in flow_html_vertical([])


def test_loop_steps_carry_their_step_number(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "agent_2_scoring", "reason": "Score it."})
    loop = [s for s in build_story(events) if s.loop_step is not None]
    assert loop and all(1 <= s.loop_step <= 4 for s in loop)
    assert all(s.loop_step is None for s in build_story(events) if s.who == "Commit check")


def test_log_entries_llm_today_and_abstentions(tmp_path):
    db = tmp_path / "s.sqlite"
    s = MiddlewareStore(db)
    done = Tracer(s, "add_leads-7-x", lead_id=7)
    done.emit("run_start", name="ADD_LEADS", payload={"event": "ADD_LEADS", "lead_id": 7})
    done.emit("llm_call", actor="agent_2_scoring", name="llm.structured", cost_usd=0.002)
    done.emit("commit_check", name="commit_check", payload={"passed": True})
    done.emit("write", name="add_note", payload={"agent_id": "agent_2_scoring", "summary": "Score 62"})
    done.emit("run_end", name="completed", payload={"outcome": "completed", "notes_posted": 1})
    unsure = Tracer(s, "add_lead_note-8-y", lead_id=8)  # asked the LLM, then abstained: shown
    unsure.emit("run_start", name="ADD_LEAD_NOTE", payload={"event": "ADD_LEAD_NOTE", "lead_id": 8})
    unsure.emit("llm_call", actor="agent_1_qualification", name="llm.structured", cost_usd=0.001)
    unsure.emit("abstain", actor="agent_1_qualification", name="result", payload={"reason": "note too vague"})
    early = Tracer(s, "scheduler-9-z", lead_id=9)  # code stopped before any LLM call: not shown
    early.emit("abstain", actor="agent_3_reengagement", name="result", payload={"reason": "not dormant"})
    s.close()

    entries = log_entries(db, runs=5)
    assert [e["trace_id"] for e in entries] == ["scheduler-9-z", "add_lead_note-8-y", "add_leads-7-x"]
    assert entries[-1]["rules_held"] and not entries[1]["rules_held"]  # badge only when something was written
    assert any("Write client (C8) posted" in st.text for st in entries[-1]["steps"])
    assert [e["trace_id"] for e in log_entries(db, lead_id=8)] == ["add_lead_note-8-y"]  # one lead only

    today = read_trace(db, "add_leads-7-x")[0]["ts"][:10]
    assert llm_today(db, today) == {"calls": 2, "cost_usd": 0.003}
    assert llm_today(db, "1999-01-01")["calls"] == 0

    abst = recent_abstentions(db)
    assert [(a["lead_id"], a["who"], a["reason"]) for a in abst] == [(8, "Agent 1 Qualification", "note too vague")]
    assert recent_abstentions(tmp_path / "missing.sqlite") == [] and log_entries(tmp_path / "missing.sqlite") == []


def test_recent_lead_ids_only_counts_fresh_runs():
    runs = [{"lead_id": 1, "started": "2026-11-30T10:00:30+00:00"},
            {"lead_id": 2, "started": "2026-11-30T09:00:00+00:00"},
            {"lead_id": None, "started": "2026-11-30T10:00:40+00:00"},
            {"lead_id": 3, "started": "bad"}]
    assert recent_lead_ids(runs, "2026-11-30T10:01:00+00:00") == {1}


# -- agent loops (lap cards) and replay ---------------------------------------------------------

def ev(kind, actor="agent_1_qualification", name=None, **payload):
    return {"kind": kind, "actor": actor, "name": name, "ts": "2026-11-30T10:00:00+00:00", "payload": payload}


def test_agent_loop_from_a_real_run(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "agent_2_scoring", "reason": "Score it."})
    loops = agent_loops(events)
    assert [l.who for l in loops] == ["Agent 2 Scoring"]  # M1 and M2 are modules: no loop card
    lap = loops[0].laps[0]
    assert (lap.step, lap.check, lap.result, loops[0].outcome) == (1, "✅ passed", "→ act: proposal to C4", "acted")
    assert "Fits budget" in lap.decided and lap.reason == "Budget fits."


def test_failed_check_shows_a_replan_lap():
    events = [ev("run_start", "C4", "ADD_LEAD_NOTE", event="ADD_LEAD_NOTE", lead_id=1),
              ev("decision", name="loop", step=1, action="read", reason="Need the listing.", read="listing", feedback="ok"),
              ev("decision", name="loop", step=2, action="propose", reason="Budget stated.",
                 proposal={"headline": "Buyer, 1.5M"}, problems=["quote for budget is not in the note"]),
              ev("decision", name="loop", step=3, action="propose", reason="Fixed quote.",
                 proposal={"headline": "Buyer, 1.5M"}, problems=[]),
              ev("decision", name="result", notes=["Layer 2 profile"]),
              ev("run_end", "C4", "completed", outcome="completed")]
    loop = agent_loops(events)[0]
    assert [l.step for l in loop.laps] == [1, 2, 3]
    assert loop.laps[0].decided == "read more: listing" and loop.laps[0].result == "↻ next lap"
    assert loop.laps[1].check.startswith("❌ 1 problem(s): quote for budget") and "re-plan" in loop.laps[1].result
    assert loop.laps[1].problems == ["quote for budget is not in the note"]
    assert loop.laps[2].check == "✅ passed" and loop.outcome == "acted"


def test_precheck_and_step_limit_abstains():
    pre = [ev("decision", "agent_3_reengagement", "loop", step=0, action="abstain", reason="lead is not dormant"),
           ev("abstain", "agent_3_reengagement", "result", reason="not dormant"), ev("run_end", "C4", "completed")]
    loop = agent_loops(pre)[0]
    assert (loop.laps[0].llm, loop.laps[0].decided, loop.outcome) == (False, "— (no LLM call)", "abstained")

    limit = [ev("decision", name="loop", step=4, action="propose", reason="r", proposal={}, problems=["bad"]),
             ev("decision", name="loop", step=4, action="abstain", reason="step limit of 4 reached"),
             ev("abstain", name="result", reason="step limit")]
    laps = agent_loops(limit)[0].laps
    assert len(laps) == 1 and "⏸️ abstain (step limit of 4 reached)" in laps[0].result


def test_an_unfinished_run_shows_the_agent_working():
    events = [ev("run_start", "C4", "ADD_LEAD_NOTE", event="ADD_LEAD_NOTE", lead_id=1),
              ev("llm_call", name="llm.structured")]
    assert agent_loops(events + [ev("decision", name="loop", step=1, action="read", read="x")])[0].outcome == "running"
    assert ("Agent 1 Qualification", "running") in [(n.label, n.state) for n in build_flow(events)]
    assert ("Agent 1 Qualification", "skipped") in [(n.label, n.state) for n in
                                                    build_flow(events + [ev("run_end", "C4", "completed")])]


def test_replay_frames_end_with_the_whole_run(make_pipeline, settings):
    _, events = new_lead_run(make_pipeline, settings, {"next": "agent_2_scoring", "reason": "Score it."})
    frames = replay_frames(events)
    assert frames == sorted(set(frames)) and frames[-1] == len(events)
    # every frame shows a different story, and the LLM decisions get their own frame
    stories = [[s.text for s in build_story(events[:n])] for n in frames]
    assert all(a != b for a, b in zip(stories, stories[1:]))
    assert any("submitted a proposal; validation passed" in st[-1] for st in stories)
    assert replay_frames([]) == []

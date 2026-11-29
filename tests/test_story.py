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
from ui.story import build_flow, build_story, flow_html, read_runs, read_trace, run_label, run_summary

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

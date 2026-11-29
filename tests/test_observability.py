"""C9 observability: tracer, traced wrappers, orchestrator wiring, export. No real LLM calls."""

import json

import pytest

from src.agents.base import AgentResult
from src.audit.note import AgentNote
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMService, load_prompt
from src.modules.profile_bootstrap import AGENT_ID, PROMPT_NAME, ProfileHypothesis
from src.observability import (
    EVENT_KINDS,
    TRACED_READS,
    TraceError,
    Tracer,
    TracedLLMService,
    TracedReadTools,
    TracedWriteClient,
)
from src.observability.export import export_run, main as export_main
from src.observability.tracer import MAX_STRING, shorten
from src.orchestrator.graph import Orchestrator
from tests.conftest import SEED_DIR
from tests.fakes import FakeChatModel

HYPOTHESIS = dict(buyer_type="investor", completion_preference="off_plan", financing="unknown",
                  listing_fit="inconsistent", confidence="medium", headline="Investor, 1-2BR off-plan",
                  rationale="Listing above budget.", to_confirm=["Timeline?", "Is the budget flexible?"])


def arrival(lead_id: int) -> dict:
    return next(l for l in json.loads((SEED_DIR / "arrivals.json").read_text(encoding="utf-8")) if l["id"] == lead_id)


def kinds(events) -> list[str]:
    return [e["kind"] for e in events]


# -- tracer -----------------------------------------------------------------------------

def test_tracer_stores_events_in_order(store):
    t = Tracer(store, "run-1", lead_id=5, scenario_id="scn")
    t.emit("run_start", payload={"event": "ADD_LEADS"})
    t.for_actor("m1_profile_bootstrap").emit("read", name="find_lead")
    t.emit("run_end")
    rows = store.trace_events("run-1")
    assert kinds(rows) == ["run_start", "read", "run_end"]
    assert [r["seq"] for r in rows] == [1, 2, 3]
    assert rows[0]["actor"] == "C4" and rows[1]["actor"] == "m1_profile_bootstrap"
    assert all(r["lead_id"] == 5 and r["scenario_id"] == "scn" for r in rows)
    assert rows[0]["payload"] == {"event": "ADD_LEADS"}
    assert store.trace_runs()[0]["trace_id"] == "run-1"


def test_unknown_event_kind_is_refused(store):
    with pytest.raises(TraceError):
        Tracer(store, "r").emit("guess")


def test_storage_failure_raises_trace_error(store):
    store.close()  # any database error must surface as TraceError
    with pytest.raises(TraceError):
        Tracer(store, "r").emit("run_start")


def test_payloads_are_kept_short():
    out = shorten({"text": "x" * (MAX_STRING + 50), "items": list(range(100)), "deep": {"a": {"b": {"c": {"d": {"e": 1}}}}}})
    assert len(out["text"]) < MAX_STRING + 30 and out["text"].endswith("(+50 chars)")
    assert len(out["items"]) == 21 and out["items"][-1] == "... (+80 items)"
    assert "..." in json.dumps(out["deep"])


# -- wrappers ---------------------------------------------------------------------------

def test_traced_reads_record_ids_and_counts_but_no_personal_data(read_tools, store):
    tracer = Tracer(store, "r")
    tools = TracedReadTools(read_tools, tracer.for_actor("m1_profile_bootstrap"))
    lead = tools.find_lead(900001)
    logs = list(tools.iter_activity_logs(900001))
    page = tools.list_leads(size=5)
    rows = store.trace_events("r")
    assert kinds(rows) == ["read", "read", "read"]
    assert [r["name"] for r in rows] == ["find_lead", "iter_activity_logs", "list_leads"]
    assert [r["step"] for r in rows] == [1, 2, 3]
    assert rows[0]["payload"]["result"] == {"found": True, "id": 900001}
    assert rows[1]["payload"]["result"]["items"] == len(logs)
    assert rows[2]["payload"]["result"]["items"] == len(page.items)
    dumped = json.dumps(rows)
    for value in (lead.name, lead.phone, lead.email):
        if value:
            assert str(value) not in dumped


def test_traced_reads_expose_only_read_operations(read_tools, store):
    tools = TracedReadTools(read_tools, Tracer(store, "r").for_actor("x"))
    for name in ("http", "settings", "close", "add_note"):
        with pytest.raises(AttributeError):
            getattr(tools, name)
    assert set(dir(tools)) == TRACED_READS


def test_failed_read_records_an_error(read_tools, store):
    tools = TracedReadTools(read_tools, Tracer(store, "r").for_actor("x"))
    with pytest.raises(Exception):
        tools.get_listing(424242)  # unknown listing: the mock answers with an error
    (row,) = store.trace_events("r")
    assert row["kind"] == "error" and row["name"] == "get_listing" and row["error"]


def test_traced_llm_records_prompt_model_tokens_and_output(settings, store):
    llm = LLMService(settings, chat_model=FakeChatModel(HYPOTHESIS, tokens=(300, 80)), log_path=None)
    traced = TracedLLMService(llm, Tracer(store, "r").for_actor(AGENT_ID))
    parsed, record = traced.structured(load_prompt(PROMPT_NAME),
                                       {"portal_facts": {}, "listing": None, "listing_check": {}, "missing_fields": []},
                                       ProfileHypothesis, run_id="r", agent_id=AGENT_ID)
    (row,) = store.trace_events("r")
    assert row["kind"] == "llm_call" and row["prompt"] == "m1_profile_bootstrap/v1"
    assert row["model"] == settings.llm_model
    assert (row["input_tokens"], row["output_tokens"]) == (300, 80) and row["cost_usd"] == record.cost_usd
    assert row["payload"]["output"]["listing_fit"] == "inconsistent"
    assert row["payload"]["variables"] == ["listing", "listing_check", "missing_fields", "portal_facts"]


def test_traced_llm_failure_records_an_error(settings, store):
    llm = LLMService(settings, log_path=None)  # test settings carry no API key
    traced = TracedLLMService(llm, Tracer(store, "r").for_actor(AGENT_ID))
    with pytest.raises(Exception, match="OPENAI_API_KEY"):
        traced.structured(load_prompt(PROMPT_NAME),
                          {"portal_facts": {}, "listing": None, "listing_check": {}, "missing_fields": []},
                          ProfileHypothesis, run_id="r", agent_id=AGENT_ID)
    (row,) = store.trace_events("r")
    assert row["kind"] == "error" and "OPENAI_API_KEY" in row["error"]


def test_traced_write_records_the_write(write_client, store):
    note = AgentNote(agent_id=AGENT_ID, run_id="r", lead_id=900001, summary="s", rationale="x")
    TracedWriteClient(write_client, Tracer(store, "r")).add_note(note)
    (row,) = store.trace_events("r")
    assert row["kind"] == "write" and row["name"] == "add_note" and row["lead_id"] == 900001
    assert row["payload"] == {"agent_id": AGENT_ID, "summary": "s"}
    assert len(store.writes()) == 1


# -- orchestrator wiring -----------------------------------------------------------------

FINISH_ANSWER = {"next": "finish", "reason": "Score later."}  # the supervisor's answer after M1


def fake_pipeline(make_pipeline, settings, *answers):
    """Full app pipeline with a fake LLM: M1's answer, then the supervisor finishes (no Agent 2)."""
    return make_pipeline(llm=LLMService(settings, chat_model=FakeChatModel(*(answers or (HYPOTHESIS, FINISH_ANSWER))),
                                        log_path=None))


def test_a_run_is_traced_end_to_end(make_pipeline, settings):
    p = fake_pipeline(make_pipeline, settings)
    p.mock.post("/mock/leads", json=arrival(910008))
    run = p.orchestrator.runs[0]
    assert run["outcome"] == "completed"
    rows = p.store.trace_events(run["run_id"])
    seq = kinds(rows)
    assert seq[0] == "run_start" and seq[-1] == "run_end"
    for kind in ("decision", "read", "llm_call", "commit_check", "write"):
        assert kind in seq, kind
    assert seq.index("llm_call") < seq.index("commit_check") < seq.index("write")
    assert {r["trace_id"] for r in rows} == {run["run_id"]}
    assert set(seq) <= EVENT_KINDS
    # Reads and the LLM call belong to M1; supervisor, commit and write belong to C4.
    # M1 reads the lead; C4 reads the activity log to check Agent 2's rule (needs a Layer 1 profile).
    assert {r["actor"] for r in rows if r["kind"] == "read"} == {AGENT_ID, "C4"}
    # M1's LLM call belongs to M1; the supervisor's choice (Agent 2 or finish) belongs to C4.
    assert [r["actor"] for r in rows if r["kind"] == "llm_call"] == [AGENT_ID, "C4"]
    assert {r["actor"] for r in rows if r["kind"] in ("run_start", "commit_check", "write", "run_end")} == {"C4"}
    route = next(r for r in rows if r["kind"] == "decision" and r["name"] == "supervisor")
    assert route["payload"]["choice"] == AGENT_ID and route["payload"]["by"] == "rule"
    # Every write to Pixxi in the ledger has a matching write event.
    assert len(p.store.writes()) == seq.count("write") == 1


def test_repeated_event_is_traced_as_abstain(make_pipeline, settings):
    p = fake_pipeline(make_pipeline, settings)
    p.mock.post("/mock/leads", json=arrival(910008))
    again = p.orchestrator.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=910008))
    rows = p.store.trace_events(again["run_id"])
    abstain = next(r for r in rows if r["kind"] == "abstain")
    assert abstain["actor"] == AGENT_ID and "already has a Layer 1 note" in abstain["payload"]["reason"]
    # M1 skips without an LLM call and nothing is written. (The supervisor may still ask whether
    # Agent 2 should score the lead, because a Layer 1 note now exists.)
    assert not [r for r in rows if r["kind"] == "llm_call" and r["actor"] == AGENT_ID]
    assert "write" not in kinds(rows)


def test_no_route_is_traced(make_pipeline):
    p = make_pipeline()
    run = p.orchestrator.handle(WebhookEvent(event="UPDATE_LEADS", payload={}, lead_id=910005))
    assert kinds(p.store.trace_events(run["run_id"])) == ["run_start", "decision", "run_end"]


def test_agent_error_is_traced_and_nothing_is_written(make_pipeline):
    p = make_pipeline()  # no API key: the LLM call fails
    run = p.orchestrator.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=910005))
    rows = p.store.trace_events(run["run_id"])
    errors = [r for r in rows if r["kind"] == "error"]
    assert run["outcome"] == "error" and errors and all(r["actor"] == AGENT_ID for r in errors)
    assert "write" not in kinds(rows) and p.store.writes() == []
    assert p.store.trace_events(run["run_id"], errors_only=True)


class RogueAgent:
    agent_id = AGENT_ID

    def run(self, state, tools, **_):
        return AgentResult(notes=[AgentNote(agent_id=AGENT_ID, run_id="x", lead_id=999, summary="s", rationale="r")])


def test_refused_commit_is_traced(read_tools, write_client, store):
    orch = Orchestrator(read_tools, write_client, {AGENT_ID: RogueAgent()}, store=store)
    run = orch.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=900001))
    rows = store.trace_events(run["run_id"])
    check = next(r for r in rows if r["kind"] == "commit_check")
    assert check["payload"]["passed"] is False and "lead 999" in check["error"]
    assert rows[-1]["kind"] == "run_end" and rows[-1]["payload"]["outcome"] == "error"
    assert store.writes() == []


class SpyAgent:
    agent_id = AGENT_ID

    def __init__(self):
        self.llm = object()
        self.seen = {}

    def run(self, state, tools, *, llm=None, **_):
        self.seen = {"tools": tools, "llm": llm}
        return AgentResult(state_updates={"m1": "skipped: spy"})


def test_agents_only_receive_traced_tools(read_tools, write_client, store):
    spy = SpyAgent()
    Orchestrator(read_tools, write_client, {AGENT_ID: spy}, store=store).handle(
        WebhookEvent(event="ADD_LEADS", payload={}, lead_id=900001))
    assert isinstance(spy.seen["tools"], TracedReadTools)
    assert isinstance(spy.seen["llm"], TracedLLMService)


def test_trace_failure_stops_the_run_before_any_write(make_pipeline, settings, monkeypatch):
    p = fake_pipeline(make_pipeline, settings)
    real = p.store.add_trace_event

    def failing(row):
        if row["kind"] == "commit_check":
            raise OSError("disk full")
        real(row)

    monkeypatch.setattr(p.store, "add_trace_event", failing)
    p.mock.post("/mock/leads", json=arrival(910008))
    run = p.orchestrator.runs[0]
    assert run["outcome"] == "error" and run["detail"].startswith("trace failed")
    assert p.store.writes() == [] and not [l for l in p.notes_for(910008)]


# -- export ------------------------------------------------------------------------------

def test_export_run_as_json(make_pipeline, settings, tmp_path):
    p = fake_pipeline(make_pipeline, settings)
    p.mock.post("/mock/leads", json=arrival(910008))
    run_id = p.orchestrator.runs[0]["run_id"]
    data = export_run(p.store, run_id)
    assert data["trace_id"] == run_id and data["llm_calls"] == 2 and data["errors"] == 0
    assert data["actors"] == ["C4", AGENT_ID] and data["events"] == len(data["trace"])
    json.dumps(data)  # serialisable


def test_export_command_reads_a_store_file(tmp_path, capsys):
    from src.audit.store import MiddlewareStore

    db = tmp_path / "s.sqlite"
    s = MiddlewareStore(db)
    Tracer(s, "run-x").emit("run_start")
    s.close()
    out = tmp_path / "run.json"
    assert export_main(["--db", str(db), "--run", "run-x", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["events"] == 1
    assert export_main(["--db", str(db), "--list"]) == 0 and "run-x" in capsys.readouterr().out
    assert export_main(["--db", str(db), "--run", "missing"]) == 1

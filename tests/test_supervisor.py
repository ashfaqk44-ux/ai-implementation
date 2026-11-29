"""C4 supervisor (gap 3): code enforces the rules, the LLM chooses among what is allowed.
Fake agents and a fake LLM; no real model calls."""

import json

import pytest

from src.agents.base import AgentResult
from src.audit.note import AgentNote, parse_message
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMService
from src.orchestrator.graph import FINISH, Orchestrator, SupervisorChoice
from src.orchestrator.policy import POLICY, RunFacts, candidates, eligible
from tests.conftest import SEED_DIR
from tests.fakes import FakeChatModel

M1, A1, A2, A4 = "m1_profile_bootstrap", "agent_1_qualification", "agent_2_scoring", "agent_4_recommendation"


class FakeAgent:
    """Returns one note (or nothing) and optional state updates; records each call."""

    def __init__(self, agent_id, *, note=True, updates=None, requests=None):
        self.agent_id = agent_id
        self.note = note
        self.updates = updates or {}
        self.requests = requests or []
        self.calls = 0

    def run(self, state, tools, *, run_id, **_):
        self.calls += 1
        notes = [AgentNote(agent_id=self.agent_id, run_id=run_id, lead_id=state["lead_id"],
                           summary=f"{self.agent_id} result", rationale="r")] if self.note else []
        return AgentResult(notes=notes, state_updates=self.updates, requests=self.requests)


def supervisor(*answers):
    """A fake supervisor LLM. Answers are 'agent id|reason' strings, dicts or callables."""
    def as_answer(a):
        if isinstance(a, str):
            nxt, _, reason = a.partition("|")
            return {"next": nxt, "reason": reason or "because"}
        return a
    fake = FakeChatModel(*(as_answer(a) for a in answers))
    return fake


@pytest.fixture
def make_orch(read_tools, write_client, store, settings):
    def make(agents, *answers, max_steps=4, with_llm=True):
        fake = supervisor(*answers) if answers else supervisor(FINISH)
        llm = LLMService(settings, chat_model=fake, log_path=None) if with_llm else None
        orch = Orchestrator(read_tools, write_client, {a.agent_id: a for a in agents}, store=store,
                            supervisor_llm=llm, max_steps=max_steps)
        return orch, fake, llm
    return make


def decisions(store, run_id):
    return [r["payload"] for r in store.trace_events(run_id, kind="decision") if r["name"] == "supervisor"]


def run(orch, event, lead_id):
    return orch.handle(WebhookEvent(event=event, payload={}, lead_id=lead_id))


# -- rules (code) -----------------------------------------------------------------------

def test_candidates_follow_the_event_and_registered_agents():
    assert candidates("ADD_LEADS", {M1, A2}) == [M1, A2]
    assert candidates("ADD_LEADS", {A2}) == [A2]
    assert candidates("UPDATE_LEADS", {M1}) == []
    assert candidates("SCHEDULER", {M1, "agent_3_reengagement"}) == ["agent_3_reengagement"]


def test_rules_block_with_a_reason(read_tools):
    facts = RunFacts("ADD_LEAD_NOTE", {"lead_id": 900001}, read_tools)  # no human note, no Layer 1
    allowed, blocked = eligible(facts, [A1, A2, A4], done=[])
    assert allowed == []
    assert "human-written note" in blocked[A1] and "Layer 1" in blocked[A2] and "Layer 2" in blocked[A4]
    facts = RunFacts("ADD_LEAD_NOTE", {"lead_id": 900002, "layer": 2}, read_tools)  # has a human note
    allowed, blocked = eligible(facts, [A1, A2, A4], done=[A2])  # done agents never run twice
    assert allowed == [A1] and "waits for agent_1_qualification" in blocked[A4]  # recommend after qualifying
    assert eligible(facts, [A1, A2, A4], done=[A2, A1])[0] == [A4]


def test_reverse_match_needs_only_layer1(read_tools):
    facts = RunFacts("ADD_LISTINGS", {"lead_id": 900001, "layer": 1}, read_tools)
    assert eligible(facts, [A4], done=[])[0] == [A4]


def test_every_agent_needs_a_policy_spec(read_tools, write_client):
    with pytest.raises(ValueError, match="policy spec"):
        Orchestrator(read_tools, write_client, {"agent_9_unknown": FakeAgent("agent_9_unknown")})


def test_policy_covers_the_design_agents():
    assert set(POLICY) == {M1, A1, A2, "agent_3_reengagement", A4}


# -- supervisor flow ----------------------------------------------------------------------

def test_new_lead_runs_m1_first_by_rule_without_an_llm_call(make_orch, store):
    m1 = FakeAgent(M1, updates={"layer": 1, "m1": "bootstrapped"})
    orch, fake, llm = make_orch([m1])
    r = run(orch, "ADD_LEADS", 900001)
    assert r["outcome"] == "completed" and r["route"] == [M1]
    d = decisions(store, r["run_id"])
    assert (d[0]["choice"], d[0]["by"]) == (M1, "rule")
    assert (d[1]["choice"], d[1]["by"], d[1]["reason"]) == (FINISH, "rule", "no allowed option left")
    assert llm.calls_made == 0


def test_supervisor_llm_chooses_the_next_agent(make_orch, store):
    m1, a2 = FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)
    orch, fake, llm = make_orch([m1, a2], f"{A2}|New lead has a Layer 1 profile; score it.")
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1, A2] and r["outcome"] == "completed" and r["notes_posted"] == 2
    d = decisions(store, r["run_id"])
    assert [(x["choice"], x["by"]) for x in d] == [(M1, "rule"), (A2, "llm"), (FINISH, "rule")]
    assert d[1]["options"] == [A2] and "score it" in d[1]["reason"]
    assert llm.calls_made == 1  # third step: nothing left, so no LLM call
    (call,) = store.trace_events(r["run_id"], kind="llm_call")
    assert call["actor"] == "C4" and call["prompt"] == "c4_supervisor/v1"


def test_supervisor_can_finish_and_the_earlier_note_is_still_posted(make_orch, store):
    m1, a2 = FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)
    orch, _, _ = make_orch([m1, a2], f"{FINISH}|Score later, after the agent confirms details.")
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1] and a2.calls == 0 and r["notes_posted"] == 1
    assert decisions(store, r["run_id"])[1]["by"] == "llm"


def test_a_choice_that_is_not_allowed_is_refused(make_orch, store):
    m1, a2 = FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)
    orch, _, _ = make_orch([m1, a2], "agent_4_recommendation|match it")
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1] and a2.calls == 0
    d = decisions(store, r["run_id"])[1]
    assert d["by"] == "refused" and d["choice"] == FINISH and "not allowed" in d["reason"]


def test_blocked_agents_and_reasons_are_traced(make_orch, store):
    a1 = FakeAgent(A1)
    orch, _, llm = make_orch([a1])
    r = run(orch, "ADD_LEAD_NOTE", 900001)  # no human note on this lead
    assert r["outcome"] == "skipped" and a1.calls == 0 and llm.calls_made == 0
    d = decisions(store, r["run_id"])[0]
    assert d["blocked"] == {A1: "needs at least one human-written note"} and d["choice"] == FINISH
    # The rule read the activity log as C4, and the read is in the trace.
    reads = store.trace_events(r["run_id"], kind="read")
    assert reads and {x["actor"] for x in reads} == {"C4"}


def test_allowed_agent_still_needs_the_supervisors_choice(make_orch, store):
    a1 = FakeAgent(A1)
    orch, fake, _ = make_orch([a1], f"{A1}|A human note arrived.")
    r = run(orch, "ADD_LEAD_NOTE", 900002)  # this lead has a human note
    assert r["route"] == [A1] and a1.calls == 1
    sent = str(fake.calls[0])
    assert A1 in sent and "Agent 1 Qualification" in sent


def test_supervisor_prompt_carries_no_personal_data(make_orch, read_tools):
    m1, a2 = FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)
    orch, fake, _ = make_orch([m1, a2], FINISH)
    run(orch, "ADD_LEADS", 900001)
    lead = read_tools.find_lead(900001)
    sent = str(fake.calls[0])
    for value in (lead.name, lead.phone, lead.email, lead.nationality):
        if value:
            assert str(value) not in sent


def test_requests_from_agents_reach_the_supervisor(make_orch):
    m1 = FakeAgent(M1, updates={"layer": 1}, requests=["agent_2: score this lead"])
    orch, fake, _ = make_orch([m1, FakeAgent(A2)], FINISH)
    run(orch, "ADD_LEADS", 900001)
    assert "agent_2: score this lead" in str(fake.calls[0])


def test_llm_error_is_retried_once(make_orch, store):
    attempts = []

    def flaky(schema, messages):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("timeout")
        return {"next": A2, "reason": "second try"}

    orch, _, llm = make_orch([FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)], flaky)
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1, A2] and len(attempts) == 2
    assert len(store.trace_events(r["run_id"], kind="error")) == 1  # the failed attempt is traced


def test_llm_failing_twice_means_abstain(make_orch, store):
    def broken(schema, messages):
        raise RuntimeError("provider down")

    a2 = FakeAgent(A2)
    orch, _, _ = make_orch([FakeAgent(M1, updates={"layer": 1}), a2], broken)
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1] and a2.calls == 0 and r["outcome"] == "completed"
    d = decisions(store, r["run_id"])[1]
    assert d["by"] == "abstain" and "failed twice" in d["reason"]


def test_spend_limit_means_abstain_without_retry(read_tools, write_client, store, settings):
    llm = LLMService(settings.model_copy(update={"llm_max_calls_per_process": 0}),
                     chat_model=supervisor(A2), log_path=None)
    a2 = FakeAgent(A2)
    orch = Orchestrator(read_tools, write_client, {M1: FakeAgent(M1, updates={"layer": 1}), A2: a2},
                        store=store, supervisor_llm=llm)
    r = run(orch, "ADD_LEADS", 900001)
    assert a2.calls == 0 and decisions(store, r["run_id"])[1]["by"] == "abstain"


def test_step_limit_is_enforced(make_orch, store):
    orch, _, llm = make_orch([FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)], A2, max_steps=1)
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1] and llm.calls_made == 0
    assert "step limit" in decisions(store, r["run_id"])[1]["reason"]


def test_without_a_supervisor_llm_the_first_allowed_option_runs(make_orch, store):
    orch, _, _ = make_orch([FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)], with_llm=False)
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1, A2] and decisions(store, r["run_id"])[1]["by"] == "fallback"


def test_supervisor_choice_schema():
    assert SupervisorChoice(next="finish", reason="r").next == FINISH


# -- the real M1 through the supervisor --------------------------------------------------

def test_real_m1_through_the_supervisor_with_fake_llm(make_pipeline, settings):
    hypothesis = dict(buyer_type="investor", completion_preference="off_plan", financing="unknown",
                      listing_fit="inconsistent", confidence="medium", headline="h", rationale="r",
                      to_confirm=["Timeline?", "Budget flexible?"])
    finish = {"next": FINISH, "reason": "Score later."}
    p = make_pipeline(llm=LLMService(settings, chat_model=FakeChatModel(hypothesis, finish), log_path=None))
    arrival = next(l for l in json.loads((SEED_DIR / "arrivals.json").read_text(encoding="utf-8"))
                   if l["id"] == 910008)
    p.mock.post("/mock/leads", json=arrival)
    r = p.orchestrator.runs[0]
    assert r["outcome"] == "completed" and r["route"] == [M1]
    # M1 by rule, then a real choice (Agent 2 or finish): one supervisor LLM call, which finishes.
    assert p.llm.calls_made == 2
    d = decisions(p.store, r["run_id"])
    assert [(x["choice"], x["by"]) for x in d] == [(M1, "rule"), (FINISH, "llm")] and d[1]["options"] == [A2]
    notes = [n for n in (parse_message(l["message"]) for l in p.notes_for(910008)) if n]
    assert [n.agent_id for n in notes] == [M1]


def test_supervisor_answer_without_a_reason_is_accepted(make_orch, store):
    orch, _, _ = make_orch([FakeAgent(M1, updates={"layer": 1}), FakeAgent(A2)], {"next": A2})
    r = run(orch, "ADD_LEADS", 900001)
    assert r["route"] == [M1, A2]
    d = decisions(store, r["run_id"])[1]
    assert (d["by"], d["reason"]) == ("llm", "no reason given")

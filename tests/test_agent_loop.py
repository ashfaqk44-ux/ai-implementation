"""Agent loop base (gap 4): read, reason, check, act or abstain; step limit 4; one retry.
A demo agent with a fake LLM; no real model calls."""

from pathlib import Path

import pytest
from pydantic import BaseModel

from src.agents.base import AgentResult
from src.agents.loop import BaseAgent, LoopContext, ReadOption, decision_model
from src.audit.note import AgentNote
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMService
from src.observability import TraceError, Tracer, TracedLLMService, TracedReadTools
from src.orchestrator.graph import Orchestrator
from tests.fakes import FakeChatModel

AGENT = "agent_2_scoring"  # demo agent registered under a policy id so C4 can run it


class DemoProposal(BaseModel):
    score: int
    summary: str


def read_notes(tools, ctx: LoopContext):
    return {"notes": sum(1 for _ in tools.iter_activity_logs(ctx.lead_id))}


def read_budget(tools, ctx: LoopContext):
    lead = tools.find_lead(ctx.lead_id)
    return {"budget_max": lead.budget_max}


class DemoAgent(BaseAgent[DemoProposal]):
    agent_id = AGENT
    Proposal = DemoProposal
    PROMPT_NAME = "demo_loop_v1"
    prompts_dir = Path(__file__).parent / "prompts"
    read_menu = {
        "notes": ReadOption("Number of activity-log entries on the lead", read_notes),
        "budget": ReadOption("The lead's maximum budget in AED", read_budget),
    }

    def perceive(self, ctx):
        ctx.facts = {"lead_id": ctx.lead_id, "client_type": ctx.tools.find_lead(ctx.lead_id).clientType}

    def check(self, ctx, proposal):
        return [] if 0 <= proposal.score <= 100 else [f"score {proposal.score} is outside 0-100"]

    def act(self, ctx, proposal, reason):
        return AgentResult(notes=[AgentNote(agent_id=self.agent_id, run_id=ctx.run_id, lead_id=ctx.lead_id,
                                            summary=proposal.summary, rationale=reason,
                                            decision={"score": proposal.score})],
                           state_updates={"score": {"value": proposal.score}})


def read(name, args=None, reason="need it"):
    return {"action": "read", "read": name, "read_args": args or {}, "reason": reason}


def propose(score, reason="facts support it"):
    return {"action": "propose", "proposal": {"score": score, "summary": f"Score {score}"}, "reason": reason}


def abstain(reason):
    return {"action": "abstain", "reason": reason}


@pytest.fixture
def make(settings, read_tools, store):
    def build(*answers, llm_settings=None):
        fake = FakeChatModel(*answers)
        llm = LLMService(llm_settings or settings, chat_model=fake, log_path=None)
        tracer = Tracer(store, "loop-run", lead_id=900001).for_actor(AGENT)
        agent = DemoAgent(llm, settings)
        tools = TracedReadTools(read_tools, tracer)

        def go():
            return agent.run({"lead_id": 900001}, tools, run_id="loop-run",
                             llm=TracedLLMService(llm, tracer), tracer=tracer)
        return go, fake, llm
    return build


def loop_events(store):
    return [r["payload"] for r in store.trace_events("loop-run", kind="decision") if r["name"] == "loop"]


def test_decision_schema_carries_the_agent_proposal():
    schema = decision_model(DemoProposal, "DemoDecision")
    d = schema.model_validate(propose(70))
    assert d.action == "propose" and isinstance(d.proposal, DemoProposal)
    assert schema.model_validate(abstain("x")).proposal is None


def test_propose_at_once_acts(make, store):
    go, fake, llm = make(propose(70))
    result = go()
    assert [n.decision["score"] for n in result.notes] == [70]
    assert result.state_updates[AGENT] == "acted" and result.state_updates[f"{AGENT}_steps"] == 1
    assert llm.calls_made == 1
    assert [e["action"] for e in loop_events(store)] == ["propose"]
    assert "client_type" in str(fake.calls[0])  # perceive facts reach the LLM


def test_agent_chooses_what_to_read_then_proposes(make, store):
    go, fake, _ = make(read("budget"), propose(80))
    result = go()
    assert result.notes and result.state_updates[f"{AGENT}_steps"] == 2
    assert "budget_max" in str(fake.calls[1])  # the read result is in the next prompt
    reads = [r["name"] for r in store.trace_events("loop-run", kind="read")]
    assert reads == ["find_lead", "find_lead"]  # perceive, then the chosen budget read
    assert [e["action"] for e in loop_events(store)] == ["read", "propose"]


def test_unknown_or_repeated_reads_are_not_executed(make, store):
    go, fake, _ = make(read("salary"), read("notes"), read("notes"), propose(50))
    result = go()
    history = [e for e in loop_events(store) if e["action"] == "read"]
    assert "not on the read menu" in history[0]["feedback"]
    assert history[1]["feedback"] == "ok"
    assert "already read" in history[2]["feedback"]
    assert result.notes  # step 4 proposed
    assert [r["name"] for r in store.trace_events("loop-run", kind="read")].count("iter_activity_logs") == 1


def test_failed_check_makes_the_agent_replan(make, store):
    go, fake, _ = make(propose(140), propose(90))
    result = go()
    assert result.notes[0].decision["score"] == 90
    first = loop_events(store)[0]
    assert first["problems"] == ["score 140 is outside 0-100"]
    assert "outside 0-100" in str(fake.calls[1])  # the problem is fed back to the LLM


def test_abstain_is_a_normal_result_with_a_reason(make, store):
    go, _, _ = make(abstain("Not enough data to score."))
    result = go()
    assert result.notes == [] and result.reminders == []
    assert result.state_updates[AGENT] == "abstained: Not enough data to score."
    assert loop_events(store)[-1]["action"] == "abstain"


def test_step_limit_ends_in_abstain(make, store):
    go, _, llm = make(read("notes"), read("budget"), read("notes"), read("budget"), propose(10))
    result = go()
    assert result.notes == [] and "step limit of 4" in result.state_updates[AGENT]
    assert llm.calls_made == 4


def test_llm_error_is_retried_once(make):
    attempts = []

    def flaky(schema, messages):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("timeout")
        return propose(60)

    go, _, _ = make(flaky)
    assert go().notes and len(attempts) == 2


def test_llm_failing_twice_abstains_with_the_error(make, store):
    def broken(schema, messages):
        raise RuntimeError("provider down")

    go, _, _ = make(broken)
    result = go()
    assert result.notes == [] and "reason failed twice" in result.state_updates[AGENT]
    assert len(store.trace_events("loop-run", kind="error")) == 2  # both attempts are traced


def test_spend_limit_abstains_without_retry(make, settings):
    go, fake, _ = make(propose(60), llm_settings=settings.model_copy(update={"llm_max_calls_per_process": 0}))
    result = go()
    assert "spend limit" in result.state_updates[AGENT] and fake.calls == []


def test_failed_read_is_retried_then_reported_to_the_llm(make, read_tools, monkeypatch):
    real = read_tools.find_lead
    calls = []

    def find_lead(lead_id):
        calls.append(lead_id)
        if len(calls) == 1:
            return real(lead_id)  # perceive works
        raise RuntimeError("HTTP 500")  # the chosen budget read fails, also on the retry

    monkeypatch.setattr(read_tools, "find_lead", find_lead)
    go, fake, _ = make(read("budget"), propose(40))
    result = go()
    assert len(calls) == 3  # perceive + the read + one retry
    assert result.notes  # the agent could still propose after the failed read
    assert "read budget failed twice: RuntimeError: HTTP 500" in str(fake.calls[1])


def test_trace_failure_is_never_turned_into_an_abstain(make, store, monkeypatch):
    go, _, _ = make(propose(70))

    def broken(row):
        raise OSError("disk full")

    monkeypatch.setattr(store, "add_trace_event", broken)
    with pytest.raises(TraceError):
        go()


def test_no_personal_data_in_the_prompt(make, read_tools):
    go, fake, _ = make(read("budget"), propose(70))
    go()
    lead = read_tools.find_lead(900001)
    sent = str(fake.calls)
    for value in (lead.name, lead.phone, lead.email, lead.nationality):
        if value:
            assert str(value) not in sent


def test_loop_agent_through_the_orchestrator(read_tools, write_client, store, settings):
    llm = LLMService(settings, chat_model=FakeChatModel(read("notes"), propose(75)), log_path=None)
    orch = Orchestrator(read_tools, write_client, {AGENT: DemoAgent(llm, settings)}, store=store)
    run = orch.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=900001))
    # agent_2_scoring needs a Layer 1 note; lead 900001 has none, so the rule blocks it.
    assert run["outcome"] == "skipped" and llm.calls_made == 0

    from src.modules.profile_bootstrap import AGENT_ID as M1
    write_client.add_note(AgentNote(agent_id=M1, run_id="r0", lead_id=900001, summary="Layer 1", rationale="r",
                                    decision={"layer": 1}))
    run = orch.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=900001))
    assert run["outcome"] == "completed" and run["route"] == [AGENT]
    rows = store.trace_events(run["run_id"])
    loop = [r for r in rows if r["kind"] == "decision" and r["name"] == "loop"]
    assert [r["payload"]["action"] for r in loop] == ["read", "propose"]
    assert {r["actor"] for r in loop} == {AGENT}
    assert any(r["kind"] == "write" for r in rows)


def test_answers_without_a_reason_still_work(make, store):
    # gpt-4.1-mini sometimes leaves out "reason" (seen in the 29 Nov demo on lead 910004).
    go, _, llm = make({"action": "read", "read": "notes"},
                      {"action": "propose", "proposal": {"score": 55, "summary": "Score 55"}})
    result = go()
    assert result.notes and result.notes[0].rationale == "no reason given" and llm.calls_made == 2
    assert [e["reason"] for e in loop_events(store)] == ["no reason given", "no reason given"]


def test_abstain_without_a_reason_still_abstains(make):
    go, _, _ = make({"action": "abstain"})
    assert go().state_updates[AGENT] == "abstained: no reason given"

"""Agent 2 Scoring (gap 6): score from Layer 1 / Layer 2, M2 priority, reminder for urgent leads.
Fake LLM only; no real model calls."""

import json

import pytest

from src.agents.scoring import AGENT_ID, PROMPT_NAME, ScoreProposal, ScoringAgent, check_score
from src.audit.note import AgentNote, parse_message
from src.llm.service import LLMService, load_prompt
from src.observability import Tracer, TracedLLMService, TracedReadTools
from src.orchestrator.policy import RunFacts, eligible
from src.modules.profile_bootstrap import AGENT_ID as M1
from tests.conftest import SEED_DIR
from tests.fakes import FakeChatModel

A1 = "agent_1_qualification"
LAYER1 = {"layer": 1, "buyer_type": "investor", "completion_preference": "off_plan", "financing": "unknown",
          "listing_fit": "consistent", "confidence": "medium"}


def proposal(score=62, confidence="medium", intent="medium", factors=None, headline="Investor, off-plan, budget fits"):
    return {"score": score, "confidence": confidence, "intent": intent, "headline": headline,
            "factors": factors if factors is not None else [{"factor": "budget fits the listing", "effect": "raises", "weight": "medium"},
                                   {"factor": "no human contact yet", "effect": "lowers", "weight": "small"}]}


def propose(**kw):
    return {"action": "propose", "proposal": proposal(**kw), "reason": "Portal data and listing fit."}


def m2(tier="urgent", hours=3, suggestion=None):
    return {"tier": tier, "contact_within_hours": hours, "rationale": "Fresh lead with a fitting budget.",
            "reassignment_suggestion": suggestion}


def m1_note(lead_id):
    return AgentNote(agent_id=M1, run_id="r0", lead_id=lead_id, summary="Layer 1 profile", rationale="r",
                     decision=LAYER1)


@pytest.fixture
def run_agent(settings, read_tools, store, write_client):
    def go(*answers, lead_id=900001, state=None, with_m1_note=True, agent_settings=None):
        if with_m1_note:
            write_client.add_note(m1_note(lead_id))
        s = agent_settings or settings
        fake = FakeChatModel(*answers)
        llm = LLMService(s, chat_model=fake, log_path=None)
        tracer = Tracer(store, "s-run", lead_id=lead_id).for_actor(AGENT_ID)
        agent = ScoringAgent(llm, s)
        result = agent.run(state or {"lead_id": lead_id}, TracedReadTools(read_tools, tracer), run_id="s-run",
                           llm=TracedLLMService(llm, tracer), tracer=tracer)
        return result, fake, llm
    return go


# -- code checks ---------------------------------------------------------------------------

def test_valid_score_passes():
    assert check_score(ScoreProposal(**proposal()), layer=1, confirmed_intent=None) == []


@pytest.mark.parametrize("kw,layer,intent,problem", [
    (dict(score=140), 1, None, "outside 0-100"),
    (dict(confidence="high"), 1, None, "confidence cannot be high"),
    (dict(intent="medium"), 2, "high", "confirmed Layer 2 intent is high"),
    (dict(intent="high", score=20), 1, None, "contradictory"),
    (dict(intent="low", score=90), 1, None, "contradictory"),
    (dict(factors=[]), 1, None, "1 to 6 factors"),
    (dict(factors=[{"factor": "British nationals buy fast", "effect": "raises", "weight": "large"}]), 1, None,
     "protected attribute"),
])
def test_score_rules(kw, layer, intent, problem):
    problems = check_score(ScoreProposal(**proposal(**kw)), layer=layer, confirmed_intent=intent)
    assert any(problem in p for p in problems), problems


def test_mortgage_and_international_are_not_protected_words():
    p = ScoreProposal(**proposal(factors=[{"factor": "mortgage approved", "effect": "raises", "weight": "large"},
                                          {"factor": "international investor", "effect": "raises", "weight": "small"}]))
    assert check_score(p, layer=1, confirmed_intent=None) == []


# -- the agent -----------------------------------------------------------------------------

def test_score_with_m2_priority_and_reminder_for_urgent(run_agent, store):
    result, fake, llm = run_agent(propose(), m2("urgent", 3))
    (note,) = result.notes
    assert note.summary.startswith("Score 62 (medium confidence) · urgent, contact within 3 h: ")
    assert note.decision["score"] == 62 and note.decision["priority_tier"] == "urgent"
    assert note.decision["contact_within_hours"] == 3 and note.decision["priority_source"] == "llm"
    assert note.input_signals["m2"]["prompt"] == "m2_prioritisation/v1"
    (reminder,) = result.reminders
    assert reminder.agent_id == AGENT_ID and reminder.participants == [2031] and "urgent" in reminder.title
    assert result.state_updates["score"]["value"] == 62 and result.state_updates["priority"]["priority_tier"] == "urgent"
    assert llm.calls_made == 2  # Agent 2 once + M2 once
    assert [r["name"] for r in store.trace_events("s-run", kind="decision")][-1] == "m2_prioritisation"
    assert parse_message(note.to_message()) == note


def test_standard_priority_writes_no_reminder(run_agent):
    result, _, _ = run_agent(propose(), m2("standard", 12))
    assert result.notes and result.reminders == []
    assert "standard, contact within 12 h" in result.notes[0].summary


def test_reassignment_is_only_a_suggestion(run_agent):
    read = {"action": "read", "read": "assigned_agent_workload", "reason": "check the queue"}
    result, fake, _ = run_agent(read, propose(), m2("urgent", 2, "Consider a colleague with capacity."))
    note = result.notes[0]
    assert note.decision["reassignment_suggested"] is True
    assert note.action_items[0].startswith("Suggestion for a manager (not done by the system)")
    assert note.input_signals["m2"]["inputs"]["agent_active_leads"] is not None  # workload went to M2
    assert "assigned_agent_active_leads" in str(fake.calls[1])


def test_no_layer1_profile_abstains_without_an_llm_call(run_agent):
    result, _, llm = run_agent(propose(), m2(), with_m1_note=False)
    assert result.notes == [] and "no Layer 1 profile" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_no_new_profile_since_the_last_score_abstains(run_agent, write_client):
    write_client.add_note(m1_note(900001))
    write_client.add_note(AgentNote(agent_id=AGENT_ID, run_id="r1", lead_id=900001, summary="Score 50",
                                    rationale="r", decision={"score": 50}))
    result, _, llm = run_agent(propose(), m2(), with_m1_note=False)
    assert result.notes == [] and "no new profile" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_fresh_layer2_profile_from_this_run_is_used(run_agent):
    # Agent 1 ran earlier in the same run: its profile is in the state, not yet in Pixxi.
    state = {"lead_id": 900002, "layer": 2, "profile": {"layer": 2, "intent_level": "high", "financing": "cash"}}
    result, fake, llm = run_agent(propose(intent="medium"), propose(score=80, confidence="high", intent="high"),
                                  m2("urgent", 2), lead_id=900002, state=state)
    assert result.notes[0].decision["score"] == 80 and result.notes[0].decision["layer"] == 2
    assert "confirmed Layer 2 intent is high" in str(fake.calls[1])  # first proposal sent back
    assert llm.calls_made == 3


def test_m2_failing_still_writes_the_score(run_agent):
    def answers(schema, messages):
        if schema.__name__ == "PriorityAssessment":
            raise RuntimeError("provider down")
        return propose()

    result, _, _ = run_agent(answers)
    note = result.notes[0]
    assert "priority_tier" not in note.decision and "failed twice" in note.decision["priority_error"]
    assert result.reminders == [] and note.summary.startswith("Score 62 (medium confidence): ")


def test_without_m2_the_baseline_is_used(run_agent, settings):
    off = settings.model_copy(update={"m2_enabled": False})
    result, _, llm = run_agent(propose(), agent_settings=off)
    assert result.notes[0].decision["priority_source"] == "baseline"
    assert result.notes[0].decision["contact_within_hours"] == 24 and llm.calls_made == 1


def test_no_personal_or_protected_data_in_the_prompt(run_agent, read_tools):
    result, fake, _ = run_agent(propose(), m2())
    lead = read_tools.find_lead(900001)
    sent = str(fake.calls)
    for value in (lead.name, lead.phone, lead.email, lead.nationality, lead.gender,
                  lead.agentInfo.name if lead.agentInfo else None,
                  '"_lead"', '"_client_name"'):  # code-only keys, quoted so "agent_active_leads" does not match
        if value:
            assert str(value) not in sent


def test_prompt_file_is_versioned():
    assert load_prompt(PROMPT_NAME).ref == "agent_2_scoring/v1"


# -- rules and the full app --------------------------------------------------------------------

def test_agent_2_waits_for_agent_1_on_a_human_note(read_tools, write_client):
    write_client.add_note(m1_note(900002))  # 900002 also has a human note
    facts = RunFacts("ADD_LEAD_NOTE", {"lead_id": 900002}, read_tools)
    allowed, blocked = eligible(facts, [A1, AGENT_ID], done=[])
    assert allowed == [A1] and "waits for agent_1_qualification" in blocked[AGENT_ID]
    assert eligible(facts, [A1, AGENT_ID], done=[A1])[0] == [AGENT_ID]


def test_new_lead_gets_m1_then_agent_2_with_priority(make_pipeline, settings):
    hypothesis = dict(buyer_type="investor", completion_preference="off_plan", financing="unknown",
                      listing_fit="inconsistent", confidence="medium", headline="h", rationale="r",
                      to_confirm=["Timeline?", "Budget flexible?"])
    fake = FakeChatModel(hypothesis, {"next": AGENT_ID, "reason": "New lead with a Layer 1 profile."},
                         propose(), m2("urgent", 3))
    p = make_pipeline(llm=LLMService(settings, chat_model=fake, log_path=None))
    arrival = next(l for l in json.loads((SEED_DIR / "arrivals.json").read_text(encoding="utf-8"))
                   if l["id"] == 910008)
    p.mock.post("/mock/leads", json=arrival)
    run = p.orchestrator.runs[0]
    assert run["outcome"] == "completed" and run["route"] == [M1, AGENT_ID]
    assert run["notes_posted"] == 2 and run["reminders_posted"] == 1
    notes = [n for n in (parse_message(l["message"]) for l in p.notes_for(910008)) if n]
    assert [n.agent_id for n in notes] == [M1, AGENT_ID]
    assert notes[1].decision["priority_tier"] == "urgent"
    assert len(p.state.reminders) == 1 and p.state.reminders[0]["title"].startswith("[AI]")
    assert p.llm.calls_made == 4 and p.state.forbidden_calls == []
    assert len(p.orchestrator.runs) == 1  # the reminder's own webhooks were ignored (no loop)


def test_agent_2_is_registered_in_the_app(settings, store):
    from src.main import build_orchestrator

    assert AGENT_ID in build_orchestrator(settings, store).agents


def test_score_answer_without_a_reason_is_not_lost(run_agent):
    # The 29 Nov demo failure: Agent 2's answer had no "reason", so it was rejected twice.
    no_reason = {"action": "propose", "proposal": proposal()}
    result, _, llm = run_agent(no_reason, m2("standard", 12))
    assert result.notes and result.notes[0].decision["score"] == 62 and llm.calls_made == 2

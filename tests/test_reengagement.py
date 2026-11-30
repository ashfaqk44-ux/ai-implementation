"""Agent 3 Re-engagement (gap 8): dormant leads get a draft for a human to send; timer sweep.
Fake LLM and a fixed clock (the seed's reference time); no real model calls."""

from datetime import datetime, timedelta

import pytest

from src.agents.reengagement import (
    AGENT_ID,
    PROMPT_NAME,
    DraftProposal,
    ReengagementAgent,
    amounts_in,
    check_draft,
)
from src.audit.note import AgentNote, parse_message
from src.llm.service import LLMService, load_prompt
from src.observability import Tracer, TracedLLMService, TracedReadTools
from src.orchestrator.graph import Orchestrator
from src.pixxi.models import PIXXI_TZ
from tests.fakes import FakeChatModel

REF = datetime(2026, 11, 9, 10, 0, tzinfo=PIXXI_TZ)  # seed reference_time (ground_truth.json)
DORMANT, ALSO_DORMANT, ACTIVE = 910002, 910003, 910005  # seed: dormant 53 and 36 days; active 15 days


def draft(**kw) -> dict:
    base = dict(channel="whatsapp",
                message="Hi {first_name}, it has been a while since we spoke about a villa. Are you still "
                        "looking? I would be happy to share a few options that fit what you described.",
                hook="No contact for several weeks; a short check-in keeps the conversation open.",
                personalisation_used=["property_type"], headline="Friendly check-in about the villa search")
    return {**base, **kw}


def propose(**kw):
    return {"action": "propose", "proposal": draft(**kw), "reason": "Dormant lead with a clear property type."}


PRIORITY = {"tier": "standard", "contact_within_hours": 24, "rationale": "Dormant lead; a day makes no difference."}


def answers(*loop):
    """Fake LLM: the given loop answers in order for Agent 3, and M2's answer for PriorityAssessment."""
    queue = list(loop)

    def answer(schema, messages):
        if schema.__name__ == "PriorityAssessment":
            return PRIORITY
        return queue.pop(0) if len(queue) > 1 else queue[0]
    return answer


@pytest.fixture
def seed(make_pipeline):
    return make_pipeline()  # seed dataset mock, no agents involved here


@pytest.fixture
def run_agent(seed, settings, store):
    def go(*loop, lead_id=DORMANT, clock=REF):
        fake = FakeChatModel(answers(*(loop or (propose(),))))
        llm = LLMService(settings, chat_model=fake, log_path=None)
        tracer = Tracer(store, "re-run", lead_id=lead_id).for_actor(AGENT_ID)
        agent = ReengagementAgent(llm, settings, clock=lambda: clock)
        result = agent.run({"lead_id": lead_id, "trigger": "SCHEDULER"}, TracedReadTools(seed.read_tools, tracer),
                           run_id="re-run", llm=TracedLLMService(llm, tracer), tracer=tracer)
        return result, fake, llm
    return go


# -- code checks ---------------------------------------------------------------------------

def test_amounts_are_found_in_drafts():
    assert amounts_in("AED 1,700,000 or 1.5M, 900K, 4 cheques, 2 bedrooms, 70000 per year") == \
        [1_700_000, 1_500_000, 900_000, 70_000]


def test_valid_draft_passes():
    assert check_draft(DraftProposal(**draft()), [3_000_000], {"property_type"}, 0.10) == []


@pytest.mark.parametrize("kw,problem", [
    (dict(message="Hi [client], still looking for a villa in your area? Happy to help any time."), "[client]"),
    (dict(message="Hi {first_name}, call me back on +971 50 123 4567 about the villa search please."), "phone"),
    (dict(message="Hi {first_name}, prices dropped to AED 2.1M for villas like the one you saw."), "not in the data"),
    (dict(message="Hi {first_name}, as a female buyer you may like this quiet community a lot."), "nationality, gender"),
    (dict(personalisation_used=["timeline"]), "not available"),
    (dict(personalisation_used=[]), "personalised"),
    (dict(message="Hi"), "40 to 700"),
])
def test_draft_rules(kw, problem):
    problems = check_draft(DraftProposal(**draft(**kw)), [3_000_000], {"property_type"}, 0.10)
    assert any(problem in p for p in problems), problems


def test_amount_within_tolerance_of_the_budget_is_allowed():
    p = DraftProposal(**draft(message="Hi {first_name}, I have two villas around AED 3.2M, close to your budget."))
    assert check_draft(p, [3_000_000], {"property_type"}, 0.10) == []


# -- the agent -----------------------------------------------------------------------------

def test_dormant_lead_gets_a_draft_note_and_a_reminder(run_agent, store):
    result, fake, llm = run_agent()
    (note,) = result.notes
    assert note.agent_id == AGENT_ID and note.summary.startswith("Re-engagement draft (dormant 53 days)")
    assert "standard, send within 24 h" in note.summary
    d = note.decision
    assert d["draft"].startswith("Hi {first_name}") and d["channel"] == "whatsapp" and d["rubric_score"] is None
    assert d["dormant_days"] == 53 and d["priority_tier"] == "standard"
    assert note.action_items == [d["draft"]] and "the system never contacts the client" in note.action_heading
    assert "Draft message for you to review and send yourself (whatsapp)" in note.to_message()
    assert note.input_signals["dormancy_signal"]["threshold_days"] == 30
    (reminder,) = result.reminders
    assert reminder.participants == [2032] and "review the draft" in reminder.title
    assert llm.calls_made == 2  # Agent 3 once + M2 once
    assert parse_message(note.to_message()) == note


def test_agent_sees_earlier_profiles_and_score(run_agent, seed):
    # Regression: AI notes must be read for their content (profiles, score), not only as AI activity.
    w = seed.write_client
    w.add_note(AgentNote(agent_id="agent_1_qualification", run_id="r0", lead_id=DORMANT, summary="Layer 2",
                         rationale="r", decision={"layer": 2, "timeline": "within_3_months", "purpose": "end_user"}))
    w.add_note(AgentNote(agent_id="agent_2_scoring", run_id="r0", lead_id=DORMANT, summary="Score 71",
                         rationale="r", decision={"score": 71, "intent": "medium", "priority_tier": "standard"}))
    result, fake, _ = run_agent(propose(personalisation_used=["timeline"]), clock=datetime.now(PIXXI_TZ))
    sent = str(fake.calls[0])
    assert '"score": 71' in sent and "within_3_months" in sent
    assert result.notes  # "timeline" is available because the Layer 2 profile was read


def test_active_lead_abstains_without_an_llm_call(run_agent):
    result, _, llm = run_agent(lead_id=ACTIVE)
    assert result.notes == [] and "not dormant (15 days" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_ai_notes_do_not_count_as_human_activity(run_agent, seed):
    seed.write_client.add_note(AgentNote(agent_id="m1_profile_bootstrap", run_id="r0", lead_id=DORMANT,
                                         summary="Layer 1 profile", rationale="r"))
    result, _, _ = run_agent(clock=datetime.now(PIXXI_TZ))
    assert result.notes, result.state_updates  # still dormant: the AI note and its updateTime bump are ignored


def test_a_human_note_ends_dormancy(run_agent, seed):
    seed.mock.post(f"/mock/leads/{DORMANT}/notes", json={"message": "Called, client still interested."})
    result, _, llm = run_agent(clock=datetime.now(PIXXI_TZ))
    assert result.notes == [] and "not dormant (0 days" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_a_human_reminder_counts_as_activity(run_agent, seed):
    now = datetime.now(PIXXI_TZ)
    seed.mock.post("/pixxiapi/v1/reminder", headers={"X-PIXXI-TOKEN": "test-token"}, json={
        "participants": [2032], "reminderType": "TASK", "title": "Call back next week",
        "reminder_start_time": (now - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
        "object_type": "LEADS_REMINDER", "object_id": DORMANT, "object_module": "Buy Lead", "status": "INIT"})
    result, _, _ = run_agent(clock=now)
    # The mock also bumps updateTime when the reminder is created (no AI note explains it): 0 days.
    assert result.notes == [] and "not dormant (0 days" in result.state_updates[AGENT_ID]


def test_no_second_draft_while_nobody_acted(run_agent, seed):
    now = datetime.now(PIXXI_TZ)
    seed.write_client.add_note(AgentNote(agent_id=AGENT_ID, run_id="r0", lead_id=DORMANT,
                                         summary="Re-engagement draft", rationale="r"))
    result, _, llm = run_agent(clock=now)
    assert result.notes == [] and "already written" in result.state_updates[AGENT_ID] and llm.calls_made == 0
    # Another dormancy period later, a new draft is allowed.
    later, _, _ = run_agent(clock=now + timedelta(days=31))
    assert later.notes


def test_invented_amount_is_sent_back_and_fixed(run_agent):
    bad = propose(message="Hi {first_name}, villas like yours now sell for AED 9.9M, shall we talk this week?")
    result, fake, llm = run_agent(bad, propose())
    assert result.notes and llm.calls_made == 3
    assert "not in the data" in str(fake.calls[1])


def test_matching_listings_can_be_read_and_used(run_agent):
    read = {"action": "read", "read": "matching_listings", "reason": "a fitting listing is a good hook"}
    result, fake, _ = run_agent(read, propose(personalisation_used=["matching_listing", "property_type"]))
    assert result.notes and result.notes[0].input_signals["reads"] == ["matching_listings"]
    assert "match_rate" in str(fake.calls[1])


def test_matching_listing_cannot_be_claimed_without_reading_it(run_agent):
    wrong = propose(personalisation_used=["matching_listing"])
    result, fake, _ = run_agent(wrong, propose())
    assert result.notes and "is claimed but that fact is not available" in str(fake.calls[1])


def test_agent_may_abstain(run_agent):
    result, _, _ = run_agent({"action": "abstain", "reason": "Notes say the client bought elsewhere."})
    assert result.notes == [] and "bought elsewhere" in result.state_updates[AGENT_ID]


def test_no_personal_data_in_the_prompt(run_agent, seed):
    result, fake, _ = run_agent()
    lead = seed.read_tools.find_lead(DORMANT)
    sent = str(fake.calls)
    for value in (lead.name, lead.phone, lead.email, lead.nationality, lead.gender,
                  lead.agentInfo.name if lead.agentInfo else None, '"_lead"'):
        if value:
            assert str(value) not in sent


def test_inactive_lead_abstains(settings, read_tools, store):
    agent = ReengagementAgent(LLMService(settings, chat_model=FakeChatModel(propose()), log_path=None), settings,
                              clock=lambda: REF)
    result = agent.run({"lead_id": 900005}, read_tools, run_id="r")  # default fixtures: status DEAL
    assert result.notes == [] and "not ACTIVE" in result.state_updates[AGENT_ID]


def test_prompt_file_is_versioned():
    assert load_prompt(PROMPT_NAME).ref == "agent_3_reengagement/v1"


# -- the timer sweep -----------------------------------------------------------------------------

def test_sweep_drafts_only_for_dormant_leads(seed, settings, store):
    fake = FakeChatModel(answers(propose()))
    llm = LLMService(settings, chat_model=fake, log_path=None)
    orch = Orchestrator(seed.read_tools, seed.write_client,
                        {AGENT_ID: ReengagementAgent(llm, settings, clock=lambda: REF)}, store=store,
                        supervisor_llm=llm)
    runs = orch.sweep(scenario_id="sweep-test")
    drafted = sorted(r["lead_id"] for r in runs if r["notes_posted"])
    assert drafted == [DORMANT, ALSO_DORMANT]
    assert all(r["route"] == [AGENT_ID] for r in runs)  # Agent 3 runs first by rule: no supervisor call
    assert llm.calls_made == 4  # 2 dormant leads x (Agent 3 + M2); the others abstained without the LLM
    assert len(seed.state.reminders) == 2 and seed.state.forbidden_calls == []
    sweep = [t for t in store.trace_runs() if t["trace_id"].startswith("scheduler-all")]
    assert sweep and {e["actor"] for e in store.trace_events(sweep[0]["trace_id"])} == {"C1"}


def test_sweep_with_no_timer_agent_does_nothing(read_tools, write_client, store):
    assert Orchestrator(read_tools, write_client, {}, store=store).sweep() == []


def test_agent_3_is_registered_in_the_app(settings, store):
    from src.main import build_orchestrator

    assert AGENT_ID in build_orchestrator(settings, store).agents


def test_our_own_writes_do_not_hide_the_last_human_update(run_agent, seed):
    """Found in the evaluation dry run: a lead whose only human signal is updateTime (no notes) got an
    AI note; the mock moved updateTime to our write, the human date was lost and the lead looked
    dormant. Every AI note now records the updateTime it saw before writing."""
    from datetime import timedelta
    from src.audit.note import LEAD_UPDATE_SEEN

    lead = seed.read_tools.find_lead(910016)  # seed: no activity logs, updated 2026-11-04, created 2026-10-01
    clock = lead.updateTime + timedelta(days=10)  # 10 days after the human update: not dormant
    seed.write_client.add_note(AgentNote(agent_id="agent_4_recommendation", run_id="r0", lead_id=910016,
                                         summary="Recommendation", rationale="r",
                                         input_signals={LEAD_UPDATE_SEEN: lead.updateTime.isoformat()}))
    result, _, llm = run_agent(lead_id=910016, clock=clock)
    assert result.notes == [] and "not dormant (10 days" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_without_the_recorded_update_time_the_lead_would_look_dormant(run_agent, seed):
    from datetime import timedelta

    lead = seed.read_tools.find_lead(910016)
    seed.write_client.add_note(AgentNote(agent_id="agent_4_recommendation", run_id="r0", lead_id=910016,
                                         summary="Recommendation", rationale="r"))  # an old-style note
    result, _, _ = run_agent(lead_id=910016, clock=lead.updateTime + timedelta(days=10))
    assert result.notes  # falls back to createTime: the behaviour the recorded value prevents


def test_every_agent_note_records_the_update_time_it_saw(run_agent):
    from src.audit.note import LEAD_UPDATE_SEEN

    result, _, _ = run_agent()
    assert result.notes[0].input_signals[LEAD_UPDATE_SEEN]


def test_unexpected_personalisation_value_is_sent_back_not_crashed(run_agent):
    odd = propose(personalisation_used=["budget range"])  # not a known value
    result, fake, llm = run_agent(odd, propose())
    assert result.notes and all(r.ok for r in llm.records)  # parsed fine; code check sent it back
    sent = str(fake.calls[1])
    assert "budget range" in sent and "is claimed but that fact is not available" in sent

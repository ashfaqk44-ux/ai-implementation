"""Agent 1 Qualification (gap 5): human notes -> Layer 2 profile, on the shared loop.
Fake LLM only; no real model calls."""

import pytest

from src.agents.qualification import (
    AGENT_ID,
    PROMPT_NAME,
    QualificationAgent,
    QualificationProposal,
    check_profile,
    confirmed_fields,
)
from src.audit.note import AgentNote, parse_message
from src.audit.privacy import redact
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMService, load_prompt
from src.observability import Tracer, TracedLLMService, TracedReadTools
from src.orchestrator.graph import Orchestrator
from tests.fakes import FakeChatModel

# Lead 900002 (default mock fixtures) is a BUY lead with one human note:
NOTE = ("Called client. Confirmed cash buyer, budget up to 4.5M, wants to move before school year starts "
        "in August. Prefers Arabian Ranches 3, flexible on townhouse.")


def profile(**kw) -> dict:
    base = dict(purpose="end_user", budget_min_aed=None, budget_max_aed=4_500_000, budget_flexibility="unknown",
                timeline="within_3_months", financing="cash", motivation="move before the school year",
                intent_level="high",
                evidence=[{"field": "purpose", "quote": "wants to move before school year starts"},
                          {"field": "budget", "quote": "budget up to 4.5M"},
                          {"field": "timeline", "quote": "wants to move before school year starts in August"},
                          {"field": "financing", "quote": "Confirmed cash buyer"},
                          {"field": "motivation", "quote": "move before school year starts"}],
                headline="End user, cash, up to AED 4.5M, move before August", to_confirm=["Minimum budget?"])
    return {**base, **kw}


def propose(**kw):
    return {"action": "propose", "proposal": profile(**kw), "reason": "The note confirms budget, cash and timing."}


@pytest.fixture
def run_agent(settings, read_tools, store):
    def go(*answers, lead_id=900002):
        fake = FakeChatModel(*answers)
        llm = LLMService(settings, chat_model=fake, log_path=None)
        tracer = Tracer(store, "q-run", lead_id=lead_id).for_actor(AGENT_ID)
        agent = QualificationAgent(llm, settings)
        result = agent.run({"lead_id": lead_id}, TracedReadTools(read_tools, tracer), run_id="q-run",
                           llm=TracedLLMService(llm, tracer), tracer=tracer)
        return result, fake, llm
    return go


# -- privacy -------------------------------------------------------------------------------

def test_redact_masks_contact_data_and_names_but_keeps_amounts():
    text = "Spoke to John Smith on +971 50 123 4567 and 0501234567, mail john@x.ae. Budget AED 4500000."
    out = redact(text, names=["John Smith"])
    assert "[phone]" in out and "4567" not in out and "[email]" in out and "john@x.ae" not in out
    assert "John" not in out and "Smith" not in out and "[client]" in out
    assert "4500000" in out  # amounts are not phone numbers
    assert redact(None) == ""


# -- code checks ---------------------------------------------------------------------------

def test_valid_profile_passes_the_check():
    p = QualificationProposal(**profile())
    assert check_profile(p, [NOTE], "BUY") == []
    assert confirmed_fields(p) == ["purpose", "budget", "timeline", "financing", "motivation"]


def test_invented_quote_is_rejected():
    p = QualificationProposal(**profile(evidence=[{"field": "budget", "quote": "budget is 5M firm"}]))
    problems = check_profile(p, [NOTE], "BUY")
    assert any("not a quote" in x for x in problems)
    assert any("purpose is given as confirmed but has no quote" in x for x in problems)


def test_quotes_match_ignoring_case_and_spacing():
    p = QualificationProposal(**profile(evidence=[
        {"field": f, "quote": q} for f, q in [("purpose", "WANTS to move"), ("budget", "budget  up to 4.5m"),
                                             ("timeline", "school year"), ("financing", "cash buyer"),
                                             ("motivation", "before school year")]]))
    assert check_profile(p, [NOTE], "BUY") == []


def test_budget_and_lead_type_rules():
    bad_budget = QualificationProposal(**profile(budget_min_aed=5_000_000))
    assert any("larger than" in x for x in check_profile(bad_budget, [NOTE], "BUY"))
    rent = QualificationProposal(**profile())
    problems = check_profile(rent, [NOTE], "RENT")
    assert any("not_applicable" in x for x in problems) and any("tenant" in x for x in problems)
    assert any("not a tenant" in x for x in check_profile(QualificationProposal(**profile(purpose="tenant")),
                                                          [NOTE], "BUY"))


# -- the agent -----------------------------------------------------------------------------

def test_profile_from_the_human_note(run_agent, store):
    result, fake, llm = run_agent(propose())
    (note,) = result.notes
    assert note.agent_id == AGENT_ID and note.lead_id == 900002
    assert note.summary.startswith("Layer 2 profile (high intent): ")
    assert note.decision["layer"] == 2 and note.decision["financing"] == "cash"
    assert note.decision["budget_max_aed"] == 4_500_000
    assert note.input_signals["note_ids"] == [54001] and note.input_signals["prompt"] == "agent_1_qualification/v1"
    assert result.state_updates["layer"] == 2 and result.state_updates["profile"]["timeline"] == "within_3_months"
    assert llm.calls_made == 1
    assert parse_message(note.to_message()) == note


def test_llm_sees_the_note_but_no_personal_data(run_agent, read_tools):
    result, fake, _ = run_agent(propose())
    sent = str(fake.calls[0])
    assert "budget up to 4.5M" in sent
    lead = read_tools.find_lead(900002)
    for value in (lead.name, lead.phone, lead.email, lead.nationality, lead.gender, "_client_name", "_lead"):
        if value:
            assert str(value) not in sent


def test_rejected_profile_is_fixed_on_the_next_step(run_agent, store):
    wrong = propose(evidence=[{"field": "budget", "quote": "budget is 5M"}])
    result, fake, llm = run_agent(wrong, propose())
    assert result.notes and llm.calls_made == 2
    assert "not a quote from the notes" in str(fake.calls[1])  # the check problem went back to the LLM


def test_agent_can_read_contact_logs_before_proposing(run_agent, store):
    read = {"action": "read", "read": "contact_and_viewing_logs", "reason": "check for a viewing"}
    result, fake, _ = run_agent(read, propose())
    assert result.notes and result.notes[0].input_signals["reads"] == ["contact_and_viewing_logs"]
    assert "contact_and_viewing_logs" in str(fake.calls[1])


def test_agent_can_read_the_enquired_listing(run_agent):
    read = {"action": "read", "read": "enquired_listing", "reason": "compare budget"}
    result, fake, _ = run_agent(read, propose())
    assert result.notes and "price_check" in str(fake.calls[1])


def test_no_human_note_abstains_without_an_llm_call(run_agent):
    result, fake, llm = run_agent(propose(), lead_id=900001)  # no human note on this lead
    assert result.notes == [] and "no human-written note" in result.state_updates[AGENT_ID]
    assert llm.calls_made == 0


def test_no_new_note_since_last_qualification_abstains(run_agent, write_client):
    earlier = AgentNote(agent_id=AGENT_ID, run_id="r0", lead_id=900002, summary="Layer 2 profile", rationale="r",
                        input_signals={"note_ids": [54001]}, decision={"layer": 2})
    write_client.add_note(earlier)
    result, _, llm = run_agent(propose())
    assert result.notes == [] and "no new human note" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_a_new_human_note_triggers_a_new_qualification(run_agent, write_client, mock_client):
    write_client.add_note(AgentNote(agent_id=AGENT_ID, run_id="r0", lead_id=900002, summary="Layer 2", rationale="r",
                                    input_signals={"note_ids": [54001]}, decision={"layer": 2, "timeline": "unknown"}))
    mock_client.post("/mock/leads/900002/notes", json={"message": "Client now firm at 4.5M, wants to view this week."})
    read = {"action": "read", "read": "earlier_qualification", "reason": "update the earlier profile"}
    result, fake, _ = run_agent(read, propose())
    assert result.notes and len(result.notes[0].input_signals["note_ids"]) == 2
    assert '"timeline": "unknown"' in str(fake.calls[1])  # the earlier profile was read


def test_notes_with_nothing_to_qualify_can_abstain(run_agent):
    result, _, _ = run_agent({"action": "abstain", "reason": "The note says nothing about needs."})
    assert result.notes == [] and "nothing about needs" in result.state_updates[AGENT_ID]


def test_prompt_file_is_versioned():
    assert load_prompt(PROMPT_NAME).ref == "agent_1_qualification/v1"


# -- through the orchestrator -----------------------------------------------------------------

def test_human_note_event_runs_agent_1_through_the_supervisor(read_tools, write_client, store, settings):
    llm = LLMService(settings, chat_model=FakeChatModel(
        {"next": AGENT_ID, "reason": "A human note arrived."},  # supervisor
        propose(),  # Agent 1
    ), log_path=None)
    orch = Orchestrator(read_tools, write_client, {AGENT_ID: QualificationAgent(llm, settings)}, store=store,
                        supervisor_llm=llm)
    run = orch.handle(WebhookEvent(event="ADD_LEAD_NOTE", payload={}, lead_id=900002))
    assert run["outcome"] == "completed" and run["route"] == [AGENT_ID] and run["notes_posted"] == 1
    rows = store.trace_events(run["run_id"])
    assert [r["payload"]["action"] for r in rows if r["name"] == "loop"] == ["propose"]
    assert any(r["kind"] == "write" for r in rows)


def test_agent_1_is_registered_in_the_app(settings, store):
    from src.main import build_orchestrator

    orch = build_orchestrator(settings, store)
    assert AGENT_ID in orch.agents and "m1_profile_bootstrap" in orch.agents


def test_evidence_for_an_unexpected_field_no_longer_discards_the_answer(run_agent):
    """First real evaluation run (batch A): the LLM added evidence for a field outside the list
    (e.g. intent_level); the strict type rejected the whole valid answer 18 times. Now it is ignored."""
    answer = propose()
    answer["proposal"]["evidence"].append({"field": "intent_level", "quote": "budget up to 4.5M"})
    result, _, llm = run_agent(answer)
    (note,) = result.notes
    assert llm.calls_made == 1 and llm.records[0].ok  # accepted on the first try
    assert note.input_signals["evidence_ignored"] == ["intent_level"]
    assert all(e["field"] != "intent_level" for e in note.input_signals["evidence"])


def test_ignored_evidence_cannot_stand_in_for_a_required_quote():
    p = QualificationProposal(**profile(evidence=[{"field": "intent", "quote": "Confirmed cash buyer"}]))
    problems = check_profile(p, [NOTE], "BUY")
    assert any("financing is given as confirmed but has no quote" in x for x in problems)

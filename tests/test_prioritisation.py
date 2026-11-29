"""M2 response prioritisation (gap 7): code facts, LLM judgment, code guardrails, baseline mode.
Fake LLM only; no real model calls."""

from datetime import datetime, timedelta

import pytest

from src.llm.service import LLMService
from src.modules.prioritisation import (
    MODULE_ID,
    PROMPT_NAME,
    TIER_WINDOWS,
    PriorityAssessment,
    PriorityInputs,
    ResponsePrioritisation,
    agent_workload,
    enforce_rules,
    priority_inputs,
)
from src.observability import Tracer, TracedLLMService
from src.pixxi.models import PIXXI_TZ, Lead
from tests.fakes import FakeChatModel

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=PIXXI_TZ)


def lead(**kw) -> Lead:
    base = dict(id=1, clientType="BUY", clientSource="Bayut", reminderCount=1, agentId=2031,
                createTime=NOW - timedelta(hours=3), updateTime=NOW - timedelta(hours=2),
                name="Synthetic Person", nationality="Testland", gender="X")
    return Lead(**{**base, **kw})


def answer(tier="urgent", hours=2, suggestion=None):
    return {"tier": tier, "contact_within_hours": hours, "rationale": "Fresh portal lead with a high score.",
            "reassignment_suggestion": suggestion}


def inputs(**kw) -> PriorityInputs:
    return PriorityInputs(**{"lead_id": 1, "score": 82, "intent": "high", "hours_since_created": 3.0, **kw})


# -- facts (code) -------------------------------------------------------------------------

def test_inputs_are_computed_from_the_lead_without_personal_fields():
    i = priority_inputs(lead(), score=80, score_confidence="high", intent="high", agent_active_leads=12, now=NOW)
    assert i.hours_since_created == 3.0 and i.days_since_updated == 0.1
    assert (i.source, i.client_type, i.reminder_count, i.agent_active_leads) == ("Bayut", "BUY", 1, 12)
    assert i.dormant is False
    for field in ("name", "phone", "email", "nationality", "gender", "agentId", "agentInfo"):
        assert field not in PriorityInputs.model_fields


def test_dormant_uses_human_activity_when_known():
    old = lead(updateTime=NOW - timedelta(days=40))
    assert priority_inputs(old, now=NOW).dormant is True
    recent_human = priority_inputs(old, last_human_activity=NOW - timedelta(days=3), now=NOW)
    assert recent_human.dormant is False and recent_human.days_since_human_activity == 3.0
    assert priority_inputs(lead(updateTime=NOW - timedelta(days=10)), now=NOW).dormant is False


def test_agent_workload_counts_active_leads_of_one_agent(read_tools):
    leads = list(read_tools.iter_leads(status="ACTIVE"))
    some_agent = leads[0].agentId
    assert agent_workload(read_tools, some_agent) == sum(1 for l in leads if l.agentId == some_agent)
    assert agent_workload(read_tools, None) is None


# -- guardrails (code) --------------------------------------------------------------------

@pytest.mark.parametrize("tier,hours,expected", [("urgent", 12, 4), ("urgent", 0, 1), ("standard", 2, 4),
                                                 ("low", 6, 24), ("low", 500, 168), ("standard", 8, 8)])
def test_window_is_kept_inside_the_tier(tier, hours, expected):
    fixed, changes = enforce_rules(PriorityAssessment(**answer(tier, hours)), inputs(agent_active_leads=5))
    assert fixed.contact_within_hours == expected
    assert bool(changes) == (hours != expected)


def test_reassignment_suggestion_needs_known_workload():
    a = PriorityAssessment(**answer(suggestion="Consider a colleague with capacity."))
    fixed, changes = enforce_rules(a, inputs(agent_active_leads=None))
    assert fixed.reassignment_suggestion is None and "workload unknown" in changes[0]
    kept, _ = enforce_rules(a, inputs(agent_active_leads=40))
    assert kept.reassignment_suggestion == "Consider a colleague with capacity."


def test_tier_windows_match_the_evaluation_target():
    assert TIER_WINDOWS["urgent"][1] <= 4  # README section 9: 4 hours or less for high-intent leads


# -- assess -------------------------------------------------------------------------------

def test_assess_with_the_llm(settings):
    fake = FakeChatModel(answer("urgent", 9))
    llm = LLMService(settings, chat_model=fake, log_path=None)
    result = ResponsePrioritisation(llm, settings).assess(inputs(agent_active_leads=8), run_id="r")
    assert (result.source, result.tier, result.contact_within_hours) == ("llm", "urgent", 4)
    assert result.adjustments and result.prompt == "m2_prioritisation/v1" and result.model == settings.llm_model
    assert llm.records[0].agent_id == MODULE_ID and llm.calls_made == 1
    assert result.as_decision() == {"priority_tier": "urgent", "contact_within_hours": 4,
                                    "priority_source": "llm", "reassignment_suggested": False}


def test_baseline_when_m2_is_disabled(settings):
    off = settings.model_copy(update={"m2_enabled": False})
    llm = LLMService(off, chat_model=FakeChatModel(answer()), log_path=None)
    result = ResponsePrioritisation(llm, off).assess(inputs(), run_id="r")
    assert (result.source, result.tier, result.contact_within_hours) == ("baseline", "standard", 24)
    assert llm.calls_made == 0


def test_prompt_carries_facts_but_no_personal_data(settings):
    fake = FakeChatModel(answer())
    llm = LLMService(settings, chat_model=fake, log_path=None)
    facts = priority_inputs(lead(), score=70, now=NOW)
    ResponsePrioritisation(llm, settings).assess(facts, run_id="r")
    sent = str(fake.calls[0])
    assert "hours_since_created" in sent and "urgent" in sent
    for value in ("Synthetic Person", "Testland", "2031"):
        assert value not in sent


def test_assess_is_traced_under_the_calling_agent(settings, store):
    tracer = Tracer(store, "run-m2").for_actor("agent_2_scoring")
    llm = TracedLLMService(LLMService(settings, chat_model=FakeChatModel(answer()), log_path=None), tracer)
    ResponsePrioritisation(None, settings).assess(inputs(), run_id="run-m2", llm=llm, tracer=tracer)
    rows = store.trace_events("run-m2")
    assert [r["kind"] for r in rows] == ["llm_call", "decision"]
    assert {r["actor"] for r in rows} == {"agent_2_scoring"}
    assert rows[0]["prompt"] == "m2_prioritisation/v1" and rows[1]["name"] == MODULE_ID
    assert rows[1]["payload"]["tier"] == "urgent"


def test_m2_without_an_llm_service_fails_clearly(settings):
    with pytest.raises(RuntimeError, match="needs an LLM"):
        ResponsePrioritisation(None, settings).assess(inputs(), run_id="r")


def test_prompt_file_is_versioned():
    from src.llm.service import load_prompt
    assert load_prompt(PROMPT_NAME).ref == "m2_prioritisation/v1"

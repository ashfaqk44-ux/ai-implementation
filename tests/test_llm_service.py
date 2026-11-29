"""C7 LLM service pieces that never reach the network."""

import pytest

from src.llm.service import LLMBudgetError, LLMError, LLMService, load_prompt
from src.modules.profile_bootstrap import AGENT_ID, PROMPT_NAME, ProfileHypothesis
from tests.fakes import FakeChatModel


def test_released_intake_prompts_are_kept_for_the_audit_trail():
    assert load_prompt("agent_1_intake_v1").ref == "agent_1_intake/v1"
    assert load_prompt("agent_1_intake_v2").ref == "agent_1_intake/v2"


def test_m1_prompt_loads_with_version():
    p = load_prompt(PROMPT_NAME)
    assert p.ref == "m1_profile_bootstrap/v1"
    # M1 v1 carries the same instructions as agent_1_intake v2 (renaming only).
    old = load_prompt("agent_1_intake_v2")
    assert (p.system, p.user) == (old.system, old.user)
    system, user = p.render(portal_facts={"budget_aed": None}, listing=None,
                            listing_check={"result": "no_listing"}, missing_fields=["budget"])
    assert "Layer 1 profile" in system
    assert '"budget_aed": null' in user and "$" not in user


def test_missing_prompt_variable_is_an_error():
    with pytest.raises(KeyError):
        load_prompt(PROMPT_NAME).render(portal_facts={})


def test_spend_guard_blocks_calls_before_any_request(settings):
    llm = LLMService(settings.model_copy(update={"llm_max_calls_per_process": 0}), log_path=None)
    with pytest.raises(LLMBudgetError):
        llm.structured(load_prompt(PROMPT_NAME),
                       {"portal_facts": {}, "listing": None, "listing_check": {}, "missing_fields": []},
                       ProfileHypothesis, run_id="r", agent_id=AGENT_ID)


def test_missing_key_fails_clearly(settings, tmp_path):
    llm = LLMService(settings, log_path=tmp_path / "calls.jsonl")  # test settings carry no key
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        llm.structured(load_prompt(PROMPT_NAME),
                       {"portal_facts": {}, "listing": None, "listing_check": {}, "missing_fields": []},
                       ProfileHypothesis, run_id="r", agent_id=AGENT_ID)


def test_cost_estimate(settings):
    llm = LLMService(settings, log_path=None)
    assert llm._cost(1_000_000, 1_000_000) == pytest.approx(0.40 + 1.60)


def test_fake_chat_model_runs_through_the_real_service(settings, tmp_path):
    answer = {"buyer_type": "investor", "completion_preference": "off_plan", "financing": "cash",
              "listing_fit": "no_listing", "confidence": "low", "headline": "h", "rationale": "r",
              "to_confirm": ["Timeline?", "Budget?"]}
    log = tmp_path / "calls.jsonl"
    llm = LLMService(settings, chat_model=FakeChatModel(answer), log_path=log)
    parsed, record = llm.structured(load_prompt(PROMPT_NAME),
                                    {"portal_facts": {}, "listing": None, "listing_check": {}, "missing_fields": []},
                                    ProfileHypothesis, run_id="r", agent_id=AGENT_ID)
    assert isinstance(parsed, ProfileHypothesis) and parsed.financing == "cash"
    assert record.ok and record.input_tokens == 100 and llm.calls_made == 1
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1

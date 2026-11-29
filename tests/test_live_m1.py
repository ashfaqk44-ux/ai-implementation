"""Step 4 'done when': a synthetic ADD_LEADS event produces a structured M1 bootstrap note.

LIVE: calls the real LLM: M1 once, then the supervisor, which may also run Agent 2 (scoring)
and M2 (about 2-6 calls, under 1 cent with gpt-4.1-mini). Deselected by default; run with
    uv run pytest -m live
"""

import json

import pytest

from src.audit.note import parse_message
from src.config import Settings
from src.ingest.webhook_receiver import WebhookEvent
from tests.conftest import SEED_DIR

pytestmark = pytest.mark.live


@pytest.fixture
def live_settings(settings) -> Settings:
    real = Settings()  # reads .env
    if real.llm_api_key is None or not real.llm_api_key.get_secret_value().strip():
        pytest.skip("no LLM API key in .env")
    return settings.model_copy(update={
        "llm_provider": real.llm_provider, "llm_model": real.llm_model,
        "openai_api_key": real.openai_api_key, "anthropic_api_key": real.anthropic_api_key,
        "llm_max_calls_per_process": 10,
    })


def test_add_leads_event_produces_a_bootstrap_note(make_pipeline, live_settings):
    p = make_pipeline(settings_override=live_settings)
    arrival = next(l for l in json.loads((SEED_DIR / "arrivals.json").read_text(encoding="utf-8"))
                   if l["id"] == 910008)  # budget below the enquired listing's price

    # A new lead arrives in Pixxi -> ADD_LEADS webhook -> receiver -> orchestrator -> M1
    p.mock.post("/mock/leads", json=arrival)

    run = p.orchestrator.runs[0]
    assert run["event"] == "ADD_LEADS" and run["outcome"] == "completed", run.get("detail")
    notes = [parse_message(log["message"]) for log in p.notes_for(910008)]
    notes = [n for n in notes if n is not None]
    m1_notes = [n for n in notes if n.agent_id == "m1_profile_bootstrap"]
    assert len(m1_notes) == 1  # Agent 2 may add a score note after it
    note = m1_notes[0]
    assert note.agent_id == "m1_profile_bootstrap" and note.ai_generated is True
    assert note.summary.startswith("Layer 1 profile (")
    assert 2 <= len(note.action_items) <= 5
    assert note.input_signals["listing_check"]["result"] == "outside_budget"
    assert note.decision["listing_fit"] in ("inconsistent", "partly_consistent")
    assert note.input_signals["model"] == live_settings.llm_model

    # The note we wrote fired ADD_LEAD_NOTE and UPDATE_LEADS; the receiver ignored both.
    decisions = [(r["event"], r["decision"]) for r in p.store.webhook_log()]
    assert ("ADD_LEADS", "accepted") in decisions
    assert ("ADD_LEAD_NOTE", "ignored") in decisions and ("UPDATE_LEADS", "ignored") in decisions
    assert len(p.orchestrator.runs) == 1  # no loop

    # A repeated ADD_LEADS for the same lead: M1 skips without another LLM call.
    m1_calls = lambda: sum(1 for r in p.llm.records if r.agent_id == "m1_profile_bootstrap")  # noqa: E731
    assert m1_calls() == 1
    p.orchestrator.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=910008))
    assert m1_calls() == 1
    assert p.state.forbidden_calls == []

    record = p.llm.records[0]
    assert record.ok and record.prompt == "m1_profile_bootstrap/v1" and record.input_tokens
    print(f"\n{p.notes_for(910008)[0]['message']}\nM1 cost ~${record.cost_usd} "
          f"({record.input_tokens} in / {record.output_tokens} out, {record.latency_s}s); "
          f"all calls: {p.llm.calls_made}, total ~${p.llm.total_cost()}")

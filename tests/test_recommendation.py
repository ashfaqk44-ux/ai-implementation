"""Agent 4 Property recommendation (gap 9): forward match (lead -> listings) and reverse match
(new listing -> leads, via the C4 fan-out). Seed dataset, fake LLM; no real model calls."""

import json

import pytest

from src.agents.recommendation import (
    AGENT_ID,
    PROMPT_NAME,
    RecommendationAgent,
    RecommendationProposal,
    check_picks,
    fit,
    listing_types_for,
)
from src.audit.note import AgentNote, parse_message
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMService, load_prompt
from src.observability import Tracer, TracedLLMService, TracedReadTools
from src.orchestrator.graph import Orchestrator
from src.pixxi.models import Lead, Listing
from tests.conftest import SEED_DIR
from tests.fakes import FakeChatModel

LEAD = 910003  # seed: BUY, 1-2 BR, Dubai Marina, AED 1.33-1.78M
LAYER2 = {"layer": 2, "purpose": "end_user", "budget_max_aed": 1_780_000, "timeline": "within_3_months",
          "financing": "mortgage_approved", "intent_level": "high"}
SEED_LISTINGS = {l["id"]: l for l in json.loads((SEED_DIR / "listings.json").read_text(encoding="utf-8"))}


def pick(listing_id, fit_="strong", why="Two-bedroom in Dubai Marina within the confirmed budget."):
    return {"listing_id": listing_id, "fit": fit_, "why": why}


def propose(*picks, headline="Two Dubai Marina options within budget"):
    return {"action": "propose", "reason": "Best fit on area and bedrooms.",
            "proposal": {"recommendations": list(picks) or [pick(352009)], "headline": headline}}


@pytest.fixture
def seed(make_pipeline):
    return make_pipeline()


@pytest.fixture
def run_agent(seed, settings, store):
    def go(*answers, lead_id=LEAD, state=None):
        fake = FakeChatModel(*answers)
        llm = LLMService(settings, chat_model=fake, log_path=None)
        tracer = Tracer(store, "rec-run", lead_id=lead_id).for_actor(AGENT_ID)
        agent = RecommendationAgent(llm, settings)
        st = state if state is not None else {"lead_id": lead_id, "layer": 2, "profile": LAYER2}
        result = agent.run(st, TracedReadTools(seed.read_tools, tracer), run_id="rec-run",
                           llm=TracedLLMService(llm, tracer), tracer=tracer)
        return result, fake, llm
    return go


# -- code: fit and checks ------------------------------------------------------------------------

def test_listing_types_follow_the_lead_type():
    assert listing_types_for("RENT") == ["RENT"] and listing_types_for("BUY") == ["NEW", "SELL"]


def test_fit_checks_price_tolerance_type_and_details():
    lead = Lead(id=1, clientType="BUY", budget="1330000|1780000", rooms="1|2", region="Dubai Marina",
                houseType=["APARTMENT"])
    inside = Listing.model_validate(SEED_LISTINGS[352009])  # 1.48M, Dubai Marina, 1 BR
    f = fit(lead, inside, lead.budget_min, lead.budget_max, 0.10)
    assert f["within_tolerance"] and f["type"] and f["area"] and f["bedrooms"]
    assert f["budget_band_aed"] == [1197000, 1958000]
    outside = Listing.model_validate(SEED_LISTINGS[352013])  # 4.09M
    assert fit(lead, outside, lead.budget_min, lead.budget_max, 0.10)["within_tolerance"] is False
    rent = Listing.model_validate(SEED_LISTINGS[352014])
    assert fit(lead, rent, lead.budget_min, lead.budget_max, 0.10)["type"] is False


def test_picks_must_be_in_tolerance_candidates():
    cands = {352009: {}, 352011: {}}
    ok = RecommendationProposal(recommendations=[pick(352009), pick(352011)], headline="h")
    assert check_picks(ok, cands, [1_780_000], 0.10, None) == []
    bad = RecommendationProposal(recommendations=[pick(352013)], headline="h")
    assert any("not one of the candidates" in p for p in check_picks(bad, cands, [1_780_000], 0.10, None))
    dup = RecommendationProposal(recommendations=[pick(352009), pick(352009)], headline="h")
    assert any("twice" in p for p in check_picks(dup, cands, [1_780_000], 0.10, None))
    many = RecommendationProposal(recommendations=[pick(i) for i in (352009, 352011, 352001, 352004)], headline="h")
    assert any("1 to 3" in p for p in check_picks(many, cands, [1_780_000], 0.10, None))


def test_reasons_are_checked_for_amounts_and_protected_words():
    cands = {352009: {}}
    invented = RecommendationProposal(recommendations=[pick(352009, why="A bargain at AED 900K, act fast.")], headline="h")
    assert any("not in the data" in p for p in check_picks(invented, cands, [1_480_000], 0.10, None))
    biased = RecommendationProposal(recommendations=[pick(352009, why="Popular with British nationals nearby.")],
                                    headline="h")
    assert any("nationality" in p for p in check_picks(biased, cands, [1_480_000], 0.10, None))


def test_reverse_mode_must_recommend_exactly_the_new_listing():
    cands = {500: {}}
    other = RecommendationProposal(recommendations=[pick(352009)], headline="h")
    assert any("exactly that one" in p for p in check_picks(other, {**cands, 352009: {}}, [1], 0.10, 500))


# -- forward match ---------------------------------------------------------------------------------

def test_forward_match_recommends_in_tolerance_listings(run_agent, store):
    result, fake, llm = run_agent(propose(pick(352009), pick(352011, "good")))
    (note,) = result.notes
    assert note.agent_id == AGENT_ID and note.summary.startswith("Property recommendation: 2 listing(s) within budget ±10%")
    recs = note.decision["recommendations"]
    assert [r["listing_id"] for r in recs] == [352009, 352011] and all(r["within_tolerance"] for r in recs)
    assert note.decision["mode"] == "forward" and note.decision["relevance_rating"] is None
    assert note.input_signals["budget_source"] == "layer2"
    assert set(note.input_signals["candidates"]) == {352001, 352004, 352005, 352009, 352011}
    assert isinstance(note.input_signals["pixxi_baseline"], list)  # evaluation baseline stored
    assert "Listings to suggest to the client" in note.to_message() and "AED 1,480,000" in note.to_message()
    assert llm.calls_made == 1 and parse_message(note.to_message()) == note


def test_llm_sees_candidates_but_not_the_pixxi_baseline(run_agent):
    result, fake, _ = run_agent(propose())
    sent = str(fake.calls[0])
    assert "352009" in sent and "within_tolerance" in sent
    assert "pixxi_baseline" not in sent and "_baseline" not in sent


def test_pick_outside_the_candidates_is_sent_back(run_agent):
    result, fake, llm = run_agent(propose(pick(352013)), propose(pick(352009)))
    assert result.notes and llm.calls_made == 2 and "not one of the candidates" in str(fake.calls[1])


def test_agent_can_read_listing_details(run_agent):
    read = {"action": "read", "read": "listing_details", "read_args": {"listing_id": 352011}, "reason": "check it"}
    result, fake, _ = run_agent(read, propose(pick(352011)))
    assert result.notes and "completion_status" in str(fake.calls[1])


def test_forward_needs_a_layer2_profile(run_agent):
    result, _, llm = run_agent(propose(), state={"lead_id": LEAD})
    assert result.notes == [] and "needs a Layer 2 profile" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_no_listing_in_tolerance_abstains_without_llm(run_agent):
    low_budget = {**LAYER2, "budget_max_aed": 300_000}
    result, _, llm = run_agent(propose(), state={"lead_id": LEAD, "layer": 2, "profile": low_budget})
    assert result.notes == [] and "no listing within ±10%" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_nothing_new_to_recommend_abstains(run_agent, seed):
    seed.write_client.add_note(AgentNote(agent_id="agent_1_qualification", run_id="r0", lead_id=LEAD,
                                         summary="Layer 2", rationale="r", decision=LAYER2))
    earlier = [{"listing_id": i} for i in (352001, 352004, 352005, 352009, 352011)]
    seed.write_client.add_note(AgentNote(agent_id=AGENT_ID, run_id="r0", lead_id=LEAD, summary="Recommendation",
                                         rationale="r", decision={"recommendations": earlier}))
    result, _, llm = run_agent(propose(), state={"lead_id": LEAD})  # profile from Pixxi, not fresh
    assert result.notes == [] and "nothing new to recommend" in result.state_updates[AGENT_ID] and llm.calls_made == 0


def test_no_personal_data_in_the_prompt(run_agent, seed):
    result, fake, _ = run_agent(propose())
    lead = seed.read_tools.find_lead(LEAD)
    sent = str(fake.calls)
    for value in (lead.name, lead.phone, lead.email, lead.nationality, lead.gender,
                  lead.agentInfo.name if lead.agentInfo else None, '"_lead"'):
        if value:
            assert str(value) not in sent


def test_prompt_file_is_versioned():
    assert load_prompt(PROMPT_NAME).ref == "agent_4_recommendation/v1"


# -- reverse match: new listing -> C4 fan-out -> one Agent 4 run per fitting lead ---------------------

def test_new_listing_fans_out_to_fitting_leads(make_pipeline, settings):
    def answer(schema, messages):
        listing_id = int(messages[-1][1].split('"listing_id": ')[1].split(",")[0])  # the candidate shown
        return {"action": "propose", "proposal": {"recommendations": [pick(listing_id, "good",
                "Four-bedroom villa in Arabian Ranches within the budget.")], "headline": "New villa fits"}}

    fake = FakeChatModel(answer)
    p = make_pipeline(llm=LLMService(settings, chat_model=fake, log_path=None))
    villa = {k: v for k, v in SEED_LISTINGS[352013].items() if k not in ("id", "createTime", "updateTime")}
    created = p.mock.post("/mock/listings", json={**villa, "propertyId": "NEW-0001", "title": "New villa"}).json()

    lead_runs = [r for r in p.orchestrator.runs if r["event"] == "ADD_LISTINGS"]
    assert sorted(r["lead_id"] for r in lead_runs) == [910002, 910007]  # the two leads whose budget fits 4.09M
    assert all(r["route"] == [AGENT_ID] and r["outcome"] == "completed" for r in lead_runs)
    for lead_id in (910002, 910007):
        notes = [n for n in (parse_message(l["message"]) for l in p.notes_for(lead_id)) if n]
        assert len(notes) == 1 and notes[0].decision["mode"] == "reverse"
        assert notes[0].decision["recommendations"][0]["listing_id"] == created["id"]
        assert notes[0].summary.startswith("New listing match (good fit)")
    assert p.llm.calls_made == 2  # one per fitting lead; Agent 4 runs first by rule (no supervisor call)
    fan = [t for t in p.store.trace_runs() if t["trace_id"].startswith("add_listings-listing")]
    events = p.store.trace_events(fan[0]["trace_id"])
    decision = next(e for e in events if e["name"] == "fan_out")
    assert sorted(decision["payload"]["candidate_leads"]) == [910002, 910007]
    assert p.state.forbidden_calls == []


def test_reverse_match_can_abstain(make_pipeline, settings):
    fake = FakeChatModel({"action": "abstain", "reason": "Client wants a townhouse, not a villa."})
    p = make_pipeline(llm=LLMService(settings, chat_model=fake, log_path=None))
    villa = {k: v for k, v in SEED_LISTINGS[352013].items() if k not in ("id", "createTime", "updateTime")}
    p.mock.post("/mock/listings", json=villa)
    runs = [r for r in p.orchestrator.runs if r["event"] == "ADD_LISTINGS"]
    assert runs and all(r["notes_posted"] == 0 for r in runs)


def test_listing_nobody_can_afford_starts_no_lead_run(make_pipeline, settings):
    p = make_pipeline(llm=LLMService(settings, chat_model=FakeChatModel(propose()), log_path=None))
    p.mock.post("/mock/listings", json={"listingType": "SELL", "price": 95_000_000, "title": "Palace"})
    assert [r for r in p.orchestrator.runs if r["event"] == "ADD_LISTINGS"] == [] and p.llm.calls_made == 0


def test_mock_refuses_a_duplicate_listing_id(seed):
    r = seed.mock.post("/mock/listings", json={"id": 352013, "title": "dup"})
    assert r.status_code == 409


def test_agent_4_is_registered_in_the_app(settings, store):
    from src.main import build_orchestrator

    orch = build_orchestrator(settings, store)
    assert AGENT_ID in orch.agents and orch.budget_tolerance == settings.budget_tolerance


def test_fan_out_story_and_flow(make_pipeline, settings):
    from ui.story import build_flow, build_story

    fake = FakeChatModel({"action": "abstain", "reason": "Not suitable."})
    p = make_pipeline(llm=LLMService(settings, chat_model=fake, log_path=None))
    villa = {k: v for k, v in SEED_LISTINGS[352013].items() if k not in ("id", "createTime", "updateTime")}
    p.mock.post("/mock/listings", json=villa)
    fan = [t for t in p.store.trace_runs() if t["trace_id"].startswith("add_listings-listing")][0]
    events = p.store.trace_events(fan["trace_id"])
    texts = [s.text for s in build_story(events)]
    assert texts[0].startswith("Pixxi webhook: New listing published (ADD_LISTINGS)")
    assert any("2 active lead(s) have a budget (±10%) and type that fit this SELL listing at AED 4,090,000" in t
               for t in texts)
    assert texts[-1].startswith("Fan-out complete: 2 lead run(s), 0 recommendation note(s)")
    assert [n.label for n in build_flow(events)][-1] == "Agent 4: one run per lead"


def test_after_agent_1_the_supervisor_can_choose_agent_4(read_tools):
    from src.orchestrator.policy import RunFacts, eligible

    facts = RunFacts("ADD_LEAD_NOTE", {"lead_id": 900002, "layer": 2}, read_tools)  # Agent 1 just ran
    allowed, _ = eligible(facts, ["agent_1_qualification", "agent_2_scoring", AGENT_ID],
                          done=["agent_1_qualification"])
    assert AGENT_ID in allowed  # forward match is eligible once Layer 2 exists

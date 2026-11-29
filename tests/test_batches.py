"""Evaluation batches (gap 11): proportions, determinism, notes written from the expected answers,
and the 'done when': all leads load into the mock."""

import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from data.synthetic.batches import (
    BATCH_DIR,
    DORMANCY_DAYS,
    PROFILES,
    REFERENCE_TIME,
    TIME_FMT,
    _phrases,
    build_batch,
    counts,
    expected_band,
)
from data.synthetic.generate_seed import main as generate_main
from mock_pixxi.app import create_app as create_mock
from src.agents.qualification import QualificationProposal, check_profile
from src.audit.privacy import redact

BATCHES = {name: build_batch(p) for name, p in PROFILES.items()}


def load(folder: str, name: str):
    return json.loads((BATCH_DIR / folder / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", list(PROFILES))
def test_written_files_match_the_generator(name):
    """The committed files are exactly what the fixed seed produces (regenerable, citable)."""
    p, data = PROFILES[name], BATCHES[name]
    for key in ("leads", "arrivals", "listings", "listing_arrivals", "activity_logs", "note_arrivals", "ground_truth"):
        assert load(p.folder, key) == json.loads(json.dumps(data[key])), key


def test_same_seed_same_batch_other_seed_other_batch():
    import dataclasses
    p = PROFILES["hot"]
    assert build_batch(p) == build_batch(p)
    assert build_batch(dataclasses.replace(p, seed=999))["leads"] != build_batch(p)["leads"]


@pytest.mark.parametrize("name,size,stages", [
    ("reference", 100, {"new": 25, "contacted": 30, "qualified": 20, "dormant": 25}),
    ("hot", 50, {"new": 20, "contacted": 15, "qualified": 10, "dormant": 5}),
    ("quiet", 50, {"new": 5, "contacted": 10, "qualified": 10, "dormant": 25}),
])
def test_size_and_stage_mix(name, size, stages):
    truth = BATCHES[name]["ground_truth"]["leads"]
    assert len(truth) == size
    assert {s: sum(1 for t in truth if t["stage"] == s) for s in stages} == stages
    data = BATCHES[name]
    assert len(data["leads"]) + len(data["arrivals"]) == size
    assert {l["id"] for l in data["arrivals"]} == {t["lead_id"] for t in truth if t["stage"] == "new"}


def test_reference_follows_table_3_4():
    truth = BATCHES["reference"]["ground_truth"]["leads"]
    by = lambda key: {v: sum(1 for t in truth if t[key] == v) for v in {t[key] for t in truth}}  # noqa: E731
    assert by("source_group") == {"portal": 45, "client_referral": 22, "social_media": 18, "exhibition": 10,
                                  "cold_call": 5}
    assert by("product")["offplan_apartment"] == 63
    assert by("compliance") == {"high": 60, "low": 40}
    nationalities = {l["nationality"] for l in BATCHES["reference"]["leads"] + BATCHES["reference"]["arrivals"]}
    assert len(nationalities) == 12


def test_batch_characters_differ():
    share = lambda name, key, value: sum(  # noqa: E731
        1 for t in BATCHES[name]["ground_truth"]["leads"] if t[key] == value) / len(BATCHES[name]["ground_truth"]["leads"])
    assert share("hot", "compliance", "high") > share("reference", "compliance", "high") > share("quiet", "compliance", "high")
    edge = lambda name: sum(1 for t in BATCHES[name]["ground_truth"]["leads"] if t["edge_case"])  # noqa: E731
    assert edge("quiet") / 50 >= 0.25 and edge("hot") / 50 < 0.1
    assert len(BATCHES["hot"]["listing_arrivals"]) > len(BATCHES["reference"]["listing_arrivals"]) > \
        len(BATCHES["quiet"]["listing_arrivals"])


def test_counts_are_exact():
    assert counts({"a": .45, "b": .22, "c": .18, "d": .10, "e": .05}, 100) == {"a": 45, "b": 22, "c": 18, "d": 10, "e": 5}
    assert sum(counts({"x": 1 / 3, "y": 1 / 3, "z": 1 / 3}, 13).values()) == 13


@pytest.mark.parametrize("name", list(PROFILES))
def test_recency_dormant_31_to_180_days_others_30_or_less(name):
    for t in BATCHES[name]["ground_truth"]["leads"]:
        days = t["days_since_human_activity"]
        if t["stage"] == "dormant":
            assert DORMANCY_DAYS < days <= 180, t
        else:
            assert days <= DORMANCY_DAYS, t


@pytest.mark.parametrize("name", list(PROFILES))
def test_only_high_compliance_leads_have_agent_notes(name):
    data = BATCHES[name]
    truth = {t["lead_id"]: t for t in data["ground_truth"]["leads"]}
    for log in data["activity_logs"] + data["note_arrivals"]:
        t = truth[log["leadId"]]
        assert t["compliance"] == "high" and t["stage"] != "new"
    noted = {l["leadId"] for l in data["activity_logs"] + data["note_arrivals"] if l["type"] == "Note"}
    assert noted == {lid for lid, t in truth.items() if t["expected"]["agent1_should_run"]}


@pytest.mark.parametrize("name", list(PROFILES))
def test_every_expected_layer2_can_be_proven_from_the_note(name):
    """Agent 1's own quote check passes when the expected profile is quoted from the generated note:
    the note really states what the ground truth says, and nothing else is expected."""
    data = BATCHES[name]
    notes = {l["leadId"]: l["message"] for l in data["activity_logs"] + data["note_arrivals"] if l["type"] == "Note"}
    leads = {l["id"]: l for l in data["leads"]}
    checked = 0
    for t in data["ground_truth"]["leads"]:
        l2 = t["expected"]["layer2"]
        if l2 is None:
            continue
        rent = t["client_type"] == "RENT"
        quotes = {f: ph for f, ph in _phrases(l2 | {"purpose_phrase": _purpose_phrase(notes[t["lead_id"]], l2)}, rent)
                  if f != "intent"}
        proposal = QualificationProposal(**{k: v for k, v in l2.items()},
                                         evidence=[{"field": f, "quote": q} for f, q in quotes.items()],
                                         headline="h")
        assert check_profile(proposal, [notes[t["lead_id"]]], leads[t["lead_id"]]["clientType"]) == [], t["lead_id"]
        checked += 1
    assert checked >= 10


def _purpose_phrase(note: str, l2: dict) -> str:
    from data.synthetic.batches import PURPOSE

    if l2["purpose"] == "unknown":
        return ""
    return next(ph for ph in PURPOSE[l2["purpose"]] if ph.lower() in note.lower())


@pytest.mark.parametrize("name", list(PROFILES))
def test_notes_use_three_styles_and_contain_no_personal_data(name):
    data = BATCHES[name]
    msgs = [l["message"] for l in data["activity_logs"] + data["note_arrivals"] if l["type"] == "Note"]
    assert any(m.startswith("WhatsApp chat (pasted):") for m in msgs)
    assert any(m.startswith("Call summary (") for m in msgs)
    assert any(m.startswith("Called client.") for m in msgs)
    names = {l["name"] for l in data["leads"] + data["arrivals"]}
    for m in msgs:
        assert redact(m, names) == m  # no phone numbers, e-mails or client names in the notes
        assert "nationality" not in m.lower() and "gender" not in m.lower()


@pytest.mark.parametrize("name", list(PROFILES))
def test_expected_answers_follow_the_rules(name):
    data = BATCHES[name]
    leads = {l["id"]: l for l in data["leads"] + data["arrivals"]}
    by_id = {l["id"]: l for l in data["listings"]}
    for t in data["ground_truth"]["leads"]:
        e = t["expected"]
        assert e["m1_should_run"] == (t["stage"] == "new")
        assert e["agent3_should_draft"] == (t["stage"] == "dormant")
        assert e["score_band"] in ("high", "medium", "low")
        low, high = expected_band(leads[t["lead_id"]], e["layer2"])
        for lid in e["listing_matches"]:
            price = by_id[lid]["price"]
            assert (low or 0) * 0.9 <= price <= high * 1.1
            assert (by_id[lid]["listingType"] == "RENT") == (t["client_type"] == "RENT")
        if not e["listing_matches"]:
            assert any(a["agent"] == "agent_4_recommendation" for a in e["should_abstain"])
    assert data["ground_truth"]["written_before_agents_ran"] is True


def test_quiet_batch_has_edge_cases_of_each_kind():
    kinds = {t["edge_case"] for t in BATCHES["quiet"]["ground_truth"]["leads"]}
    assert {"budget_below_listing", "no_listing", "missing_fields"} <= kinds
    leads = {l["id"]: l for l in BATCHES["quiet"]["leads"] + BATCHES["quiet"]["arrivals"]}
    for t in BATCHES["quiet"]["ground_truth"]["leads"]:
        if t["edge_case"] == "missing_fields":
            assert leads[t["lead_id"]]["budget"] is None
        if t["edge_case"] == "no_listing":
            assert leads[t["lead_id"]]["property"] is None


@pytest.mark.parametrize("name", list(PROFILES))
def test_done_when_all_leads_load_into_the_mock(name):
    p, data = PROFILES[name], BATCHES[name]
    app = create_mock(dispatcher=lambda url, payload: None, fixtures_dir=BATCH_DIR / p.folder)
    with TestClient(app) as mock:
        h = {"X-PIXXI-TOKEN": "mock-token"}
        body = {"page": 1, "size": 500}
        assert mock.post("/pixxiapi/v1/lead/list", json=body, headers=h).json()["data"]["total"] == len(data["leads"])
        for lead in data["arrivals"]:
            assert mock.post("/mock/leads", json=lead).status_code == 200
        for note in data["note_arrivals"]:
            assert mock.post(f"/mock/leads/{note['leadId']}/notes", json={"message": note["message"]}).status_code == 200
        assert mock.post("/pixxiapi/v1/lead/list", json=body, headers=h).json()["data"]["total"] == p.leads
        assert len(app.state.mock.listings) == len(data["listings"])


def test_reference_time_and_manifest():
    m = BATCHES["reference"]["manifest"]
    assert m["seed"] == 101 and m["counts"]["leads_total"] == 100
    assert datetime.strptime(m["reference_time"], TIME_FMT).replace(tzinfo=REFERENCE_TIME.tzinfo) == REFERENCE_TIME
    assert "generate_seed --profile reference --seed 101" in m["regenerate"]


def test_cli_writes_a_batch_and_leaves_the_seed_alone(tmp_path):
    seed_before = (BATCH_DIR.parent / "seed" / "leads.json").read_text(encoding="utf-8")
    assert generate_main(["--profile", "quiet", "--out", str(tmp_path / "C")]) == 0
    assert json.loads((tmp_path / "C" / "manifest.json").read_text(encoding="utf-8"))["profile"] == "quiet"
    assert (BATCH_DIR.parent / "seed" / "leads.json").read_text(encoding="utf-8") == seed_before

"""LLM judge sample and ratings (fake LLM only) and the post-hoc reverse answer key."""

import csv

import pytest

from eval.metrics import strict_reverse_pairs
from eval.report import RATING_COLUMNS, read_ratings
from eval.review import (JUDGE_FILE, DraftVerdict, RelevanceVerdict, judge_as_ratings, make_sample, review_md,
                         run_judge, summary)
from src.llm.service import LLMService
from tests.fakes import FakeChatModel


def _sheet(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RATING_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({**{c: "" for c in RATING_COLUMNS}, **r})


def _row(batch, i, agent):
    return {"item_id": f"{batch}-{i}-{agent[-3:]}", "batch": batch, "lead_id": i, "agent": agent,
            "kind": "re-engagement draft" if agent == "agent_3_reengagement" else "forward recommendation",
            "context": "BUY ready_apartment, budget 1-2 AED", "output": "Hello, a listing in Dubai Marina fits."}


@pytest.fixture
def results(tmp_path):
    for batch in ("A_reference", "A_reference-noM2", "B_hot"):
        _sheet(tmp_path / batch / "rating_sheet.csv",
               [_row(batch, i, "agent_3_reengagement") for i in range(10)]
               + [_row(batch, i, "agent_4_recommendation") for i in range(20)])
    return tmp_path


def test_sample_is_fixed_and_leaves_out_the_baseline(results):
    path = make_sample(results, n_drafts=5, n_recs=8)
    rows = read_ratings(path)
    assert len(rows) == 13 and not any(r["batch"].endswith("-noM2") for r in rows)
    assert sum(r["agent"] == "agent_3_reengagement" for r in rows) == 5
    first = [r["item_id"] for r in rows]
    with pytest.raises(FileExistsError):  # the judge ratings refer to this sample
        make_sample(results, n_drafts=5, n_recs=8)
    make_sample(results, n_drafts=5, n_recs=8, overwrite=True)
    assert [r["item_id"] for r in read_ratings(path)] == first  # same seed, same sample


def test_judge_uses_the_fake_llm_and_feeds_the_metrics(results, settings):
    make_sample(results, n_drafts=3, n_recs=4)

    def answer(schema, messages):
        return DraftVerdict(reason="ok", rating=4) if schema is DraftVerdict else RelevanceVerdict(reason="ok", relevant=True)

    fake = FakeChatModel(answer)
    llm = LLMService(settings.model_copy(update={"llm_max_calls_per_process": 100}), chat_model=fake, log_path=None)
    run_judge(results, llm)
    judged = read_ratings(results / JUDGE_FILE)
    assert len(judged) == 7 and len(fake.calls) == 7
    assert {r["judge_rating_1_to_5"] for r in judged if r["agent"] == "agent_3_reengagement"} == {"4"}
    assert {r["judge_relevant_yes_no"] for r in judged if r["agent"] == "agent_4_recommendation"} == {"yes"}
    assert all(r["prompt"] == "eval_judge/v1" for r in [c.model_dump() for c in llm.records])
    run_judge(results, llm)  # already judged rows are not sent again
    assert len(fake.calls) == 7
    ratings = judge_as_ratings(results)
    assert len(ratings) == 7 and all(r["batch"] in ("A_reference", "B_hot") for r in ratings)


def test_summary():
    judge = [{"agent": "agent_3_reengagement", "judge_rating_1_to_5": "5"},
             {"agent": "agent_3_reengagement", "judge_rating_1_to_5": "2"},
             {"agent": "agent_4_recommendation", "judge_relevant_yes_no": "yes"},
             {"agent": "agent_4_recommendation", "judge_relevant_yes_no": "no"}]
    a = summary(judge)
    assert a["drafts_4plus"]["value"] == 0.5 and a["relevant"]["value"] == 0.5
    assert a["drafts_by_rating"][5] == 1 and a["drafts_by_rating"][2] == 1


def test_review_md_before_the_judge_ran(results):
    make_sample(results, n_drafts=2, n_recs=2)
    text = review_md(results)
    assert "LLM judge" in text and "n/a (0 items)" in text and "no human rater" in text


def test_posthoc_key_also_requires_area_and_bedrooms():
    gt = {"leads": [{"lead_id": 1, "expected": {"reverse_matches": [10, 11, 12]}},
                    {"lead_id": 2, "expected": {"reverse_matches": [10]}}]}
    leads = [{"id": 1, "region": "Dubai Marina", "rooms": "1|2"}, {"id": 2, "region": None, "rooms": None}]
    listings = [{"id": 10, "region": "Dubai Marina", "bedRooms": 2},
                {"id": 11, "region": "Business Bay", "bedRooms": 1},  # wrong area
                {"id": 12, "region": "dubai marina", "bedRooms": 3}]  # too many bedrooms
    assert strict_reverse_pairs(gt, leads, listings) == {(1, 10), (2, 10)}  # empty fields do not exclude

"""Evaluation harness (gap 12): replay, metrics, tables, rating sheet. A small generated batch and the
scripted LLM (eval/fake.py); no real model calls."""

import csv
import dataclasses
import json

import pytest

from data.synthetic.batches import PROFILES, write_batch
from eval.harness import run_batch
from eval.metrics import compute, wilson
from eval.report import comparison_md, read_ratings, results_md, write_outputs
from eval.run import _scripted_factory, main as run_main


def test_wilson_interval():
    w = wilson(8, 10)
    assert w["value"] == 0.8 and 0.49 < w["low"] < 0.5 and 0.94 < w["high"] < 0.95
    assert wilson(0, 0)["value"] is None
    assert wilson(5, 5)["high"] == 1.0 and wilson(0, 5)["low"] == 0.0


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    """A 12-lead batch (quiet profile mix) replayed once with the scripted LLM."""
    root = tmp_path_factory.mktemp("eval")
    profile = dataclasses.replace(PROFILES["quiet"], leads=12, folder="T_small", listing_arrivals=2)
    batch_dir = root / "T_small"
    write_batch(profile, batch_dir)
    out = root / "results" / "T_small"
    raw = run_batch(batch_dir, out, llm_factory=_scripted_factory, label="T_small")
    gt = json.loads((batch_dir / "ground_truth.json").read_text(encoding="utf-8"))
    metrics = compute(raw, gt)
    write_outputs(out, raw, gt, metrics)
    return {"raw": raw, "gt": gt, "metrics": metrics, "out": out, "batch_dir": batch_dir}


def test_replay_runs_every_event_without_human_input(small):
    raw, gt = small["raw"], small["gt"]
    events = {r["event"] for r in raw["runs"]}
    assert {"ADD_LEADS", "SCHEDULER"} <= events
    arrivals = sum(1 for t in gt["leads"] if t["arrives_as_new"])
    assert sum(1 for r in raw["runs"] if r["event"] == "ADD_LEADS") == arrivals
    assert sum(1 for r in raw["runs"] if r["event"] == "SCHEDULER") == len(gt["leads"])  # one sweep, all ACTIVE
    assert small["metrics"]["runs_without_human_input"]["value"] == 1.0
    assert raw["scripted_llm"] is True and raw["stopped_early"] is None


def test_hard_rules_are_all_zero_and_prompts_were_checked(small):
    m = small["metrics"]
    assert m["hard_rule_violations_total"] == 0
    assert m["prompts_checked"] == m["cost"]["llm_calls"] > 0


def test_agents_use_the_batch_reference_time(small):
    """Dormancy must follow the batch clock: drafts go exactly to the expected dormant leads."""
    m = small["metrics"]
    assert m["reengagement_recall"]["value"] == 1.0 and m["reengagement_precision"]["value"] == 1.0


def test_metrics_have_intervals_and_traces_are_used(small):
    m = small["metrics"]
    for key in ("m1_coverage", "score_band_accuracy", "reengagement_recall", "runs_without_human_input"):
        assert {"k", "n", "value", "low", "high"} <= set(m[key])
    auto = m["autonomy"]["agent_3_reengagement"]
    assert auto["runs"] == 12 and auto["reasoned_runs"] + auto["code_precheck_abstains"] == 12


def test_outputs_and_rating_sheet(small):
    out = small["out"]
    assert {"raw.json", "metrics.json", "results.md", "rating_sheet.csv"} <= {p.name for p in out.iterdir()}
    md = (out / "results.md").read_text(encoding="utf-8")
    assert "DRY RUN with the scripted LLM" in md and "Hard rules (must be 0)" in md
    rows = read_ratings(out / "rating_sheet.csv")
    drafts = [r for r in rows if r["agent"] == "agent_3_reengagement"]
    assert drafts and all(r["output"] for r in drafts)
    names = {l["name"] for l in json.loads((small["batch_dir"] / "leads.json").read_text(encoding="utf-8"))}
    assert not any(n in r["context"] + r["output"] for r in rows for n in names)  # no personal data for the judge


def test_m2_off_gives_the_baseline_window(small, tmp_path):
    raw = run_batch(small["batch_dir"], tmp_path / "noM2", llm_factory=_scripted_factory, m2_enabled=False,
                    label="T_small-noM2")
    m = compute(raw, small["gt"])
    windows = [n["decision"].get("contact_within_hours") for n in raw["notes"] if n["agent_id"] == "agent_2_scoring"]
    assert windows and set(windows) == {24}
    assert m["m2_enabled"] is False
    table = comparison_md([small["metrics"], m])
    assert "T_small-noM2" in table and "Includes DRY RUNS" in table


def test_cost_limit_stops_the_replay(small, tmp_path, monkeypatch):
    from src.llm.service import LLMService

    monkeypatch.setattr(LLMService, "total_cost", lambda self: 99.0)
    raw = run_batch(small["batch_dir"], tmp_path / "stop", llm_factory=_scripted_factory, max_cost_usd=0.5)
    assert raw["stopped_early"] and raw["runs"] == []
    assert "Stopped early" in results_md(compute(raw, small["gt"]))


def test_real_run_needs_an_api_key(monkeypatch, capsys):
    from src.config import Settings

    monkeypatch.setattr("src.config.get_settings", lambda: Settings(_env_file=None, openai_api_key=None))
    assert run_main(["run", "--batch", "C_quiet"]) == 1
    assert "--scripted" in capsys.readouterr().out


def test_report_uses_the_judge_ratings_and_adds_the_posthoc_metric(small):
    root = small["out"].parent
    assert run_main(["sample", "--results", str(root), "--drafts", "2", "--recs", "2"]) == 0
    sample = read_ratings(root / "judge_sample.csv")
    assert sample and "rating_1_to_5" not in sample[0]  # nothing for a human to fill in
    with (root / "judge_ratings.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["item_id", "agent", "judge_rating_1_to_5", "judge_relevant_yes_no", "judge_reason"])
        w.writeheader()
        for r in sample:
            draft = r["agent"] == "agent_3_reengagement"
            w.writerow({"item_id": r["item_id"], "agent": r["agent"], "judge_reason": "x",
                        "judge_rating_1_to_5": "5" if draft else "", "judge_relevant_yes_no": "" if draft else "yes"})
    assert run_main(["report", "--results", str(root)]) == 0
    m = json.loads((small["out"] / "metrics.json").read_text(encoding="utf-8"))
    if any(r["agent"] == "agent_3_reengagement" for r in sample):
        assert m["reengagement_rubric_4plus"]["value"] == 1.0
    if any(r["agent"] == "agent_4_recommendation" for r in sample):
        assert m["recommendation_relevant"]["value"] == 1.0
    assert "reverse_recall_posthoc" in m
    review = (root / "review.md").read_text(encoding="utf-8")
    assert "LLM judge" in review
    comparison = (root / "comparison.md").read_text(encoding="utf-8")
    assert "POST-HOC" in comparison and "(human)" not in comparison
    assert run_main(["sample", "--results", str(root)]) == 1  # the judge ratings refer to the existing sample

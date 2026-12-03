"""Run the evaluation (gap 12).

    # Free dry run of the harness with the scripted LLM (not evidence):
    uv run python -m eval.run run --batch A_reference --scripted

    # Real runs with the LLM from .env (raise LLM_MAX_CALLS_PER_PROCESS is not needed here: --max-calls):
    uv run python -m eval.run run --batch A_reference --max-cost 1.0
    uv run python -m eval.run run --batch A_reference --no-m2          # baseline: M2 off
    uv run python -m eval.run run --all --with-baseline --max-cost 3.0  # A, B, C and A without M2

    # After filling in rating_sheet.csv in a run folder: recompute metrics and tables (no LLM calls):
    uv run python -m eval.run report --results eval/results/<run>

    # LLM judge for the rated metrics (Agent 3 drafts, Agent 4 relevance):
    uv run python -m eval.run sample --results eval/results/<run>     # writes judge_sample.csv (no LLM)
    uv run python -m eval.run judge --results eval/results/<run>      # judge_ratings.csv (real LLM, small cost)
    uv run python -m eval.run report --results eval/results/<run>     # also writes review.md

Output: eval/results/<UTC timestamp>/<label>/{raw.json, metrics.json, results.md, rating_sheet.csv,
llm_calls.jsonl} and eval/results/<UTC timestamp>/comparison.md.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from data.synthetic.batches import BATCH_DIR, PROFILES
from eval.metrics import compute, strict_reverse_pairs
from eval.report import comparison_md, load_json, read_ratings, write_outputs
from src.llm.service import LLMService

RESULTS_DIR = Path(__file__).resolve().parent / "results"
FOLDERS = [p.folder for p in PROFILES.values()]


def _scripted_factory(settings):
    from eval.fake import ScriptedChatModel

    return LLMService(settings, chat_model=ScriptedChatModel())


def run(args: argparse.Namespace) -> int:
    from eval.harness import run_batch

    folders = FOLDERS if args.all else [args.batch]
    plan = [(f, True) for f in folders]
    if args.no_m2:
        plan = [(f, False) for f in folders]
    elif args.with_baseline:
        plan.append((folders[0], False))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = Path(args.out) if args.out else RESULTS_DIR / (stamp + ("-dryrun" if args.scripted else ""))
    factory = _scripted_factory if args.scripted else None
    if not args.scripted:
        from src.config import get_settings

        s = get_settings()
        if s.llm_api_key is None or not s.llm_api_key.get_secret_value().strip():
            print("No LLM API key in .env. Use --scripted for a free dry run.")
            return 1
    budget_left = args.max_cost
    all_metrics = []
    for folder, m2 in plan:
        label = folder + ("" if m2 else "-noM2")
        out = root / label
        print(f"\n=== {label} {'(scripted LLM, dry run)' if args.scripted else ''} -> {out}")
        raw = run_batch(BATCH_DIR / folder, out, llm_factory=factory, m2_enabled=m2, max_cost_usd=budget_left,
                        max_calls=args.max_calls, label=label,
                        progress=(lambda msg: print("  " + msg)) if args.verbose else (lambda msg: None))
        gt = load_json(BATCH_DIR / folder / "ground_truth.json")
        metrics = compute(raw, gt, read_ratings(out / "rating_sheet.csv"))
        write_outputs(out, raw, gt, metrics)
        all_metrics.append(metrics)
        budget_left -= metrics["cost"]["cost_usd"]
        print(f"  {metrics['cost']['llm_calls']} LLM calls, ${metrics['cost']['cost_usd']:.4f}, "
              f"{metrics['hard_rule_violations_total']} hard-rule violations, {raw['runtime_s']} s"
              + (f"  STOPPED EARLY: {raw['stopped_early']}" if raw["stopped_early"] else ""))
    (root / "comparison.md").write_text(comparison_md(all_metrics), encoding="utf-8")
    print(f"\nResults: {root}  (open comparison.md and each results.md)")
    return 0


def _strict_reverse(batch_dir: Path, gt: dict) -> set:
    leads = load_json(batch_dir / "leads.json")
    if (batch_dir / "arrivals.json").exists():
        leads = leads + load_json(batch_dir / "arrivals.json")
    listings = load_json(batch_dir / "listings.json")
    if (batch_dir / "listing_arrivals.json").exists():
        listings = listings + load_json(batch_dir / "listing_arrivals.json")
    return strict_reverse_pairs(gt, leads, listings)


def report(args: argparse.Namespace) -> int:
    from eval.review import JUDGE_FILE, REVIEW_FILE, judge_as_ratings, review_md

    root = Path(args.results)
    judged = judge_as_ratings(root) if (root / JUDGE_FILE).exists() else []
    all_metrics = []
    for out in sorted(p for p in root.iterdir() if (p / "raw.json").exists()):
        raw = load_json(out / "raw.json")
        batch_dir = Path(raw.get("batch_dir") or BATCH_DIR / raw["folder"])
        gt = load_json(batch_dir / "ground_truth.json")
        ratings = [r for r in judged if r["batch"] == out.name]  # the LLM judge's ratings for this batch
        metrics = compute(raw, gt, ratings, strict_reverse=_strict_reverse(batch_dir, gt))
        write_outputs(out, raw, gt, metrics)
        all_metrics.append(metrics)
        print(f"{out.name}: recomputed ({sum(1 for r in ratings if r.get('rating_1_to_5') or r.get('relevant_yes_no'))} rated rows)")
    if not all_metrics:
        print(f"No run folders with raw.json under {root}")
        return 1
    (root / "comparison.md").write_text(comparison_md(all_metrics), encoding="utf-8")
    if (root / JUDGE_FILE).exists():
        (root / REVIEW_FILE).write_text(review_md(root), encoding="utf-8")
        print(f"Wrote {root / REVIEW_FILE}")
    return 0


def sample(args: argparse.Namespace) -> int:
    from eval.review import make_sample

    try:
        path = make_sample(Path(args.results), args.drafts, args.recs, overwrite=args.overwrite)
    except FileExistsError as e:
        print(e)
        return 1
    print(f"Wrote {path}. Next: eval.run judge")
    return 0


def judge(args: argparse.Namespace) -> int:
    from eval.review import SAMPLE_FILE, run_judge
    from src.config import get_settings

    root = Path(args.results)
    if not (root / SAMPLE_FILE).exists():
        print(f"No {SAMPLE_FILE} in {root}: run `sample` first")
        return 1
    s = get_settings()
    if s.llm_api_key is None or not s.llm_api_key.get_secret_value().strip():
        print("No LLM API key in .env.")
        return 1
    s = s.model_copy(update={"llm_max_calls_per_process": args.max_calls})
    llm = LLMService(s, log_path=root / "judge_llm_calls.jsonl")
    path = run_judge(root, llm, max_cost_usd=args.max_cost)
    cost = sum(r.cost_usd or 0 for r in llm.records)
    print(f"Wrote {path}: {len(llm.records)} LLM calls, ${cost:.4f} ({s.llm_model})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluation harness: replay batches, compute metrics, write tables.")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="replay one or all batches")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--batch", choices=FOLDERS)
    g.add_argument("--all", action="store_true", help="A_reference, B_hot and C_quiet")
    r.add_argument("--no-m2", action="store_true", help="run with M2 off (baseline window) instead")
    r.add_argument("--with-baseline", action="store_true", help="also run the first batch with M2 off")
    r.add_argument("--scripted", action="store_true", help="free dry run with the scripted LLM (not evidence)")
    r.add_argument("--max-cost", type=float, default=2.0, help="stop when the estimated LLM cost passes this (USD)")
    r.add_argument("--max-calls", type=int, default=3000, help="LLM call limit for the run")
    r.add_argument("--out", default=None, help="results folder (default eval/results/<timestamp>)")
    r.add_argument("--verbose", action="store_true", help="print every replay step")
    rep = sub.add_parser("report", help="recompute metrics and tables from saved raw results and ratings")
    rep.add_argument("--results", required=True)
    sa = sub.add_parser("sample", help="write a fixed random sample for the LLM judge (judge_sample.csv); no LLM")
    sa.add_argument("--results", required=True)
    sa.add_argument("--drafts", type=int, default=25, help="Agent 3 drafts in the sample")
    sa.add_argument("--recs", type=int, default=40, help="Agent 4 recommendations in the sample")
    sa.add_argument("--overwrite", action="store_true", help="replace an existing sample")
    ju = sub.add_parser("judge", help="LLM judge rates the sample rows (judge_ratings.csv); real LLM calls")
    ju.add_argument("--results", required=True)
    ju.add_argument("--max-cost", type=float, default=0.5, help="stop when the estimated cost passes this (USD)")
    ju.add_argument("--max-calls", type=int, default=200)
    args = parser.parse_args(argv)
    return {"run": run, "report": report, "sample": sample, "judge": judge}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())

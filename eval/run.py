"""Run the evaluation (gap 12).

    # Free dry run of the harness with the scripted LLM (not evidence):
    uv run python -m eval.run run --batch A_reference --scripted

    # Real runs with the LLM from .env (raise LLM_MAX_CALLS_PER_PROCESS is not needed here: --max-calls):
    uv run python -m eval.run run --batch A_reference --max-cost 1.0
    uv run python -m eval.run run --batch A_reference --no-m2          # baseline: M2 off
    uv run python -m eval.run run --all --with-baseline --max-cost 3.0  # A, B, C and A without M2

    # After filling in rating_sheet.csv in a run folder: recompute metrics and tables (no LLM calls):
    uv run python -m eval.run report --results eval/results/<run>

Output: eval/results/<UTC timestamp>/<label>/{raw.json, metrics.json, results.md, rating_sheet.csv,
llm_calls.jsonl} and eval/results/<UTC timestamp>/comparison.md.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from data.synthetic.batches import BATCH_DIR, PROFILES
from eval.metrics import compute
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


def report(args: argparse.Namespace) -> int:
    root = Path(args.results)
    all_metrics = []
    for out in sorted(p for p in root.iterdir() if (p / "raw.json").exists()):
        raw = load_json(out / "raw.json")
        batch_dir = Path(raw.get("batch_dir") or BATCH_DIR / raw["folder"])
        gt = load_json(batch_dir / "ground_truth.json")
        metrics = compute(raw, gt, read_ratings(out / "rating_sheet.csv"))
        write_outputs(out, raw, gt, metrics)
        all_metrics.append(metrics)
        print(f"{out.name}: recomputed ({len(read_ratings(out / 'rating_sheet.csv'))} rating rows)")
    if not all_metrics:
        print(f"No run folders with raw.json under {root}")
        return 1
    (root / "comparison.md").write_text(comparison_md(all_metrics), encoding="utf-8")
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
    args = parser.parse_args(argv)
    return run(args) if args.command == "run" else report(args)


if __name__ == "__main__":
    sys.exit(main())

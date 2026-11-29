"""Result tables (Markdown) and the human rating sheet (CSV) for the evaluation.

- results.md per batch run: every metric with its 95 percent interval and the README target.
- comparison.md: batches side by side (A vs B vs C), plus A with vs without M2 when both exist.
- rating_sheet.csv: Agent 3 drafts (rate 1-5) and Agent 4 recommendations (relevant yes/no), with
  the lead context a rater needs and no personal data. Fill in the empty columns, then run
  `uv run python -m eval.run report --results <folder>` to add the ratings to the tables.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from eval.metrics import AGENTS, TARGETS

RATING_COLUMNS = ["item_id", "batch", "lead_id", "agent", "kind", "context", "output", "rating_1_to_5",
                  "relevant_yes_no", "rater", "comment"]
ROWS = [
    ("M1: new leads with a Layer 1 note", "m1_coverage"),
    ("M1: edge cases flagged (budget below listing, no listing, missing budget)", "m1_edge_cases_flagged"),
    ("Agent 1: ran on leads with a replayed note", "qualification_ran"),
    ("Agent 1: field precision", "qualification_precision"),
    ("Agent 1: field recall", "qualification_recall"),
    ("Agent 1: intent level accuracy", "qualification_intent_accuracy"),
    ("Agent 2: score band matches the expected band", "score_band_accuracy"),
    ("M2: high-intent leads with a window of 4 h or less", "timing_high_intent_4h"),
    ("Agent 3: dormant leads with a draft (recall)", "reengagement_recall"),
    ("Agent 3: drafts that went to dormant leads (precision)", "reengagement_precision"),
    ("Agent 3: non-dormant leads correctly left alone", "reengagement_correct_abstain"),
    ("Agent 3: drafts rated 4 of 5 or higher (human)", "reengagement_rubric_4plus"),
    ("Agent 4: picks within the budget tolerance", "recommendation_within_tolerance"),
    ("Agent 4: picks among the expected matches", "recommendation_among_expected"),
    ("Agent 4: picks also in Pixxi's own matching (baseline overlap)", "recommendation_overlap_pixxi_baseline"),
    ("Agent 4: reverse matches that fit (precision)", "reverse_precision"),
    ("Agent 4: expected reverse matches found (recall)", "reverse_recall"),
    ("Agent 4: recommendations relevant (human)", "recommendation_relevant"),
    ("Runs completed without human input", "runs_without_human_input"),
]


def fmt(p: dict | None) -> str:
    if not p or p.get("value") is None:
        return "n/a (0 items)"
    return f"{p['value'] * 100:.1f}% ({p['low'] * 100:.1f}-{p['high'] * 100:.1f}), n={p['n']}"


def _target(key: str) -> str:
    t = TARGETS.get(key)
    return f"≥ {t:.0%}" if t else ""


def results_md(m: dict) -> str:
    head = [f"# Evaluation results: {m['label']}", "",
            f"Batch `{m['batch']}` ({m['leads']} leads) · model `{m['model']}` · M2 {'on' if m['m2_enabled'] else 'off (baseline)'}"]
    if m["scripted_llm"]:
        head.append("\n> **DRY RUN with the scripted LLM (eval/fake.py). Not evidence; checks the harness only.**")
    if m["stopped_early"]:
        head.append(f"\n> **Stopped early:** {m['stopped_early']}")
    lines = head + ["", "Values: share with 95% Wilson interval and number of items.", "",
                    "| Metric | Result | Target |", "| --- | --- | --- |"]
    lines += [f"| {label} | {fmt(m.get(key))} | {_target(key)} |" for label, key in ROWS]
    t = m["timing_median_window_h"]
    lines += ["", f"M2 median contact window: high-intent leads {t['high_intent']} h, all scored leads {t['all']} h "
                  f"(baseline {t['baseline_h']} h).", "",
              "## Agent 1 per field", "", "| Field | Precision | Recall |", "| --- | --- | --- |"]
    lines += [f"| {f} | {fmt(v['precision'])} | {fmt(v['recall'])} |" for f, v in m["qualification_per_field"].items()]
    lines += ["", "## Agent 2 score bands (rows: expected, columns: scored)", "", "| expected \\ scored | high | medium | low |",
              "| --- | --- | --- | --- |"]
    for e in ("high", "medium", "low"):
        row = m["score_band_confusion"].get(e, {})
        lines.append(f"| {e} | {row.get('high', 0)} | {row.get('medium', 0)} | {row.get('low', 0)} |")
    lines += ["", "## Autonomy (from the C9 trace)", "",
              "Reasoned runs reached the LLM; precheck abstains were stopped by code before any LLM call.", "",
              "| Agent | Runs | Reasoned | Precheck abstains | Chose a read | Re-planned | LLM abstained (reason) | Read paths | Mean steps |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for a in AGENTS:
        x = m["autonomy"][a]
        lines.append(f"| {a} | {x['runs']} | {x['reasoned_runs']} | {x['code_precheck_abstains']} | {fmt(x['chose_a_read'])} | "
                     f"{fmt(x['replanned'])} | {fmt(x['llm_abstained_with_reason'])} | {x['distinct_read_paths']} | "
                     f"{x['mean_loop_steps']} |")
    v = m["hard_rule_violations"]
    lines += ["", "## Hard rules (must be 0)", "", "| Rule | Violations |", "| --- | --- |"]
    lines += [f"| {k.replace('_', ' ')} | {n} |" for k, n in v.items()]
    lines += [f"| **total** | **{m['hard_rule_violations_total']}** |", "",
              f"{m['prompts_checked']} LLM prompts were checked for personal data.", ""]
    c = m["cost"]
    lines += ["## Cost and reliability", "", "| Item | Value |", "| --- | --- |",
              f"| LLM calls | {c['llm_calls']} ({c['failed_calls']} failed) |",
              f"| Tokens | {c['input_tokens']} in / {c['output_tokens']} out |",
              f"| Cost (estimate) | ${c['cost_usd']:.4f} |",
              f"| Orchestrator runs | {c['runs']} ({c['run_errors']} errors) |",
              f"| Runtime | {c['runtime_s']} s |",
              f"| Calls by component | {', '.join(f'{k} {n}' for k, n in sorted(c['calls_by_agent'].items()))} |", ""]
    return "\n".join(lines)


def comparison_md(metrics: list[dict]) -> str:
    cols = [m["label"] for m in metrics]
    lines = ["# Evaluation: batches compared", "",
             "Each cell: share with 95% Wilson interval and number of items. A difference between batches "
             "is meaningful when the intervals do not overlap.", "",
             "| Metric | " + " | ".join(cols) + " | Target |", "| --- | " + " | ".join("---" for _ in cols) + " | --- |"]
    for label, key in ROWS:
        lines.append(f"| {label} | " + " | ".join(fmt(m.get(key)) for m in metrics) + f" | {_target(key)} |")
    lines.append("| Hard-rule violations | " + " | ".join(str(m["hard_rule_violations_total"]) for m in metrics) + " | 0 |")
    lines.append("| LLM calls / cost | " + " | ".join(f"{m['cost']['llm_calls']} / ${m['cost']['cost_usd']:.4f}"
                                                    for m in metrics) + " | |")
    if any(m["scripted_llm"] for m in metrics):
        lines += ["", "> **Includes DRY RUNS with the scripted LLM: not evidence.**"]
    return "\n".join(lines) + "\n"


def rating_rows(raw: dict, ground_truth: dict) -> list[dict]:
    truth = {t["lead_id"]: t for t in ground_truth["leads"]}
    rows = []
    for n in raw["notes"]:
        lid, agent = int(n["lead_id"]), n["agent_id"]
        t = truth.get(lid, {})
        l2 = (t.get("expected") or {}).get("layer2") or {}
        context = (f"{t.get('client_type')} {t.get('product')}, stage {t.get('stage')}, "
                   f"budget {l2.get('budget_min_aed') or '?'}-{l2.get('budget_max_aed') or '?'} AED, "
                   f"timeline {l2.get('timeline', 'unknown')}, purpose {l2.get('purpose', 'unknown')}")
        if agent == "agent_3_reengagement":
            rows.append({"item_id": f"{raw['label']}-{lid}-draft", "batch": raw["label"], "lead_id": lid, "agent": agent,
                         "kind": "re-engagement draft", "context": context + f", dormant {n['decision'].get('dormant_days')} days",
                         "output": n["decision"].get("draft", "")})
        elif agent == "agent_4_recommendation":
            for r in n["decision"].get("recommendations", []):
                rows.append({"item_id": f"{raw['label']}-{lid}-{r['listing_id']}", "batch": raw["label"], "lead_id": lid,
                             "agent": agent, "kind": f"{n['decision'].get('mode')} recommendation", "context": context,
                             "output": f"{r.get('title')} · AED {r.get('price_aed')} · {r.get('fit')} fit: {r.get('why')}"})
    return rows


def write_rating_sheet(path: Path, rows: list[dict]) -> None:
    """Write the sheet, keeping ratings already entered for the same items."""
    existing = {r["item_id"]: r for r in read_ratings(path)}
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RATING_COLUMNS)
        w.writeheader()
        for row in rows:
            old = existing.get(row["item_id"], {})
            w.writerow({**{c: "" for c in RATING_COLUMNS}, **row,
                        **{k: old[k] for k in ("rating_1_to_5", "relevant_yes_no", "rater", "comment") if old.get(k)}})


def read_ratings(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_outputs(out_dir: Path, raw: dict, ground_truth: dict, metrics: dict) -> None:
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=1, ensure_ascii=False), encoding="utf-8")
    (out_dir / "results.md").write_text(results_md(metrics), encoding="utf-8")
    write_rating_sheet(out_dir / "rating_sheet.csv", rating_rows(raw, ground_truth))


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))

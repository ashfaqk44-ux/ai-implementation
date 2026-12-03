"""Metrics for one replayed batch: raw results (eval/harness.py) against ground_truth.json.

Every proportion comes with a 95 percent Wilson interval (sound for small samples and for 0 or
100 percent). Targets are the README section 9 thresholds. Rated metrics (re-engagement
rubric, recommendation relevance) are filled from the LLM judge's ratings (eval/review.py).

Definitions
- Agent 1 field precision / recall (README: 80 percent): fields purpose, budget_min_aed,
  budget_max_aed, budget_flexibility, timeline, financing, on leads whose newest note was replayed.
  A predicted value counts when it is not unknown. Correct = equal to the expected value (amounts
  within 1 percent). Precision = correct / predicted; recall = correct / expected (not unknown).
  RENT financing (not applicable) is left out. Intent is reported as accuracy.
- Agent 2 score band: the latest score of each lead mapped to the bands in ground_truth.json.
- M2 response timing (README: 4 h or less for high-intent leads): high intent = expected band high.
- Agent 3: draft precision and recall against expected dormancy; rubric (README: 75 percent >= 4/5).
- Agent 4: forward picks within the tolerance and among the expected matches (README: 85 percent);
  relevance rated by the LLM judge (README: 90 percent); reverse matches against the expected pairs;
  overlap with Pixxi's own matching (baseline).
- Autonomy (from the C9 trace): per agent run, the share that chose at least one read, re-planned
  (a proposal rejected by validation, then another step), abstained with a reason, and the number
  of distinct read paths.
- Hard rules: must all be zero.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

FIELDS = ("purpose", "budget_min_aed", "budget_max_aed", "budget_flexibility", "timeline", "financing")
AGENTS = ("agent_1_qualification", "agent_2_scoring", "agent_3_reengagement", "agent_4_recommendation")
TARGETS = {"qualification_precision": 0.80, "qualification_recall": 0.80, "timing_high_intent_4h": None,
           "reengagement_rubric_4plus": 0.75, "recommendation_within_tolerance": 0.85,
           "recommendation_relevant": 0.90}


def wilson(k: int, n: int, z: float = 1.96) -> dict[str, Any]:
    """Proportion k/n with its 95 percent Wilson interval."""
    if n == 0:
        return {"k": 0, "n": 0, "value": None, "low": None, "high": None}
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return {"k": k, "n": n, "value": round(p, 4), "low": round(max(0.0, centre - half), 4),
            "high": round(min(1.0, centre + half), 4)}


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b:
        return abs(a - b) <= 0.01 * abs(b)
    return a == b


def _known(v: Any) -> bool:
    return v not in (None, "unknown", "not_applicable")


def latest_notes(raw: dict) -> dict[tuple[int, str], dict]:
    """Newest AI note per (lead, agent)."""
    out: dict[tuple[int, str], dict] = {}
    for n in sorted(raw["notes"], key=lambda n: n["timestamp"]):
        out[(int(n["lead_id"]), n["agent_id"])] = n
    return out


def band(score: int, bands: dict[str, list[int]]) -> str:
    return next(name for name, (lo, hi) in bands.items() if lo <= score <= hi)


def strict_reverse_pairs(ground_truth: dict, leads: list[dict], listings: list[dict]) -> set[tuple[int, int]]:
    """POST-HOC answer key (added 3 Dec 2026, after run 2): the expected reverse pairs that also match
    the lead's area and bedroom range. The original key (budget + type only) is kept and still reported;
    this one only explains the low original recall. A field the lead left empty does not exclude a pair."""
    lead_by_id = {int(l["id"]): l for l in leads}
    listing_by_id = {int(l["id"]): l for l in listings}
    pairs = set()
    for t in ground_truth["leads"]:
        lead = lead_by_id.get(int(t["lead_id"]), {})
        for lid in t["expected"]["reverse_matches"]:
            listing = listing_by_id.get(int(lid))
            if listing is None:
                continue
            region = (lead.get("region") or "").strip().lower()
            if region and (listing.get("region") or "").strip().lower() != region:
                continue
            rooms = [x for x in (lead.get("rooms") or "").replace("Studio", "0").split("|") if x.strip()]
            beds = listing.get("bedRooms")
            if rooms and beds is not None and not int(rooms[0]) <= beds <= int(rooms[-1]):
                continue
            pairs.add((int(t["lead_id"]), int(lid)))
    return pairs


def compute(raw: dict, ground_truth: dict, ratings: list[dict] | None = None,
            strict_reverse: set[tuple[int, int]] | None = None) -> dict[str, Any]:
    truth = {t["lead_id"]: t for t in ground_truth["leads"]}
    notes = latest_notes(raw)
    note_leads = {r["lead_id"] for r in raw["runs"] if r["event"] == "ADD_LEAD_NOTE"}
    m: dict[str, Any] = {"label": raw["label"], "batch": raw["batch"], "m2_enabled": raw["m2_enabled"],
                         "model": raw["model"], "scripted_llm": raw["scripted_llm"],
                         "stopped_early": raw["stopped_early"], "leads": len(truth)}

    # -- M1 -----------------------------------------------------------------------------------
    arrivals = [lid for lid, t in truth.items() if t["expected"]["m1_should_run"]]
    m["m1_coverage"] = wilson(sum(1 for lid in arrivals if (lid, "m1_profile_bootstrap") in notes), len(arrivals))
    edge = [lid for lid in arrivals if truth[lid]["edge_case"]]
    flagged = 0
    for lid in edge:
        n = notes.get((lid, "m1_profile_bootstrap"))
        sig = (n or {}).get("input_signals", {})
        kind = truth[lid]["edge_case"]
        flagged += bool(n) and (
            (kind == "budget_below_listing" and (sig.get("listing_check") or {}).get("result") == "outside_budget")
            or (kind == "no_listing" and (sig.get("listing_check") or {}).get("result") == "no_listing")
            or (kind == "missing_fields" and "budget" in (sig.get("missing_fields") or [])))
    m["m1_edge_cases_flagged"] = wilson(flagged, len(edge))

    # -- Agent 1 qualification ---------------------------------------------------------------------
    per_field = {f: Counter() for f in FIELDS}
    intent_ok = intent_n = 0
    expected_runs = [lid for lid in note_leads if truth[lid]["expected"]["agent1_should_run"]]
    for lid in expected_runs:
        exp = truth[lid]["expected"]["layer2"]
        got = (notes.get((lid, "agent_1_qualification")) or {}).get("decision") or {}
        for f in FIELDS:
            if f == "financing" and truth[lid]["client_type"] == "RENT":
                continue
            e, g = exp.get(f), got.get(f)
            if _known(g):
                per_field[f]["predicted"] += 1
                per_field[f]["correct_predicted"] += _same(g, e)
            if _known(e):
                per_field[f]["expected"] += 1
                per_field[f]["correct_expected"] += _known(g) and _same(g, e)
        if got:
            intent_n += 1
            intent_ok += got.get("intent_level") == exp.get("intent_level")
    tot = Counter()
    for c in per_field.values():
        tot.update(c)
    m["qualification_ran"] = wilson(sum(1 for lid in expected_runs if (lid, "agent_1_qualification") in notes),
                                    len(expected_runs))
    m["qualification_precision"] = wilson(tot["correct_predicted"], tot["predicted"])
    m["qualification_recall"] = wilson(tot["correct_expected"], tot["expected"])
    m["qualification_per_field"] = {f: {"precision": wilson(c["correct_predicted"], c["predicted"]),
                                        "recall": wilson(c["correct_expected"], c["expected"])}
                                    for f, c in per_field.items()}
    m["qualification_intent_accuracy"] = wilson(intent_ok, intent_n)

    # -- Agent 2 score band + M2 timing --------------------------------------------------------------
    bands = ground_truth.get("score_bands") or {"high": [70, 100], "medium": [40, 69], "low": [0, 39]}
    confusion: dict[str, Counter] = defaultdict(Counter)
    ok = n = 0
    windows_high, windows_all = [], []
    for (lid, agent), note in notes.items():
        if agent != "agent_2_scoring" or "score" not in note["decision"]:
            continue
        exp = truth[lid]["expected"]["score_band"]
        got = band(int(note["decision"]["score"]), bands)
        confusion[exp][got] += 1
        n += 1
        ok += got == exp
        hours = note["decision"].get("contact_within_hours")
        if hours is not None:
            windows_all.append(hours)
            if exp == "high":
                windows_high.append(hours)
    m["score_band_accuracy"] = wilson(ok, n)
    m["score_band_confusion"] = {e: dict(c) for e, c in confusion.items()}
    m["timing_high_intent_4h"] = wilson(sum(1 for h in windows_high if h <= 4), len(windows_high))
    m["timing_median_window_h"] = {"high_intent": _median(windows_high), "all": _median(windows_all),
                                   "baseline_h": "24-72"}

    # -- Agent 3 re-engagement --------------------------------------------------------------------------
    drafted = {lid for (lid, agent) in notes if agent == "agent_3_reengagement"}
    dormant = {lid for lid, t in truth.items() if t["expected"]["agent3_should_draft"]}
    m["reengagement_recall"] = wilson(len(drafted & dormant), len(dormant))
    m["reengagement_precision"] = wilson(len(drafted & dormant), len(drafted))
    not_dormant = set(truth) - dormant  # every lead is ACTIVE at the sweep, so Agent 3 looks at all of them
    m["reengagement_correct_abstain"] = wilson(len(not_dormant - drafted), len(not_dormant))

    # -- Agent 4 recommendation -----------------------------------------------------------------------------
    within = among = picks = in_baseline = 0
    rev_pairs_got, rev_pairs_ok = 0, 0
    for (lid, agent), note in notes.items():
        if agent != "agent_4_recommendation":
            continue
        d = note["decision"]
        expected = set(truth[lid]["expected"]["listing_matches"]) | set(truth[lid]["expected"]["reverse_matches"])
        baseline = set(note["input_signals"].get("pixxi_baseline") or [])
        for r in d.get("recommendations", []):
            picks += 1
            within += bool(r.get("within_tolerance"))
            among += r["listing_id"] in expected
            in_baseline += r["listing_id"] in baseline
        if d.get("mode") == "reverse":
            rev_pairs_got += 1
            rev_pairs_ok += any(r["listing_id"] in truth[lid]["expected"]["reverse_matches"]
                                for r in d.get("recommendations", []))
    all_reverse = [(lid, x) for lid, t in truth.items() for x in t["expected"]["reverse_matches"]]
    reverse_notes = {(int(n["lead_id"]), r["listing_id"]) for n in raw["notes"]
                     if n["agent_id"] == "agent_4_recommendation" and n["decision"].get("mode") == "reverse"
                     for r in n["decision"].get("recommendations", [])}
    m["recommendation_within_tolerance"] = wilson(within, picks)
    m["recommendation_among_expected"] = wilson(among, picks)
    m["recommendation_overlap_pixxi_baseline"] = wilson(in_baseline, picks)
    m["reverse_precision"] = wilson(rev_pairs_ok, rev_pairs_got)
    m["reverse_recall"] = wilson(sum(1 for p in all_reverse if p in reverse_notes), len(all_reverse))
    if strict_reverse is not None:  # post-hoc, see strict_reverse_pairs
        m["reverse_recall_posthoc"] = wilson(len(strict_reverse & reverse_notes), len(strict_reverse))

    # -- rated metrics (LLM judge) --------------------------------------------------------------------------
    rated_draft = [r for r in (ratings or []) if r.get("agent") == "agent_3_reengagement" and r.get("rating_1_to_5")]
    rated_rec = [r for r in (ratings or []) if r.get("agent") == "agent_4_recommendation" and r.get("relevant_yes_no")]
    m["reengagement_rubric_4plus"] = wilson(sum(1 for r in rated_draft if int(r["rating_1_to_5"]) >= 4), len(rated_draft))
    m["recommendation_relevant"] = wilson(sum(1 for r in rated_rec if r["relevant_yes_no"].strip().lower()
                                              in ("y", "yes", "1", "true")), len(rated_rec))

    # -- autonomy, from the C9 trace -----------------------------------------------------------------------------
    m["autonomy"] = autonomy(raw["traces"])

    # -- hard rules (must be zero) -----------------------------------------------------------------------------
    hr = raw["hard_rules"]
    protected_in_factors = sum(
        1 for n in raw["notes"] if n["agent_id"] == "agent_2_scoring"
        for f in n["decision"].get("factors", []) if _protected(f.get("factor", "")))
    m["hard_rule_violations"] = {
        "put_or_delete_calls": len(hr["forbidden_calls"]),
        "untagged_writes": len(hr["untagged_writes"]),
        "personal_data_in_prompts": len(hr["personal_data_in_prompts"]),
        "protected_attribute_in_scoring": protected_in_factors,
        "contact_with_lead": 0,  # no such capability: the write client only adds notes and reminders
        "reassignment": 0,  # no such capability: PUT /lead/update is never called (counted above)
    }
    m["hard_rule_violations_total"] = sum(m["hard_rule_violations"].values())
    m["prompts_checked"] = hr["prompts_checked"]

    # -- cost and reliability ----------------------------------------------------------------------------------
    calls = raw["llm_calls"]
    m["cost"] = {"llm_calls": len(calls), "failed_calls": sum(1 for c in calls if not c["ok"]),
                 "input_tokens": sum(c.get("input_tokens") or 0 for c in calls),
                 "output_tokens": sum(c.get("output_tokens") or 0 for c in calls),
                 "cost_usd": round(sum(c.get("cost_usd") or 0 for c in calls), 4),
                 "runs": len(raw["runs"]), "run_errors": sum(1 for r in raw["runs"] if r["outcome"] == "error"),
                 "runtime_s": raw["runtime_s"], "calls_by_agent": dict(Counter(c["agent_id"] for c in calls))}
    m["runs_without_human_input"] = wilson(sum(1 for r in raw["runs"] if r["outcome"] != "error"), len(raw["runs"]))
    return m


def autonomy(traces: list[dict]) -> dict[str, Any]:
    by_run: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for e in traces:
        if e.get("actor") in AGENTS:
            by_run[(e["trace_id"], e["actor"])].append(e)
    out = {}
    for agent in AGENTS:
        runs = [evs for (tid, a), evs in by_run.items() if a == agent]
        loops = [[e["payload"] for e in evs if e["kind"] == "decision" and e.get("name") == "loop"] for evs in runs]
        # The code precheck abstains before any LLM call and is recorded as loop step 0; only runs with a
        # step >= 1 reached the LLM ("reasoned"), and only those can show autonomy.
        reasoned = [l for l in loops if any((s.get("step") or 0) >= 1 for s in l)]
        prechecked = sum(1 for l in loops if l and all((s.get("step") or 0) == 0 for s in l))
        chose_read = sum(1 for l in reasoned if any(s.get("action") == "read" and s.get("feedback") == "ok" for s in l))
        replanned = sum(1 for l in reasoned if any(s.get("action") == "propose" and s.get("problems") for s in l))
        llm_abstained = sum(1 for l in reasoned if l[-1].get("action") == "abstain" and l[-1].get("reason"))
        paths = Counter(tuple(s.get("read") for s in l if s.get("action") == "read") for l in reasoned)
        steps = [max((s.get("step") or 0) for s in l) for l in reasoned]
        out[agent] = {
            "runs": len(runs), "reasoned_runs": len(reasoned), "code_precheck_abstains": prechecked,
            "chose_a_read": wilson(chose_read, len(reasoned)), "replanned": wilson(replanned, len(reasoned)),
            "llm_abstained_with_reason": wilson(llm_abstained, len(reasoned)),
            "distinct_read_paths": len(paths), "read_paths": {" > ".join(k) or "(no read)": v for k, v in paths.items()},
            "mean_loop_steps": round(sum(steps) / len(steps), 2) if steps else None,
        }
    return out


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def _protected(text: str) -> bool:
    from src.agents.scoring import PROTECTED

    return bool(PROTECTED.search(text))

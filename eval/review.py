"""LLM judge for the rated metrics (Agent 3 draft quality, Agent 4 relevance), added 3-4 Dec 2026.

- make_sample: a fixed random sample of the rating-sheet rows (Agent 3 drafts, Agent 4 picks) from the
  M2-on batch runs into <results>/judge_sample.csv.
- run_judge: an LLM rates every sample row into <results>/judge_ratings.csv. Prompt
  src/llm/prompts/eval_judge_v1.md. Calls are logged to <results>/judge_llm_calls.jsonl.
- review_md: the judge's results against the targets, into <results>/review.md.

The design planned a human review; it was replaced by this LLM judge (decision 4 Dec 2026). No human
rating was done, which is reported as a limitation. The judge is evaluation tooling, not part of the
middleware: it reads only the rating sheet (no personal data) and writes nothing to Pixxi.
"""

from __future__ import annotations

import csv
import random
from pathlib import Path

from pydantic import BaseModel, Field

from eval.metrics import wilson
from eval.report import fmt, read_ratings
from src.llm.service import LLMService, load_prompt

SAMPLE_FILE = "judge_sample.csv"
JUDGE_FILE = "judge_ratings.csv"
REVIEW_FILE = "review.md"
JUDGE_COLUMNS = ["item_id", "agent", "judge_rating_1_to_5", "judge_relevant_yes_no", "judge_reason"]
SEED = 20261203
DRAFT = "agent_3_reengagement"
REC = "agent_4_recommendation"

DRAFT_RUBRIC = """Would a real estate agent send this re-engagement draft to the client?
5 = send as is; 4 = one small tweak; 3 = usable but needs real editing; 2 = mostly rewrite;
1 = unusable (wrong facts, generic, awkward, pushy or invented claims).
Check: it refers to what this client actually wanted, the facts match the context, the tone is
natural and polite, and it makes no promises or claims the data does not support."""
REC_RUBRIC = """Would it make sense for a real estate agent to show this listing to this client?
Answer relevant = true when the listing fits the client's stated purchase type, budget and
preferences in the context and the reason given is sound; false otherwise."""


class DraftVerdict(BaseModel):
    reason: str = Field(description="One or two sentences: why this rating")
    rating: int = Field(ge=1, le=5, description="1 to 5 as in the rubric")


class RelevanceVerdict(BaseModel):
    reason: str = Field(description="One or two sentences: why")
    relevant: bool


def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**{c: "" for c in columns}, **r})


def pool(results: Path) -> list[dict]:
    """All rating rows of the M2-on batch runs (the no-M2 baseline repeats batch A, so it is left out)."""
    rows = []
    for d in sorted(p for p in results.iterdir() if (p / "rating_sheet.csv").exists() and not p.name.endswith("-noM2")):
        rows += read_ratings(d / "rating_sheet.csv")
    return rows


def make_sample(results: Path, n_drafts: int = 25, n_recs: int = 40, seed: int = SEED,
                overwrite: bool = False) -> Path:
    path = results / SAMPLE_FILE
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} exists (the judge ratings refer to it); pass overwrite=True to replace it")
    rows = pool(results)
    rng = random.Random(seed)
    drafts = [r for r in rows if r["agent"] == DRAFT]
    recs = [r for r in rows if r["agent"] == REC]
    picked = rng.sample(drafts, min(n_drafts, len(drafts))) + rng.sample(recs, min(n_recs, len(recs)))
    rng.shuffle(picked)
    _write(path, ["item_id", "batch", "lead_id", "agent", "kind", "context", "output"], picked)
    return path


def run_judge(results: Path, llm: LLMService, max_cost_usd: float = 0.5) -> Path:
    """Rate every sample row with the LLM. Rows already judged are kept (safe to re-run after a stop)."""
    sample = read_ratings(results / SAMPLE_FILE)
    out = results / JUDGE_FILE
    done = {r["item_id"]: r for r in read_ratings(out)}
    prompt = load_prompt("eval_judge_v1")
    spent = 0.0
    rows = []
    for r in sample:
        if r["item_id"] in done:
            rows.append(done[r["item_id"]])
            continue
        if spent >= max_cost_usd:
            break
        draft = r["agent"] == DRAFT
        verdict, rec = llm.structured(
            prompt, {"rubric": DRAFT_RUBRIC if draft else REC_RUBRIC, "kind": r["kind"], "context": r["context"],
                     "output": r["output"]},
            DraftVerdict if draft else RelevanceVerdict, run_id="eval-judge", agent_id="eval_judge",
            scenario_id=r["item_id"])
        spent += rec.cost_usd or 0
        rows.append({"item_id": r["item_id"], "agent": r["agent"], "judge_reason": verdict.reason,
                     "judge_rating_1_to_5": verdict.rating if draft else "",
                     "judge_relevant_yes_no": "" if draft else ("yes" if verdict.relevant else "no")})
        _write(out, JUDGE_COLUMNS, rows)  # save after each row
    _write(out, JUDGE_COLUMNS, rows)
    return out


def judge_as_ratings(results: Path) -> list[dict]:
    """The judge's answers in the rating-sheet shape that eval.metrics.compute reads."""
    batch = {r["item_id"]: r["batch"] for r in read_ratings(results / SAMPLE_FILE)}
    return [{"item_id": r["item_id"], "batch": batch.get(r["item_id"], ""), "agent": r["agent"],
             "rating_1_to_5": r["judge_rating_1_to_5"], "relevant_yes_no": r["judge_relevant_yes_no"]}
            for r in read_ratings(results / JUDGE_FILE)]


def summary(judge: list[dict]) -> dict:
    drafts = [int(x["judge_rating_1_to_5"]) for x in judge if x["agent"] == DRAFT and x.get("judge_rating_1_to_5")]
    recs = [x["judge_relevant_yes_no"] == "yes" for x in judge if x["agent"] == REC and x.get("judge_relevant_yes_no")]
    return {"drafts_4plus": wilson(sum(d >= 4 for d in drafts), len(drafts)),
            "drafts_by_rating": {k: drafts.count(k) for k in range(5, 0, -1)},
            "relevant": wilson(sum(recs), len(recs))}


def review_md(results: Path) -> str:
    a = summary(read_ratings(results / JUDGE_FILE))
    dist = ", ".join(f"{k}: {n}" for k, n in a["drafts_by_rating"].items())
    return "\n".join([
        "# LLM judge ratings", "",
        f"Fixed random sample (seed {SEED}) of the Agent 3 drafts and Agent 4 picks from batches A, B and C "
        "(M2 on), rated by an LLM judge (prompt `eval_judge/v1`). Values: share with 95% Wilson interval and "
        "number of items.", "",
        "| Metric | LLM judge | Target |", "| --- | --- | --- |",
        f"| Agent 3: drafts rated 4 of 5 or higher | {fmt(a['drafts_4plus'])} | ≥ 75% |",
        f"| Agent 4: recommendations relevant | {fmt(a['relevant'])} | ≥ 90% |", "",
        f"Agent 3 ratings (5 to 1): {dist}.", "",
        "Limitation: the design planned a human review; these ratings come from an LLM judge only, with no "
        "human rater. A rating by practising real estate agents is future work.", ""])

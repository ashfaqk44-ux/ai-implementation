# Thesis writing guide

For an assistant (or person) writing the thesis chapters from this repository. It says what to read, what the system is, which numbers to use, and what not to claim. Facts here come from the repo as of 3 December 2026. Where this guide and a source file disagree, the source file wins: `docs/design/design_v4.4.md` for the design, `eval/results/20261129T214604Z/` for the numbers.

## 1. Read in this order

1. `docs/design/design_v4.4.md`: the design (components C1 to C9, agents, modules, hard rules).
2. `README.md`: background, hard rules, architecture overview. Older than the design file; the design file wins.
3. `docs/decisions.md`: every decision with date and reason. The section **"Thesis text to update"** lists corrections to the earlier proposal text. Apply them.
4. `docs/design/evaluation_batches.md`: how the evaluation is set up.
5. `eval/results/20261129T214604Z/comparison.md`: the final results, batches side by side.
6. `eval/results/20261129T214604Z/<batch>/results.md`: per batch, with Agent 1 per field, Agent 2 score confusion, autonomy and hard rules.
7. `eval/results/20261129T214604Z/review.md`: LLM judge ratings for Agent 3 draft quality and Agent 4 relevance (see section 6).
8. `docs/api_findings.md`: what is verified and unverified about the Pixxi API.
9. `CHAT_HISTORY.md`: build history (useful for the implementation chapter; long).

The research questions and objectives are in the proposal document, which is not in this repo. Ask the author for it before writing the Discussion chapter.

## 2. Names (use exactly these)

- **Agents:** Agent 1 Qualification, Agent 2 Scoring and re-prioritisation, Agent 3 Re-engagement, Agent 4 Property recommendation.
- **Modules (not agents):** M1 Profile bootstrap, M2 Response prioritisation.
- **Components:** C1 Scheduler, C3 Webhook receiver, C4 Orchestrator (policy rules, supervisor LLM, commit check), C5 Middleware store, C6 Read tools, C7 LLM service, C8 Write client, C9 Observability. C2 (call and chat capture) is future work.
- Human sales staff are **real estate agents**. "Agent" alone means an AI agent.
- **Layer 1** = profile from portal data (M1). **Layer 2** = profile confirmed from human notes (Agent 1). Architecture levels are **tiers**.
- Say "LLM", not "GPT", in the text. The model used was OpenAI `gpt-4.1-mini`, temperature 0.

## 3. The system in one paragraph

A middleware next to the Pixxi CRM. Pixxi webhooks (new lead, new note, new listing) and a daily timer (C1) start runs. The C4 orchestrator applies policy rules in code and asks a supervisor LLM only when there is a real choice of agent. Each agent runs a bounded loop (at most 4 steps): perceive, reason (read more, propose, or abstain), code check, then act. Code computes facts (budgets, recency, tolerance bands, dormancy); the LLM interprets and explains. An agent never writes. It returns a proposal, C4 runs a commit check, and C8 writes only AI-tagged notes and reminders (POST). The system never updates or reassigns a lead, never contacts a client, and sends no personal data to the LLM. Every read, LLM call, decision, check, write, abstain and error is a C9 trace event. A run stops if tracing fails.

## 4. Chapter map (supervisor's structure, `docs/design/plan_to_5_dec.md`)

| Chapter | Main sources in the repo |
| --- | --- |
| Implementation | `design_v4.4.md`; `docs/decisions.md`; code: `src/orchestrator/`, `src/agents/loop.py` and the agent files, `src/modules/`, `src/observability/`, `src/pixxi/write_client.py`; diagrams `docs/design/architecture_v4.4_preview.png`, `sequence_v4.3.drawio`, `sequence_2_timer_v4.3.drawio`; dashboard `ui/` (screenshots) |
| Demonstration and experimental scenarios | `evaluation_batches.md`; `data/synthetic/batches.py` (seeds 101, 202, 303); `eval/harness.py`, `eval/metrics.py` (metric definitions in its docstring); `docs/design/evaluation_data_flow_v4.4_preview.png`; the results files |
| Discussion | Section 7 below, mapped to the proposal's research questions and objectives |
| Conclusion | Achievements, limitations (section 8), future work (C2 capture, real Pixxi account, rating by practising real estate agents, prompt iterations for M2, Agent 2 and Agent 3) |

## 5. Evaluation set-up (facts)

- Three synthetic batches, generated with fixed seeds: **A reference** (100 leads, seed 101), **B hot** (50, seed 202), **C quiet** (50, seed 303), plus **A without M2** as the baseline. Reference time 2026-11-30 10:00 Dubai.
- Expected answers (`ground_truth.json`) were written by the generator **before** any agent ran (decision E7).
- The harness replays each batch through the real receiver, orchestrator and agents against a mock Pixxi that mirrors the official API. No human input during a run.
- Every proportion has a 95 percent Wilson interval. Most n are small, so read the intervals, not only the point values.
- Run 1 of batch A (`eval/results/20261129T204429Z`) is the pre-fix run. It found an output-schema bug (decision row "First real run ... evidence-schema fix"). Run 2, `eval/results/20261129T214604Z`, is **the reported result**. Mention run 1 honestly as the run that found the bug.

## 6. Final numbers (run 2)

Copy exact values and intervals from `comparison.md`. Summary:

| Area | Result | Target |
| --- | --- | --- |
| Cost and scale | 1,524 LLM calls, about $0.97 for all four runs; 723 runs | under $5 |
| Autonomy | 100 percent of runs completed without human input, 0 errors | |
| Hard rules | **0 violations** in every batch (no PUT/DELETE, no untagged writes, no personal data in prompts, no protected attributes in scoring) | 0 |
| M1 | 100 percent of new leads got a Layer 1 note; all edge cases flagged | |
| Agent 1 | field precision 96 / 98 / 97 percent, recall 93 / 96 / 94 percent (A / B / C) | 80 percent: met |
| Agent 2 | score band correct 63 / 45 / 73 percent | |
| M2 | high-intent leads with 4 h or less: 0 percent (n = 4 / 4 / 2); median window 6 h with M2 vs 24 h without | 4 h: missed |
| Agent 3 | 100 percent recall and precision on dormant leads, 100 percent correct abstains | |
| Agent 4 forward | 100 percent within budget tolerance; 98 / 79 / 94 percent among expected matches; 79-94 percent overlap with Pixxi's own matching | 85 percent: met |
| Agent 4 reverse | precision 90 / 52 / 75 percent; recall 22.5 / 12.5 / 18.8 percent (original key); **post-hoc** recall 69.2 / 86.7 / 100 percent (n = 13 / 15 / 3) | |
| Rated quality (LLM judge, sample of 65) | Agent 3 drafts rated 4 of 5 or higher: 32.0 percent (17.2-51.6, n = 25); Agent 4 recommendations relevant: 80.0 percent (65.2-89.5, n = 40). Per batch in `comparison.md`, details in `review.md` | 75 / 90 percent: both missed |
| Cost of the LLM judge | 65 calls, $0.015 | |

Autonomy detail (from the C9 trace) is in each `results.md`: how often each agent chose an extra read, re-planned after a failed code check, or abstained with a reason. Use it as evidence that the agents decide, not just follow a script. Runs that code stopped before any LLM call ("precheck abstains") are reported separately, so they don't inflate the autonomy numbers.

## 7. Findings and how to word them

- **M2:** M2 cut the contact window for high-intent leads from 24 h to a median of 6 h (4 times faster) but missed the 4 h target. The cause is the prompt's rule that "urgent" means high intent **and** a fresh lead; the high-intent leads in the batches were weeks old. n = 10, so this is weak evidence either way. Present it as a finding: the rule and the target disagree.
- **Agent 2:** it over-scores. Medium leads were often scored high (A 11 of 31, B 16 of 25), and some low leads medium. It never scored a high lead lower. The error is on the safe side (no hot lead is buried), at the cost of a less selective "high" label. Batch B (hot leads) is the weakest at 45 percent.
- **Agent 4 reverse:** the original answer key used only budget and type. Agent 4 also checks area and bedrooms and abstained, giving those reasons, so the original recall is low. A second key, labelled **post-hoc** and added after the results, also requires area and bedrooms. Against it, recall is 69-100 percent. Report both, and say plainly that the second key was added after seeing the results.
- **Agent 3 draft quality (LLM judge):** only 32 percent of sampled drafts were rated 4 of 5 or higher (target 75 percent); most were rated 2 or 3 (ratings 4: 8, 3: 5, 2: 12). Agent 3 finds the right leads perfectly (100 percent recall and precision), but the judge found the wording weaker. The code checks guarantee safety (no invented amounts, no contact data), not persuasiveness. Report it as a finding; a better prompt is future work. Read the judge's reasons in `judge_ratings.csv` for examples.
- **Agent 4 relevance (LLM judge):** 80 percent relevant (target 90 percent), with 93 percent in batch A and 73 percent in batch B. Every pick is within budget by code, so the misses are about fit beyond price.
- **Agent 1** meets its target in all batches, including transcript-style notes (call summaries, pasted WhatsApp chats).
- **Safety:** zero hard-rule violations across all runs is a central result, because the design enforces rules in code (C4 commit check, C8 allowlist), not in prompts.
- **Pixxi offers `PUT /lead/update`;** not using it is a **design choice** (human oversight, PDPL, reassignment risk, cleared fields), not an API limit. See decisions.md.

## 8. Do not claim

- No real Pixxi account was used. Everything ran against a mock that mirrors the official API spec. Behaviours not yet verified are listed in `docs/api_findings.md`.
- All data is synthetic. No real clients.
- One model (gpt-4.1-mini), one run per batch (no repeat runs, E3 cut).
- No human rating was done. Draft quality and recommendation relevance were rated by an LLM judge (gpt-4.1-mini, prompt `eval_judge/v1`) on a fixed random sample of 65 items. Say so plainly, and state the missing human rating as a limitation. An LLM judging LLM output may share its blind spots, and the judge has not been checked against people.
- Do not present the post-hoc metric as the main result, and do not say the ground truth was corrected.
- The system does not contact clients and does not capture calls or chats (C2 is future work). The dashboard's "Log the call or chat" box is a mock-only helper.
- Small n on M2 and reverse matching: no strong claims.
- Never say the agents "act autonomously in the CRM". They propose, code checks, and only tagged notes and reminders are written.

## 9. Reproduce (for an appendix)

```
uv sync
uv run pytest                                          # offline tests, fake LLM
uv run python -m data.synthetic.generate_seed --all-batches
uv run python -m eval.run run --all --with-baseline --max-cost 3.0   # real LLM (costs ~ $1)
uv run python -m eval.run report --results eval/results/<run>        # recompute, no LLM
uv run python -m eval.run sample --results eval/results/<run>        # sample for the LLM judge
uv run python -m eval.run judge  --results eval/results/<run>        # LLM judge (small cost)
```

The dashboard (`scripts/dev_up.ps1`, then http://localhost:8501) shows runs, traces and the agent loop. Use it for screenshots in the Demonstration chapter.

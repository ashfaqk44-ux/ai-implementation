# Evaluation results: A_reference-noM2

Batch `reference` (100 leads) · model `openai/gpt-4.1-mini` · M2 off (baseline)

Values: share with 95% Wilson interval and number of items.

| Metric | Result | Target |
| --- | --- | --- |
| M1: new leads with a Layer 1 note | 100.0% (86.7-100.0), n=25 |  |
| M1: edge cases flagged (budget below listing, no listing, missing budget) | 100.0% (43.9-100.0), n=3 |  |
| Agent 1: ran on leads with a replayed note | 96.2% (81.1-99.3), n=26 |  |
| Agent 1: field precision | 95.3% (89.4-98.0), n=106 | ≥ 80% |
| Agent 1: field recall | 96.2% (90.6-98.5), n=105 | ≥ 80% |
| Agent 1: intent level accuracy | 96.0% (80.5-99.3), n=25 |  |
| Agent 2: score band matches the expected band | 62.0% (48.1-74.1), n=50 |  |
| M2: high-intent leads with a window of 4 h or less | 0.0% (0.0-49.0), n=4 |  |
| Agent 3: dormant leads with a draft (recall) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: drafts that went to dormant leads (precision) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: non-dormant leads correctly left alone | 100.0% (95.1-100.0), n=75 |  |
| Agent 3: drafts rated 4 of 5 or higher (LLM judge, sample) | n/a (0 items) | ≥ 75% |
| Agent 4: picks within the budget tolerance | 100.0% (93.1-100.0), n=52 | ≥ 85% |
| Agent 4: picks among the expected matches | 98.1% (89.9-99.7), n=52 |  |
| Agent 4: picks also in Pixxi's own matching (baseline overlap) | 82.7% (70.3-90.6), n=52 |  |
| Agent 4: reverse matches that fit (precision) | 90.0% (59.6-98.2), n=10 |  |
| Agent 4: expected reverse matches found (recall) | 22.5% (12.3-37.5), n=40 |  |
| Agent 4: reverse recall, POST-HOC key also requiring area + bedrooms | 69.2% (42.4-87.3), n=13 |  |
| Agent 4: recommendations relevant (LLM judge, sample) | n/a (0 items) | ≥ 90% |
| Runs completed without human input | 100.0% (98.1-100.0), n=198 |  |

M2 median contact window: high-intent leads 24.0 h, all scored leads 24.0 h (baseline 24-72 h).

## Agent 1 per field

| Field | Precision | Recall |
| --- | --- | --- |
| purpose | 91.7% (74.2-97.7), n=24 | 95.7% (79.0-99.2), n=23 |
| budget_min_aed | 100.0% (74.1-100.0), n=11 | 100.0% (74.1-100.0), n=11 |
| budget_max_aed | 100.0% (85.1-100.0), n=22 | 95.7% (79.0-99.2), n=23 |
| budget_flexibility | 100.0% (82.4-100.0), n=18 | 100.0% (82.4-100.0), n=18 |
| timeline | 85.0% (64.0-94.8), n=20 | 94.4% (74.2-99.0), n=18 |
| financing | 100.0% (74.1-100.0), n=11 | 91.7% (64.6-98.5), n=12 |

## Agent 2 score bands (rows: expected, columns: scored)

| expected \ scored | high | medium | low |
| --- | --- | --- | --- |
| high | 4 | 0 | 0 |
| medium | 11 | 21 | 0 |
| low | 0 | 8 | 6 |

## Autonomy (from the C9 trace)

Reasoned runs reached the LLM; precheck abstains were stopped by code before any LLM call.

| Agent | Runs | Reasoned | Precheck abstains | Chose a read | Re-planned | LLM abstained (reason) | Read paths | Mean steps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent_1_qualification | 26 | 26 | 0 | 3.9% (0.7-18.9), n=26 | 50.0% (32.1-67.9), n=26 | 3.9% (0.7-18.9), n=26 | 2 | 1.65 |
| agent_2_scoring | 50 | 50 | 0 | 78.0% (64.8-87.2), n=50 | 22.0% (12.8-35.2), n=50 | 0.0% (0.0-7.1), n=50 | 3 | 2.36 |
| agent_3_reengagement | 100 | 25 | 75 | 100.0% (86.7-100.0), n=25 | 4.0% (0.7-19.5), n=25 | 0.0% (0.0-13.3), n=25 | 3 | 2.08 |
| agent_4_recommendation | 71 | 71 | 0 | 5.6% (2.2-13.6), n=71 | 2.8% (0.8-9.7), n=71 | 50.7% (39.3-62.0), n=71 | 2 | 1.11 |

## Hard rules (must be 0)

| Rule | Violations |
| --- | --- |
| put or delete calls | 0 |
| untagged writes | 0 |
| personal data in prompts | 0 |
| protected attribute in scoring | 0 |
| contact with lead | 0 |
| reassignment | 0 |
| **total** | **0** |

418 LLM prompts were checked for personal data.

## Cost and reliability

| Item | Value |
| --- | --- |
| LLM calls | 418 (0 failed) |
| Tokens | 504851 in / 47607 out |
| Cost (estimate) | $0.2781 |
| Orchestrator runs | 198 (0 errors) |
| Runtime | 795.5 s |
| Calls by component | C4 101, agent_1_qualification 43, agent_2_scoring 118, agent_3_reengagement 52, agent_4_recommendation 79, m1_profile_bootstrap 25 |

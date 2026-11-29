# Evaluation results: A_reference

Batch `reference` (100 leads) · model `openai/gpt-4.1-mini` · M2 on

Values: share with 95% Wilson interval and number of items.

| Metric | Result | Target |
| --- | --- | --- |
| M1: new leads with a Layer 1 note | 100.0% (86.7-100.0), n=25 |  |
| M1: edge cases flagged (budget below listing, no listing, missing budget) | 100.0% (43.9-100.0), n=3 |  |
| Agent 1: ran on leads with a replayed note | 69.2% (50.0-83.5), n=26 |  |
| Agent 1: field precision | 96.3% (89.7-98.7), n=81 | ≥ 80% |
| Agent 1: field recall | 74.3% (65.2-81.7), n=105 | ≥ 80% |
| Agent 1: intent level accuracy | 94.4% (74.2-99.0), n=18 |  |
| Agent 2: score band matches the expected band | 67.4% (52.5-79.5), n=43 |  |
| M2: high-intent leads with a window of 4 h or less | 0.0% (0.0-49.0), n=4 |  |
| Agent 3: dormant leads with a draft (recall) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: drafts that went to dormant leads (precision) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: non-dormant leads correctly left alone | 100.0% (95.1-100.0), n=75 |  |
| Agent 3: drafts rated 4 of 5 or higher (human) | n/a (0 items) | ≥ 75% |
| Agent 4: picks within the budget tolerance | 100.0% (90.4-100.0), n=36 | ≥ 85% |
| Agent 4: picks among the expected matches | 97.2% (85.8-99.5), n=36 |  |
| Agent 4: picks also in Pixxi's own matching (baseline overlap) | 75.0% (58.9-86.2), n=36 |  |
| Agent 4: reverse matches that fit (precision) | 90.0% (59.6-98.2), n=10 |  |
| Agent 4: expected reverse matches found (recall) | 22.5% (12.3-37.5), n=40 |  |
| Agent 4: recommendations relevant (human) | n/a (0 items) | ≥ 90% |
| Runs completed without human input | 100.0% (98.2-100.0), n=205 |  |

M2 median contact window: high-intent leads 6.0 h, all scored leads 6 h (baseline 24-72 h).

## Agent 1 per field

| Field | Precision | Recall |
| --- | --- | --- |
| purpose | 100.0% (80.6-100.0), n=16 | 69.6% (49.1-84.4), n=23 |
| budget_min_aed | 100.0% (72.2-100.0), n=10 | 90.9% (62.3-98.4), n=11 |
| budget_max_aed | 100.0% (81.6-100.0), n=17 | 73.9% (53.5-87.5), n=23 |
| budget_flexibility | 100.0% (78.5-100.0), n=14 | 77.8% (54.8-91.0), n=18 |
| timeline | 80.0% (54.8-93.0), n=15 | 66.7% (43.8-83.7), n=18 |
| financing | 100.0% (70.1-100.0), n=9 | 75.0% (46.8-91.1), n=12 |

## Agent 2 score bands (rows: expected, columns: scored)

| expected \ scored | high | medium | low |
| --- | --- | --- | --- |
| high | 4 | 0 | 0 |
| medium | 10 | 21 | 0 |
| low | 0 | 4 | 4 |

## Autonomy (from the C9 trace)

Reasoned runs reached the LLM; precheck abstains were stopped by code before any LLM call.

| Agent | Runs | Reasoned | Precheck abstains | Chose a read | Re-planned | LLM abstained (reason) | Read paths | Mean steps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent_1_qualification | 26 | 26 | 0 | 3.9% (0.7-18.9), n=26 | 42.3% (25.5-61.1), n=26 | 30.8% (16.5-50.0), n=26 | 3 | 1.73 |
| agent_2_scoring | 43 | 43 | 0 | 74.4% (59.8-85.1), n=43 | 23.3% (13.2-37.7), n=43 | 0.0% (0.0-8.2), n=43 | 3 | 2.23 |
| agent_3_reengagement | 100 | 25 | 75 | 100.0% (86.7-100.0), n=25 | 4.0% (0.7-19.5), n=25 | 0.0% (0.0-13.3), n=25 | 3 | 2.08 |
| agent_4_recommendation | 64 | 64 | 0 | 6.2% (2.5-15.0), n=64 | 1.6% (0.3-8.3), n=64 | 56.2% (44.1-67.7), n=64 | 2 | 1.08 |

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

448 LLM prompts were checked for personal data.

## Cost and reliability

| Item | Value |
| --- | --- |
| LLM calls | 448 (12 failed) |
| Tokens | 501524 in / 50016 out |
| Cost (estimate) | $0.2806 |
| Orchestrator runs | 205 (0 errors) |
| Runtime | 839.4 s |
| Calls by component | C4 87, agent_1_qualification 51, agent_2_scoring 96, agent_3_reengagement 52, agent_4_recommendation 69, m1_profile_bootstrap 25, m2_prioritisation 68 |

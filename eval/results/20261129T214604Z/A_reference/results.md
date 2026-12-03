# Evaluation results: A_reference

Batch `reference` (100 leads) · model `openai/gpt-4.1-mini` · M2 on

Values: share with 95% Wilson interval and number of items.

| Metric | Result | Target |
| --- | --- | --- |
| M1: new leads with a Layer 1 note | 100.0% (86.7-100.0), n=25 |  |
| M1: edge cases flagged (budget below listing, no listing, missing budget) | 100.0% (43.9-100.0), n=3 |  |
| Agent 1: ran on leads with a replayed note | 92.3% (75.9-97.9), n=26 |  |
| Agent 1: field precision | 96.1% (90.3-98.5), n=102 | ≥ 80% |
| Agent 1: field recall | 93.3% (86.9-96.7), n=105 | ≥ 80% |
| Agent 1: intent level accuracy | 95.8% (79.8-99.3), n=24 |  |
| Agent 2: score band matches the expected band | 63.3% (49.3-75.3), n=49 |  |
| M2: high-intent leads with a window of 4 h or less | 0.0% (0.0-49.0), n=4 |  |
| Agent 3: dormant leads with a draft (recall) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: drafts that went to dormant leads (precision) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: non-dormant leads correctly left alone | 100.0% (95.1-100.0), n=75 |  |
| Agent 3: drafts rated 4 of 5 or higher (LLM judge, sample) | 44.4% (18.9-73.3), n=9 | ≥ 75% |
| Agent 4: picks within the budget tolerance | 100.0% (93.2-100.0), n=53 | ≥ 85% |
| Agent 4: picks among the expected matches | 98.1% (90.1-99.7), n=53 |  |
| Agent 4: picks also in Pixxi's own matching (baseline overlap) | 79.2% (66.5-88.0), n=53 |  |
| Agent 4: reverse matches that fit (precision) | 90.0% (59.6-98.2), n=10 |  |
| Agent 4: expected reverse matches found (recall) | 22.5% (12.3-37.5), n=40 |  |
| Agent 4: reverse recall, POST-HOC key also requiring area + bedrooms | 69.2% (42.4-87.3), n=13 |  |
| Agent 4: recommendations relevant (LLM judge, sample) | 93.3% (70.2-98.8), n=15 | ≥ 90% |
| Runs completed without human input | 100.0% (98.1-100.0), n=199 |  |

M2 median contact window: high-intent leads 6.0 h, all scored leads 6 h (baseline 24-72 h).

## Agent 1 per field

| Field | Precision | Recall |
| --- | --- | --- |
| purpose | 95.5% (78.2-99.2), n=22 | 91.3% (73.2-97.6), n=23 |
| budget_min_aed | 100.0% (74.1-100.0), n=11 | 100.0% (74.1-100.0), n=11 |
| budget_max_aed | 100.0% (85.1-100.0), n=22 | 95.7% (79.0-99.2), n=23 |
| budget_flexibility | 100.0% (81.6-100.0), n=17 | 94.4% (74.2-99.0), n=18 |
| timeline | 84.2% (62.4-94.5), n=19 | 88.9% (67.2-96.9), n=18 |
| financing | 100.0% (74.1-100.0), n=11 | 91.7% (64.6-98.5), n=12 |

## Agent 2 score bands (rows: expected, columns: scored)

| expected \ scored | high | medium | low |
| --- | --- | --- | --- |
| high | 4 | 0 | 0 |
| medium | 11 | 20 | 0 |
| low | 0 | 7 | 7 |

## Autonomy (from the C9 trace)

Reasoned runs reached the LLM; precheck abstains were stopped by code before any LLM call.

| Agent | Runs | Reasoned | Precheck abstains | Chose a read | Re-planned | LLM abstained (reason) | Read paths | Mean steps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent_1_qualification | 26 | 26 | 0 | 3.9% (0.7-18.9), n=26 | 46.2% (28.8-64.5), n=26 | 7.7% (2.1-24.1), n=26 | 2 | 1.69 |
| agent_2_scoring | 49 | 49 | 0 | 67.3% (53.4-78.8), n=49 | 22.4% (13.0-35.9), n=49 | 0.0% (0.0-7.3), n=49 | 3 | 2.2 |
| agent_3_reengagement | 100 | 25 | 75 | 100.0% (86.7-100.0), n=25 | 0.0% (0.0-13.3), n=25 | 0.0% (0.0-13.3), n=25 | 3 | 2.04 |
| agent_4_recommendation | 70 | 70 | 0 | 5.7% (2.2-13.8), n=70 | 1.4% (0.2-7.7), n=70 | 51.4% (40.0-62.7), n=70 | 2 | 1.1 |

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

478 LLM prompts were checked for personal data.

## Cost and reliability

| Item | Value |
| --- | --- |
| LLM calls | 478 (0 failed) |
| Tokens | 533114 in / 53929 out |
| Cost (estimate) | $0.2995 |
| Orchestrator runs | 199 (0 errors) |
| Runtime | 904.6 s |
| Calls by component | C4 99, agent_1_qualification 44, agent_2_scoring 108, agent_3_reengagement 51, agent_4_recommendation 77, m1_profile_bootstrap 25, m2_prioritisation 74 |

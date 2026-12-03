# Evaluation results: B_hot

Batch `hot` (50 leads) · model `openai/gpt-4.1-mini` · M2 on

Values: share with 95% Wilson interval and number of items.

| Metric | Result | Target |
| --- | --- | --- |
| M1: new leads with a Layer 1 note | 100.0% (83.9-100.0), n=20 |  |
| M1: edge cases flagged (budget below listing, no listing, missing budget) | 100.0% (34.2-100.0), n=2 |  |
| Agent 1: ran on leads with a replayed note | 94.7% (75.4-99.1), n=19 |  |
| Agent 1: field precision | 97.5% (91.3-99.3), n=80 | ≥ 80% |
| Agent 1: field recall | 96.3% (89.7-98.7), n=81 | ≥ 80% |
| Agent 1: intent level accuracy | 77.8% (54.8-91.0), n=18 |  |
| Agent 2: score band matches the expected band | 44.7% (30.1-60.3), n=38 |  |
| M2: high-intent leads with a window of 4 h or less | 0.0% (0.0-49.0), n=4 |  |
| Agent 3: dormant leads with a draft (recall) | 100.0% (56.5-100.0), n=5 |  |
| Agent 3: drafts that went to dormant leads (precision) | 100.0% (56.5-100.0), n=5 |  |
| Agent 3: non-dormant leads correctly left alone | 100.0% (92.1-100.0), n=45 |  |
| Agent 3: drafts rated 4 of 5 or higher (LLM judge, sample) | 33.3% (6.2-79.2), n=3 | ≥ 75% |
| Agent 4: picks within the budget tolerance | 100.0% (92.4-100.0), n=47 | ≥ 85% |
| Agent 4: picks among the expected matches | 78.7% (65.1-88.0), n=47 |  |
| Agent 4: picks also in Pixxi's own matching (baseline overlap) | 91.5% (80.1-96.6), n=47 |  |
| Agent 4: reverse matches that fit (precision) | 52.4% (32.4-71.7), n=21 |  |
| Agent 4: expected reverse matches found (recall) | 12.5% (7.4-20.2), n=104 |  |
| Agent 4: reverse recall, POST-HOC key also requiring area + bedrooms | 86.7% (62.1-96.3), n=15 |  |
| Agent 4: recommendations relevant (LLM judge, sample) | 72.7% (51.8-86.9), n=22 | ≥ 90% |
| Runs completed without human input | 100.0% (98.5-100.0), n=245 |  |

M2 median contact window: high-intent leads 6.0 h, all scored leads 6.0 h (baseline 24-72 h).

## Agent 1 per field

| Field | Precision | Recall |
| --- | --- | --- |
| purpose | 87.5% (64.0-96.5), n=16 | 100.0% (78.5-100.0), n=14 |
| budget_min_aed | 100.0% (67.6-100.0), n=8 | 100.0% (67.6-100.0), n=8 |
| budget_max_aed | 100.0% (79.6-100.0), n=15 | 100.0% (79.6-100.0), n=15 |
| budget_flexibility | 100.0% (75.8-100.0), n=12 | 92.3% (66.7-98.6), n=13 |
| timeline | 100.0% (79.6-100.0), n=15 | 93.8% (71.7-98.9), n=16 |
| financing | 100.0% (78.5-100.0), n=14 | 93.3% (70.2-98.8), n=15 |

## Agent 2 score bands (rows: expected, columns: scored)

| expected \ scored | high | medium | low |
| --- | --- | --- | --- |
| high | 4 | 0 | 0 |
| medium | 16 | 9 | 0 |
| low | 0 | 5 | 4 |

## Autonomy (from the C9 trace)

Reasoned runs reached the LLM; precheck abstains were stopped by code before any LLM call.

| Agent | Runs | Reasoned | Precheck abstains | Chose a read | Re-planned | LLM abstained (reason) | Read paths | Mean steps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent_1_qualification | 19 | 19 | 0 | 5.3% (0.9-24.6), n=19 | 47.4% (27.3-68.3), n=19 | 5.3% (0.9-24.6), n=19 | 2 | 1.79 |
| agent_2_scoring | 38 | 38 | 0 | 73.7% (58.0-85.0), n=38 | 23.7% (13.0-39.2), n=38 | 0.0% (0.0-9.2), n=38 | 3 | 2.29 |
| agent_3_reengagement | 50 | 5 | 45 | 100.0% (56.5-100.0), n=5 | 0.0% (0.0-43.5), n=5 | 0.0% (0.0-43.5), n=5 | 2 | 2.0 |
| agent_4_recommendation | 173 | 173 | 0 | 5.2% (2.8-9.6), n=173 | 0.6% (0.1-3.2), n=173 | 72.8% (65.8-78.9), n=173 | 2 | 1.06 |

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

452 LLM prompts were checked for personal data.

## Cost and reliability

| Item | Value |
| --- | --- |
| LLM calls | 452 (0 failed) |
| Tokens | 534998 in / 46854 out |
| Cost (estimate) | $0.2890 |
| Orchestrator runs | 245 (0 errors) |
| Runtime | 826.4 s |
| Calls by component | C4 75, agent_1_qualification 34, agent_2_scoring 87, agent_3_reengagement 10, agent_4_recommendation 183, m1_profile_bootstrap 20, m2_prioritisation 43 |

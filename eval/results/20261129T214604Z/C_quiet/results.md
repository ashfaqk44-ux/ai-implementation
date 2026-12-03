# Evaluation results: C_quiet

Batch `quiet` (50 leads) · model `openai/gpt-4.1-mini` · M2 on

Values: share with 95% Wilson interval and number of items.

| Metric | Result | Target |
| --- | --- | --- |
| M1: new leads with a Layer 1 note | 100.0% (56.5-100.0), n=5 |  |
| M1: edge cases flagged (budget below listing, no listing, missing budget) | 100.0% (34.2-100.0), n=2 |  |
| Agent 1: ran on leads with a replayed note | 85.7% (48.7-97.4), n=7 |  |
| Agent 1: field precision | 96.7% (83.3-99.4), n=30 | ≥ 80% |
| Agent 1: field recall | 93.5% (79.3-98.2), n=31 | ≥ 80% |
| Agent 1: intent level accuracy | 83.3% (43.6-97.0), n=6 |  |
| Agent 2: score band matches the expected band | 72.7% (43.4-90.2), n=11 |  |
| M2: high-intent leads with a window of 4 h or less | 0.0% (0.0-65.8), n=2 |  |
| Agent 3: dormant leads with a draft (recall) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: drafts that went to dormant leads (precision) | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: non-dormant leads correctly left alone | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: drafts rated 4 of 5 or higher (LLM judge, sample) | 23.1% (8.2-50.3), n=13 | ≥ 75% |
| Agent 4: picks within the budget tolerance | 100.0% (81.6-100.0), n=17 | ≥ 85% |
| Agent 4: picks among the expected matches | 94.1% (73.0-99.0), n=17 |  |
| Agent 4: picks also in Pixxi's own matching (baseline overlap) | 94.1% (73.0-99.0), n=17 |  |
| Agent 4: reverse matches that fit (precision) | 75.0% (30.1-95.4), n=4 |  |
| Agent 4: expected reverse matches found (recall) | 18.8% (6.6-43.0), n=16 |  |
| Agent 4: reverse recall, POST-HOC key also requiring area + bedrooms | 100.0% (43.9-100.0), n=3 |  |
| Agent 4: recommendations relevant (LLM judge, sample) | 66.7% (20.8-93.8), n=3 | ≥ 90% |
| Runs completed without human input | 100.0% (95.5-100.0), n=81 |  |

M2 median contact window: high-intent leads 6.0 h, all scored leads 6 h (baseline 24-72 h).

## Agent 1 per field

| Field | Precision | Recall |
| --- | --- | --- |
| purpose | 100.0% (61.0-100.0), n=6 | 100.0% (61.0-100.0), n=6 |
| budget_min_aed | 100.0% (43.9-100.0), n=3 | 100.0% (43.9-100.0), n=3 |
| budget_max_aed | 100.0% (61.0-100.0), n=6 | 100.0% (61.0-100.0), n=6 |
| budget_flexibility | 100.0% (61.0-100.0), n=6 | 85.7% (48.7-97.4), n=7 |
| timeline | 75.0% (30.1-95.4), n=4 | 100.0% (43.9-100.0), n=3 |
| financing | 100.0% (56.5-100.0), n=5 | 83.3% (43.6-97.0), n=6 |

## Agent 2 score bands (rows: expected, columns: scored)

| expected \ scored | high | medium | low |
| --- | --- | --- | --- |
| high | 2 | 0 | 0 |
| medium | 1 | 3 | 1 |
| low | 0 | 1 | 3 |

## Autonomy (from the C9 trace)

Reasoned runs reached the LLM; precheck abstains were stopped by code before any LLM call.

| Agent | Runs | Reasoned | Precheck abstains | Chose a read | Re-planned | LLM abstained (reason) | Read paths | Mean steps |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent_1_qualification | 7 | 7 | 0 | 14.3% (2.6-51.3), n=7 | 28.6% (8.2-64.1), n=7 | 14.3% (2.6-51.3), n=7 | 2 | 1.57 |
| agent_2_scoring | 11 | 11 | 0 | 72.7% (43.4-90.2), n=11 | 0.0% (0.0-25.9), n=11 | 0.0% (0.0-25.9), n=11 | 3 | 2.09 |
| agent_3_reengagement | 50 | 25 | 25 | 100.0% (86.7-100.0), n=25 | 0.0% (0.0-13.3), n=25 | 0.0% (0.0-13.3), n=25 | 2 | 2.0 |
| agent_4_recommendation | 24 | 24 | 0 | 12.5% (4.3-31.0), n=24 | 0.0% (0.0-13.8), n=24 | 58.3% (38.8-75.5), n=24 | 2 | 1.12 |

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

176 LLM prompts were checked for personal data.

## Cost and reliability

| Item | Value |
| --- | --- |
| LLM calls | 176 (0 failed) |
| Tokens | 193232 in / 17998 out |
| Cost (estimate) | $0.1061 |
| Orchestrator runs | 81 (0 errors) |
| Runtime | 308.2 s |
| Calls by component | C4 24, agent_1_qualification 11, agent_2_scoring 23, agent_3_reengagement 50, agent_4_recommendation 27, m1_profile_bootstrap 5, m2_prioritisation 36 |

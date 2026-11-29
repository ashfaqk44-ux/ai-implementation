# Evaluation: batches compared

Each cell: share with 95% Wilson interval and number of items. A difference between batches is meaningful when the intervals do not overlap.

| Metric | A_reference | Target |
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
| Hard-rule violations | 0 | 0 |
| LLM calls / cost | 448 / $0.2806 | |

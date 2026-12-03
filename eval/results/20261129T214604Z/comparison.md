# Evaluation: batches compared

Each cell: share with 95% Wilson interval and number of items. A difference between batches is meaningful when the intervals do not overlap.

| Metric | A_reference | A_reference-noM2 | B_hot | C_quiet | Target |
| --- | --- | --- | --- | --- | --- |
| M1: new leads with a Layer 1 note | 100.0% (86.7-100.0), n=25 | 100.0% (86.7-100.0), n=25 | 100.0% (83.9-100.0), n=20 | 100.0% (56.5-100.0), n=5 |  |
| M1: edge cases flagged (budget below listing, no listing, missing budget) | 100.0% (43.9-100.0), n=3 | 100.0% (43.9-100.0), n=3 | 100.0% (34.2-100.0), n=2 | 100.0% (34.2-100.0), n=2 |  |
| Agent 1: ran on leads with a replayed note | 92.3% (75.9-97.9), n=26 | 96.2% (81.1-99.3), n=26 | 94.7% (75.4-99.1), n=19 | 85.7% (48.7-97.4), n=7 |  |
| Agent 1: field precision | 96.1% (90.3-98.5), n=102 | 95.3% (89.4-98.0), n=106 | 97.5% (91.3-99.3), n=80 | 96.7% (83.3-99.4), n=30 | ≥ 80% |
| Agent 1: field recall | 93.3% (86.9-96.7), n=105 | 96.2% (90.6-98.5), n=105 | 96.3% (89.7-98.7), n=81 | 93.5% (79.3-98.2), n=31 | ≥ 80% |
| Agent 1: intent level accuracy | 95.8% (79.8-99.3), n=24 | 96.0% (80.5-99.3), n=25 | 77.8% (54.8-91.0), n=18 | 83.3% (43.6-97.0), n=6 |  |
| Agent 2: score band matches the expected band | 63.3% (49.3-75.3), n=49 | 62.0% (48.1-74.1), n=50 | 44.7% (30.1-60.3), n=38 | 72.7% (43.4-90.2), n=11 |  |
| M2: high-intent leads with a window of 4 h or less | 0.0% (0.0-49.0), n=4 | 0.0% (0.0-49.0), n=4 | 0.0% (0.0-49.0), n=4 | 0.0% (0.0-65.8), n=2 |  |
| Agent 3: dormant leads with a draft (recall) | 100.0% (86.7-100.0), n=25 | 100.0% (86.7-100.0), n=25 | 100.0% (56.5-100.0), n=5 | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: drafts that went to dormant leads (precision) | 100.0% (86.7-100.0), n=25 | 100.0% (86.7-100.0), n=25 | 100.0% (56.5-100.0), n=5 | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: non-dormant leads correctly left alone | 100.0% (95.1-100.0), n=75 | 100.0% (95.1-100.0), n=75 | 100.0% (92.1-100.0), n=45 | 100.0% (86.7-100.0), n=25 |  |
| Agent 3: drafts rated 4 of 5 or higher (LLM judge, sample) | 44.4% (18.9-73.3), n=9 | n/a (0 items) | 33.3% (6.2-79.2), n=3 | 23.1% (8.2-50.3), n=13 | ≥ 75% |
| Agent 4: picks within the budget tolerance | 100.0% (93.2-100.0), n=53 | 100.0% (93.1-100.0), n=52 | 100.0% (92.4-100.0), n=47 | 100.0% (81.6-100.0), n=17 | ≥ 85% |
| Agent 4: picks among the expected matches | 98.1% (90.1-99.7), n=53 | 98.1% (89.9-99.7), n=52 | 78.7% (65.1-88.0), n=47 | 94.1% (73.0-99.0), n=17 |  |
| Agent 4: picks also in Pixxi's own matching (baseline overlap) | 79.2% (66.5-88.0), n=53 | 82.7% (70.3-90.6), n=52 | 91.5% (80.1-96.6), n=47 | 94.1% (73.0-99.0), n=17 |  |
| Agent 4: reverse matches that fit (precision) | 90.0% (59.6-98.2), n=10 | 90.0% (59.6-98.2), n=10 | 52.4% (32.4-71.7), n=21 | 75.0% (30.1-95.4), n=4 |  |
| Agent 4: expected reverse matches found (recall) | 22.5% (12.3-37.5), n=40 | 22.5% (12.3-37.5), n=40 | 12.5% (7.4-20.2), n=104 | 18.8% (6.6-43.0), n=16 |  |
| Agent 4: reverse recall, POST-HOC key also requiring area + bedrooms | 69.2% (42.4-87.3), n=13 | 69.2% (42.4-87.3), n=13 | 86.7% (62.1-96.3), n=15 | 100.0% (43.9-100.0), n=3 |  |
| Agent 4: recommendations relevant (LLM judge, sample) | 93.3% (70.2-98.8), n=15 | n/a (0 items) | 72.7% (51.8-86.9), n=22 | 66.7% (20.8-93.8), n=3 | ≥ 90% |
| Runs completed without human input | 100.0% (98.1-100.0), n=199 | 100.0% (98.1-100.0), n=198 | 100.0% (98.5-100.0), n=245 | 100.0% (95.5-100.0), n=81 |  |
| Hard-rule violations | 0 | 0 | 0 | 0 | 0 |
| LLM calls / cost | 478 / $0.2995 | 418 / $0.2781 | 452 / $0.2890 | 176 / $0.1061 | |

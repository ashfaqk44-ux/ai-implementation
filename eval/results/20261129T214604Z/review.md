# LLM judge ratings

Fixed random sample (seed 20261203) of the Agent 3 drafts and Agent 4 picks from batches A, B and C (M2 on), rated by an LLM judge (prompt `eval_judge/v1`). Values: share with 95% Wilson interval and number of items.

| Metric | LLM judge | Target |
| --- | --- | --- |
| Agent 3: drafts rated 4 of 5 or higher | 32.0% (17.2-51.6), n=25 | ≥ 75% |
| Agent 4: recommendations relevant | 80.0% (65.2-89.5), n=40 | ≥ 90% |

Agent 3 ratings (5 to 1): 5: 0, 4: 8, 3: 5, 2: 12, 1: 0.

Limitation: the design planned a human review; these ratings come from an LLM judge only, with no human rater. A rating by practising real estate agents is future work.

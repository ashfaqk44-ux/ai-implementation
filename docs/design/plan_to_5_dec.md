# Plan to submission (29 November to 5 December 2026)

Six days. The supervisor said the prototype, report and all deliverables must be done in this time. Build and writing run in parallel: code in the morning, writing in the evening.

| Day | Build | Write |
| --- | --- | --- |
| Sun 29 Nov | Gap 1 renames, gap 14 docs in place, gap 2 C9 skeleton (tracer, table, traced wrappers) | Chapter outline using the supervisor's structure |
| Mon 30 Nov | Gap 3 supervisor, gap 4 loop base, gap 7 M2, gap 5 Agent 1 | Implementation chapter, architecture and components |
| Tue 1 Dec | Gap 6 Agent 2, gap 8 Agent 3, gap 9 Agent 4, gap 10 timer | Implementation chapter, agents and observability |
| Wed 2 Dec | Gap 11 three batches, gap 12 harness, run batch A | Demonstration chapter, scenarios and set-up |
| Thu 3 Dec | Run batches B and C, metrics, autonomy checks from traces, gap 13 Trace page | Evaluation results chapter |
| Fri 4 Dec | Freeze code. Fix only blockers. Tag the repo | Discussion, conclusion, presentation slides, full read-through |
| Sat 5 Dec | Submit | |

## Chapter structure (supervisor)

1. Implementation (own chapter, no citations needed).
2. System demonstration and experimental scenarios (the evaluation, one or two chapters).
3. Discussion: how each objective and research question was met.
4. Conclusion: overall achievement and future work.

## Cut list

If time runs short, cut in this order. Never cut the items under "Keep".

1. E3 repeat runs and E5 second rater (state one rater as a limitation).
2. Trace page in the dashboard (use the JSON export instead).
3. Agent 4 loop depth (one pass, still logged).
4. Loop depth for Agents 1 to 3 (limit 2 steps instead of 4).
5. Batches B and C reduced to 30 leads each.
6. Timer scheduling (keep a manual "run now").

Keep:
- C9 traces on every action.
- Four agents running end to end through the supervisor.
- Three batches with expected answers written first.
- The hard-rule checks (zero violations reported).
- The autonomy evidence from traces.

## Daily check

At the end of each day: tests pass, a short note of what changed goes into `docs/decisions.md`, and the day's output is committed on the working branch. If a day slips by more than half a day, apply the next cut from the list the same evening, not later.

## Presentation

Passing mark is about 60 to 70 percent. The panel is online with several people and the supervisor attends. He will email a sample structure. Prepare a live demo of one run with its trace, and a recorded backup of the same run.

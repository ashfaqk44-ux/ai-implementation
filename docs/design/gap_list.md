# Gap list: repo today versus design v4.4

The repo (4 commits, last 9 Nov) has step 1 to 5 done: mock, read tools, write client, note format, LLM service, Agent 1 (old intake), fixed-route orchestrator, dashboard. Items below are in build order. Do them in this order.

| # | Gap | What to do | Where | Size |
| --- | --- | --- | --- | --- |
| 1 | Module and agent names are old | Rename response prioritisation to M2. Old Agent 1 (intake) becomes module M1. Agents renumbered 1 to 4 (qualification, scoring, re-engagement, recommendation) | `src/agents/intake.py` moves to `src/modules/profile_bootstrap.py`. Update prompts, note `agent_id` values, tests | Small |
| 2 | No observability layer | Build C9: `Tracer`, `trace_events` table, traced wrappers for C6, C7, C8, export command. Reuse `LLMCallRecord`, `webhook_log`, `write_ledger` | `src/observability/`, `src/audit/store.py` | Medium |
| 3 | Orchestrator is a fixed route | Replace with a supervisor (LLM picks the next step, code enforces rules). Keep `_commit` as the single exit. Pass the tracer in. Short-term memory is the LangGraph state | `src/orchestrator/graph.py`, `state.py` | Medium |
| 4 | Agent loop base | Add a four-step loop to `BaseAgent`: read, reason, check, act or abstain. Step limit 4. Abstain result with a reason. One retry on error | `src/agents/base.py` | Medium |
| 5 | Agent 1 Qualification | Reads human notes, builds the Layer 2 profile. Runs only if a human note exists | `src/agents/qualification.py` plus prompt v1 | Medium |
| 6 | Agent 2 Scoring | Layer 1 score, re-score with Layer 2. No nationality or gender. Calls M2 | `src/agents/scoring.py` plus prompt | Medium |
| 7 | M2 Response prioritisation | One structured LLM call: priority, contact window, rationale | `src/modules/prioritisation.py` plus prompt | Small |
| 8 | Agent 3 Re-engagement | Finds dormant leads (31 days or more without human activity), drafts a message for a human, calls M2 | `src/agents/reengagement.py` plus prompt | Medium |
| 9 | Agent 4 Recommendation | Forward match with 10 percent tolerance, reverse match for new listings. Pixxi `get_matches` is the baseline | `src/agents/recommendation.py` plus prompt | Medium |
| 10 | C1 Scheduler | Plain timer that starts a run with no event, with a manual "run now" for tests and the demo | `src/ingest/scheduler.py` | Small |
| 11 | Three batches | Add profiles to the generator, manifest, ground truth per batch | `data/synthetic/generate_seed.py` | Medium |
| 12 | Evaluation harness | Load a batch into the mock, replay events, collect traces, compute metrics with intervals, write result tables | `eval/` | Medium |
| 13 | Dashboard | Add a Trace page reading `trace_events` | `ui/dashboard.py`, `ui/data.py` | Small |
| 14 | Stale docs | Replace `docs/decisions.md` and the README architecture section with the versions in this pack | `docs/`, `README.md` | Small |
| 15 | Tests | Each new part gets tests with a fake LLM. Add tests that the hard rules cannot be broken and that every action produces a trace | `tests/` | Ongoing |

## Already fine, keep as is

Mock built from the official spec, read tools, write client with the tag check, note format, webhook receiver with loop guard, LLM service with cost log and call limit, prompt versioning, Streamlit dashboard, seed dataset (kept for unit tests).

## Naming rule for notes

`agent_id` in notes uses `agent_1_qualification`, `agent_2_scoring`, `agent_3_reengagement`, `agent_4_recommendation`, `m1_profile_bootstrap`, `m2_prioritisation`. Old notes from the 9 Nov live run used `agent_1_intake`. The note parser must still read them.

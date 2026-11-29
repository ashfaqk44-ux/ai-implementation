# Design v4.4 (current target design)

This file is the source of truth for what to build. The older note in the repo root (`Agentic AI Middleware Architecture Flow, Rationale and Decisions.docx`) is superseded where it differs. Diagrams are in this folder: `architecture_v4.4.drawio`, `evaluation_data_flow_v4.4.drawio`, `sequence_v4.3.drawio`, `sequence_2_timer_v4.3.drawio`.

## 1. What the system is

A middleware between Pixxi CRM and an LLM API. Four autonomous agents read CRM data, reason with the LLM, and write tagged notes and reminders back. Real estate agents (humans) review everything in the Pixxi app. The system never contacts a lead, never reassigns a lead, and never uses PUT or DELETE.

## 2. Components

| ID | Component | Tools and functions | Folder |
| --- | --- | --- | --- |
| C1 | Scheduler | Python timer loop, starts a run with no event | `src/ingest/scheduler.py` |
| C2 | Interaction capture | Future work, not built | none |
| C3 | Webhook receiver | FastAPI and uvicorn, one URL per event, loop guard | `src/ingest/webhook_receiver.py` |
| C4 | Orchestrator | Supervisor agent in LangGraph. Code enforces the rules. The commit check is the single audited exit | `src/orchestrator/` |
| C5 | State and audit store | SQLite, long-term memory. Stores what C9 records plus the write ledger and webhook log | `src/audit/store.py` |
| C6 | Read tools | httpx, read-only: `list_leads`, `list_activity_logs`, `get_listing`, `list_reminders`, `get_matches` | `src/pixxi/read_tools.py` |
| C7 | LLM service | LangChain and the LLM API, OpenAI gpt-4.1-mini in development, provider switchable | `src/llm/` |
| C8 | Write client | httpx, `add_note` and `create_reminder` only, always tagged | `src/pixxi/write_client.py` |
| C9 | Observability layer (new) | Records every action of C4 and Agents 1 to 4 with a trace ID. Viewed in the Streamlit dashboard | `src/observability/` |
| S2 | Vector store | Chroma, semantic memory, future work, not built | none |

### Agents and modules

| Name | What it is | What it does |
| --- | --- | --- |
| Agent 1 Qualification | Autonomous, runs only when a human note exists | Turns logged notes into a confirmed profile (Layer 2) |
| Agent 2 Scoring and re-prioritisation | Autonomous | Scores from Layer 1, re-scores when Layer 2 appears, calls M2 |
| Agent 3 Re-engagement | Autonomous | Finds dormant leads, drafts a message for a human to send, calls M2 |
| Agent 4 Property recommendation | Autonomous | Forward match (lead to listings) and reverse match (new listing to leads) |
| M1 Profile bootstrap | Reasoning module, not an agent | C4 runs it first for a new lead. Builds the Layer 1 profile and a first note with questions, and returns both to C4, which posts the note |
| M2 Response prioritisation | Reasoning module, not an agent | Agents 2 and 3 call it. Gives priority, contact window and rationale |

### Memory

| Kind | Where | Status |
| --- | --- | --- |
| Short-term | Run state held in the LangGraph state while one run is in progress | Build |
| Long-term | C5, SQLite: notes written, traces, scores, outcomes | Build |
| Semantic | S2, Chroma vector store | Future work |

## 3. Autonomy test and loops

An agent counts as autonomous only if all four hold:
1. It chooses what to read (not a fixed list of calls).
2. Its reasoning path cannot be listed in advance.
3. It can act or abstain.
4. It can re-plan in a short loop (about four steps: read, reason, check, then act or read more).

Every agent runs this loop with a step limit of 4 and writes nothing until the commit check passes. Abstaining is a valid result and is logged with its reason.

## 4. Autonomy versus authority

Autonomy is about how an agent decides. Authority is what it is allowed to do. The hard rules live in code, not in prompts, and apply to every agent:

- Never contact a lead.
- Never reassign a lead.
- Never PUT, PATCH or DELETE to Pixxi.
- Write only through C8, only notes and reminders, always tagged.
- No personal data to the LLM (name, phone, e-mail, nationality, gender, birthdate, assigned agent details).
- No nationality or gender in scoring.

## 5. Observability layer (C9)

Requirement from the supervisor: every action is logged, so a wrong action can be found and followed up. The layer covers C4 and Agents 1 to 4.

Design:
- One `Tracer` object per run, created by C4, passed to every agent and tool. It owns the trace ID (the existing `run_id`).
- Event kinds: `run_start`, `read`, `llm_call`, `decision`, `commit_check`, `write`, `abstain`, `error`, `run_end`.
- Every event carries: trace ID, agent ID (or `C4`), lead ID, step number, timestamp, a short payload (inputs seen, output, reason), prompt version, model, tokens, cost, duration, error text.
- Wrappers, not rewrites: `TracedReadTools`, `TracedLLMService`, `TracedWriteClient` wrap the existing classes and call the tracer. Agents get the wrapped versions.
- Storage: a new table `trace_events` in the existing SQLite store (C5). The existing LLM call JSON lines, `webhook_log` and `write_ledger` stay and are linked by trace ID.
- Viewing: a "Trace" page in the existing Streamlit dashboard (filter by run, agent, lead, event kind, errors only). Plus `python -m src.observability.export --run <id>` to dump a run as JSON for the thesis.
- C9 never blocks an action. If logging fails, the run stops (an unlogged action is not allowed), and the failure is reported.

## 6. Flow in one run

1. Pixxi sends a webhook (C3), or the timer starts a run with no event (C1).
2. C4 dispatches: M1 first for a new lead, otherwise the agent that fits the event.
3. The agent reads through C6 (pull) and reasons through C7.
4. The agent proposes a note or reminder, or abstains.
5. C4 runs the commit check. C8 posts the tagged note or reminder (push).
6. A real estate agent reviews it in the Pixxi app.
7. Outcomes are read back later through C6.
8. C9 records every step above.

## 7. Evaluation design (short)

See `evaluation_batches.md`. Three batches of generated mock data (100, 50 and 50 leads) replayed through the Pixxi mock. The evaluation shows two things: the agents behave correctly on each different random set, and the system acts autonomously. The evaluation harness sits outside the system.

## 8. Standard agentic patterns check

| Pattern | Covered by | Status |
| --- | --- | --- |
| Tool use | C6 and C8 as the only tools, typed and limited | Covered |
| Planning and re-planning loop | Four-step loop per agent | Covered |
| Supervisor and multi-agent coordination | C4 with Agents 1 to 4 | Covered |
| Memory (short-term, long-term, semantic) | LangGraph state, C5, S2 | Covered, semantic is future work |
| Guardrails | Hard rules in code, commit check | Covered |
| Human in the loop | All output is a note or reminder reviewed by a real estate agent | Covered |
| Observability and tracing | C9 | Added in v4.4 |
| Evaluation | Harness and three batches | Covered |
| Error handling and retries | Add a retry policy: one retry on an LLM or HTTP error, then abstain and log | Add to build |
| Cost and rate limits | Per-call token cap, call limit per process, 2,000 requests per hour limit, 2 seconds between reads | Covered, raise the call limit for evaluation runs |
| Structured output | Pydantic models for every LLM result | Covered |
| Prompt versioning | One file per version, version stored in every note and trace | Covered |
| Reflection or self-check | The check step inside the loop | Covered, keep it light |

Nothing else is missing for a proof of concept. Mention the rest (semantic memory, interaction capture) as future work.

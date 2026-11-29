# Replacement for README sections 3 (Architecture) and the agent tables

Paste over the old section 3 in `README.md`. Everything else in the README stays.

## 3. Architecture

Design source of truth: `docs/design/design_v4.4.md`. Diagram: `docs/design/architecture_v4.4.drawio`. Colours: blue is an autonomous agent, white with a blue border is a reasoning module, grey is deterministic code, dashed is future work, orange lines are logging by C9.

| ID | Component | Type | Folder |
| --- | --- | --- | --- |
| C1 | Scheduler (timer loop) | Deterministic | `src/ingest/scheduler.py` |
| C2 | Interaction capture | Future, not built | none |
| C3 | Webhook receiver (FastAPI, uvicorn) | Deterministic | `src/ingest/webhook_receiver.py` |
| C4 | Orchestrator (supervisor in LangGraph, commit check) | Autonomous with code-enforced rules | `src/orchestrator/` |
| C5 | State and audit store (SQLite, long-term memory) | Deterministic | `src/audit/store.py` |
| C6 | Read tools (httpx, read-only) | Deterministic | `src/pixxi/read_tools.py` |
| C7 | LLM service (LangChain, switchable provider) | Deterministic | `src/llm/` |
| C8 | Write client (`add_note`, `create_reminder`) | Deterministic | `src/pixxi/write_client.py` |
| C9 | Observability layer (trace of every action) | Deterministic | `src/observability/` |
| S2 | Vector store (Chroma, semantic memory) | Future, not built | none |

### Agents

| Agent | Name | Does | Needs |
| --- | --- | --- | --- |
| 1 | Qualification | Turns logged human notes into a confirmed profile (Layer 2) | At least one human note |
| 2 | Scoring and re-prioritisation | Scores from Layer 1, re-scores with Layer 2, calls M2 | M1 profile |
| 3 | Re-engagement | Finds dormant leads (31 days or more), drafts a message for a human, calls M2 | Timer run |
| 4 | Property recommendation | Forward match (lead to listings, plus or minus 10 percent) and reverse match (new listing to leads) | Layer 2 for forward, Layer 1 for reverse |

### Modules (reasoning services, not agents)

- **M1 Profile bootstrap:** C4 runs it first for a new lead. Builds the Layer 1 profile and a first note with questions, returns both to C4, which posts the note.
- **M2 Response prioritisation:** called by Agents 2 and 3. Gives priority, contact window and rationale. Never writes to Pixxi.

### Orchestrator

LangGraph runtime. A supervisor chooses the next step. Code enforces the hard rules and runs the commit check, which is the single audited exit. Run state is short-term memory.

### Observability

C9 records every read, LLM call, decision, commit check, write, abstain and error with a trace ID. Stored in C5, viewed in the Streamlit dashboard.

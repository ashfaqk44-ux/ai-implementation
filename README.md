# Pixxi Agents: Agentic AI Middleware for CRM Lead Management (PoC)

Proof-of-concept middleware that sits between Pixxi CRM (a UAE real estate SaaS CRM) and an LLM API. It watches lead events, reasons about them, and writes structured recommendations back to the CRM. It is the artefact of a master's research project (Design Science Research), so **every component must be explainable and every decision must be logged**.

This file is written for a coding agent (Claude Code) as well as for people. Read "Hard rules" and "Working agreement" before changing anything.

---

## 1. What the system does

1. Pixxi fires a webhook when a lead, note, reminder or listing is created or updated (`ADD_LEADS`, `UPDATE_LEADS`, `ADD_LEAD_NOTE`, `ADD_REMINDER`, `ADD_LISTINGS`, ...). A timer also wakes the system for work that has no event, such as finding dormant leads.
2. An orchestrator decides which agents should run.
3. Agents read CRM state through Pixxi's read-only endpoints (mostly `POST` with a filter body, e.g. `POST /pixxiapi/v1/lead/list`), reason through the LLM, and write results back as structured activity-log notes (`POST /pixxiapi/v1/lead/addLog/{AppName}`) and reminders (`POST /pixxiapi/v1/reminder`).
4. Real estate agents (humans) review the output in the Pixxi UI. Humans, not the system, execute any ownership change.
5. Agents read the activity logs (`POST /pixxiapi/v1/lead/activity-logs`) back to see what happened and re-plan.

The API reference is the official Pixxi spec, saved as `docs/pixxi_openapi.yaml`. Findings and open questions are in `docs/api_findings.md`.

"Agent" in this repo means an AI agent. Human sales staff are always called "real estate agents".

## 2. Hard rules (do not break these)

| Rule | Reason |
| --- | --- |
| **No PUT, PATCH or DELETE to Pixxi, ever.** Writes are only `POST /lead/addLog/{AppName}` (notes) and `POST /reminder` (create). Never `PUT /lead/update`, `PUT /reminder` or `DELETE /reminder/{id}`. | A **design choice**, not an API limit: Pixxi does offer these. Lead updates can reassign leads and clear omitted fields; humans keep authority (decisions.md). |
| **The system never contacts a lead.** Re-engagement produces drafts for a human to send. | PDPL compliance and the human-oversight commitment. |
| **The system never reassigns a lead.** It may post a reassignment suggestion; a human executes it in the Pixxi UI. | Same constraint. |
| **Every write is a tagged note** with `ai_generated: true`, agent ID, timestamp, input signals and rationale. | Audit requirement, and it lets dormancy checks ignore the system's own writes. |
| **Synthetic data only.** No real personal data in the repo, logs, prompts or LLM calls. | The proposal's ethics position (Section 3.18) rests on it. |
| **Scoring never uses nationality or gender.** | Bias safeguard stated in the proposal. |
| **Secrets stay in `.env`.** Never commit keys or print them. | Security. |
| **Do not invent Pixxi endpoints or fields.** If something is not in the Pixxi documentation, implement it in `mock_pixxi/` only and record it in `docs/api_findings.md` as unverified. | The real API is the ground truth. |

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

### Terminology

- **Layer 1 / Layer 2** are data layers: Layer 1 is the lead hypothesis from portal data and listing; Layer 2 is the confirmed profile after a human logs notes.
- **Tiers** are architecture levels (ingestion, orchestration, execution, services and I/O). Never call these "layers".
- Note `agent_id` values: `agent_1_qualification`, `agent_2_scoring`, `agent_3_reengagement`, `agent_4_recommendation`, `m1_profile_bootstrap`, `m2_prioritisation`. Notes from the 9 Nov runs carry the old id `agent_1_intake`; the code still reads them as M1 notes.

## 4. Repository layout

```text
pixxi-agents/
  README.md
  pyproject.toml            # dependencies + pytest config (managed with uv)
  uv.lock
  .env.example              # PIXXI_TOKEN, WEBHOOK_SECRET, ANTHROPIC_API_KEY (never committed)
  scripts/                  # subscribe_webhooks.py, check_llm.py, run_step4_demo.py, dev_up.ps1
  src/
    config.py               # model name, dormancy days, thresholds, paths
    main.py                 # wires receiver -> orchestrator -> agents (uvicorn src.main:create_app --factory)
    pixxi/                  # C6 read tools, C8 write client, API models (httpx)
    ingest/                 # C3 webhook receiver, C1 scheduler
    orchestrator/           # C4 supervisor, LangGraph graph
    agents/                 # Agents 1-4: qualification, scoring, reengagement, recommendation
    modules/                # M1 profile bootstrap, M2 prioritisation
    llm/                    # C7 service, prompt templates (versioned)
    audit/                  # note format; C5 state and audit store (SQLite)
    observability/          # C9 tracer and traced wrappers
  mock_pixxi/               # fake Pixxi server and fixtures
  ui/                       # live Streamlit dashboard (viewer for C9 + mock simulation)
  data/synthetic/           # lead generator, ground truth; seed/ (16 leads, unit tests), batches/ (A, B, C)
  eval/                     # scenarios, metric scripts, run logs
  docs/
    pixxi_openapi.yaml      # official Pixxi API spec (ground truth for tests)
    api_findings.md         # results of the Pixxi API checks
    decisions.md            # decisions and their reasons
    design/                 # design v4.4, gap list, plan to 5 Dec, evaluation batches, diagrams
  tests/
```

## 5. Stack

Python 3.12 (see decisions.md), uv, LangChain, LangGraph, FastAPI with uvicorn, httpx, SQLite, pydantic, pytest, Streamlit. LLM provider is switchable in `src/config.py` (`LLM_PROVIDER=openai|anthropic`); development uses OpenAI `gpt-4.1-mini`. The proposal allows Claude or GPT-4; the declared evaluation model is still open. FastAPI, httpx and SQLite come from the design diagram and are not named in the proposal.

A local model may be used for development and for generating synthetic notes. **Final evaluation runs must use the declared model.** Do not tune prompts only on a local model.

## 6. Shared contracts

Fix these first. Agents are built against them.

**Activity Log note** (`src/audit/note.py`)

Pixxi stores a note as a plain `message` string, so the note is rendered as readable text followed by one ASCII trailer line carrying this JSON:

```text
[AI agent_2_scoring] Score 78 (high confidence)
Rationale: Confirmed budget and timeline in note of 3 Nov; off-plan investor profile.
-- pixxi-agent-note/1 {"schema":"pixxi-agent-note/1","ai_generated":true,...}
```

Reminders carry `[AI]` at the start of the title and the same note in the description.

```json
{
  "schema": "pixxi-agent-note/1",
  "ai_generated": true,
  "agent_id": "agent_2_scoring",
  "run_id": "scn04-0017",
  "lead_id": 842115,
  "timestamp": "2026-11-09T09:30:00Z",
  "summary": "Score 78 (high confidence)",
  "input_signals": {"layer": 2, "budget_tier": "high", "source": "portal"},
  "decision": {"score": 78, "confidence": "high"},
  "rationale": "Confirmed budget and timeline in note of 3 Nov; off-plan investor profile."
}
```

**Lead state**

```python
class LeadState(TypedDict):
    lead_id: int                      # Pixxi lead IDs are integers
    layer: Literal[1, 2]              # data layer, not architecture tier
    profile: dict                     # M1 (Layer 1) and Agent 1 (Layer 2) output
    score: dict | None                # Agent 2 output
    priority: dict | None             # M2 output: tier, window, rationale
    last_human_activity: datetime     # ignores ai_generated notes
    pending_requests: list[str]       # e.g. "agent_2: rescore"
```

**Agent interface**

```python
class AgentResult(TypedDict):
    notes: list[AgentNote]            # posted through the write client
    reminders: list[Reminder]
    state_updates: dict
    requests: list[str]               # asks to the orchestrator

def run(state: LeadState, tools: Tools) -> AgentResult: ...
```

Agents never call the write client directly; the orchestrator posts what they return. This keeps one audited exit point.

## 7. Verify first: Pixxi behaviours not yet known

Do these before building on them. Record every result in `docs/api_findings.md`. Status: checks 4, 5, 6, 7 and 8 are answered from the official docs (fully or partly); checks 1, 2, 3 and 9 need a real Pixxi account and are assumed worst case in the mock.

| # | Question | Affects |
| --- | --- | --- |
| 1 | Does `POST /lead/addLog` fire an `UPDATE_LEADS` webhook? | Loop guard in C3 |
| 2 | Does `POST /reminder` fire a webhook or change `updateTime` or `reminderCount`? | Loop guard; dormancy |
| 3 | Does a note change `updateTime`? | Dormancy definition |
| 4 | Can a reminder be read, cancelled or replaced? | M2 and orchestrator re-planning |
| 5 | Does `POST /lead/list` paginate and filter by `updateTime` or assignee? | Scheduler sweeps; workload |
| 6 | Can agent profiles and workload be read? | M2 workload input |
| 7 | Do webhooks retry, arrive in order, or carry a signature? | C3 de-duplication and security |
| 8 | Is there a sandbox, or only the live API? | Test bed |
| 9 | Are there length or format limits on notes? | Note format |

Until check 1 and 2 are answered, assume the worst: the receiver must ignore any event caused by a tagged write.

## 8. Build order

Steps 1 to 4 below are done. From 29 Nov the remaining work follows `docs/design/gap_list.md` and the time plan in `docs/design/plan_to_5_dec.md`; the steps are kept here for the record and use the **old numbering** (old Agent 1 = M1, old M1 = M2, old Agents 2-5 = Agents 1-4). Each step is done only when its test passes.

1. Repository, environment, config, key handling. **Done when** tests run and one GET call returns data from the real API or the mock.
2. Run the checks in section 7. **Done when** each has a recorded result.
3. Contracts, write client with the AI tag, and webhook receiver with the self-write filter. **Done when** a posted note is tagged and the receiver ignores the event it caused.
4. Seed dataset (10 to 20 leads matching the real Pixxi schema), then Agent 1 through a fixed-route orchestrator. **Done when** a synthetic `ADD_LEADS` event produces a structured bootstrap note.
5. Full synthetic dataset (100 leads, annotated notes, ground truth) and the first evaluation scenario. **Done when** all 100 leads load into the mock and one scenario replays.
6. Agent 2 and the SQLite checkpoint store. **Done when** precision and recall run on annotated leads.
7. Agent 3 and M1. **Done when** scores and priority tiers appear with rationales.
8. Supervisor orchestrator, scheduler, Agent 4. **Done when** a dormant lead is found by the timer and a draft is written.
9. Agent 5, then all 12 scenarios. **Done when** every scenario runs without manual steps.
10. Evaluation runs on 100 leads, with and without M1.

The evaluation uses three batches (A reference 100 leads, B hot market 50, C quiet pipeline 50; see `docs/design/evaluation_batches.md`). Batch A follows the proposal's Table 3.4: 12 nationalities; 63 percent off-plan apartments; enquiry sources portal 45, referral 22, social media 18, exhibition 10, cold call 5 percent; stage mix new 25, contacted 30, qualified 20, dormant 25 percent (batch A; dormant leads oversampled from 15 to about 25 percent, decided 20 Nov); 60 high-compliance and 40 low-compliance leads (no agent notes). Generate each note from known attributes, so ground-truth labels exist by construction.

## 9. Logging for evaluation

Log from the first run. Every log row carries `run_id`, `scenario_id`, model name and version, prompt version, temperature, token cost and latency. Also log:

| Metric | Threshold | Log |
| --- | --- | --- |
| Qualification accuracy | 80 percent precision and recall | Agent 1's qualification object next to ground truth |
| Response timing | Recommended window of 4 hours or less for high-intent leads, against a 24 to 72 hour baseline | M2 tier, window, rationale, `createTime`, intent level |
| Re-engagement | 75 percent of dormant leads rated 4 of 5 or higher | Draft, dormancy signal, profile fields used, empty column for the human rubric score |
| Recommendation relevance | 85 percent within tolerance; 90 percent relevant by human review | Ranked list with budget, type, location and tolerance-check result |

A flag marks runs with and without M2. The time-to-first-contact metric cannot be measured on synthetic data (the system cannot contact leads), so compare the recommended window with the baseline. The proposal budgeted about USD 20 for the evaluation; the available OpenAI credit is about USD 5, so stay under that and report cost per batch.

## 10. Working agreement for the coding agent

- **Ask before deciding the open questions below.** Do not pick for the user.
- Work one build step at a time and stop when its test passes. Do not build ahead.
- Write the test first or alongside the code. Run `pytest` before saying a step is done.
- Tests never call a real model: offline tests use the fake chat model (`tests/fakes.py`, passed as `LLMService(chat_model=...)`); real-model tests are marked `live` and run only on request.
- Use type hints and pydantic models at every boundary (API, notes, state).
- Keep prompts in versioned files under `src/llm/`. Never inline long prompts in code.
- Set the model temperature low and record it.
- Keep `mock_pixxi/` separate from `src/`. The middleware must work against the mock or the real API through configuration alone.
- Record decisions and their reasons in `docs/decisions.md`, in plain language, because every design choice must be explained in the thesis.
- If a change conflicts with the hard rules in section 2, stop and ask.
- Small, focused commits. Do not commit `.env`, generated data with real values, or large logs.

## 11. Open decisions

Ask the user before touching these.

| ID | Decision | Default until told otherwise |
| --- | --- | --- |
| Model | Declared model for the evaluation: Claude or GPT-4 | Switchable; dev uses OpenAI gpt-4.1-mini (decided 2026-11-09), declared model still open |
| D3 | Orchestrator: hybrid (LLM chooses, code enforces rules) or fully LLM-driven | Hybrid (decided) |
| D4 | Scheduler: plain timer or a reasoning monitor | Plain timer |
| D5 | Vector store S2 for property search: keep, drop, or adopt | Not built |
| Test bed | Real Pixxi API, mock server, or both | Mock mirroring the official spec until a test account exists (decided 2026-11-08) |
| Agent flagged | A second agent was flagged as non-agentic and is still unidentified | None |

## 12. Known inconsistencies in the source documents

The research proposal still describes the older design. Do not copy these into code:

- The proposal's Table 3.3 lists re-engagement as triggered by `UPDATE_LEADS`. A dormant lead produces no event, so it must be triggered by the scheduler.
- The proposal's Section 3.16 describes the orchestrator as a StateGraph with conditional edges. The design is now a supervisor.
- The proposal has seven agents with a separate Agent 4 (response timing). In design v4.4 response timing is module M2, profile bootstrap is module M1, and the four agents are numbered 1 to 4 (decisions D1, D2).
- The proposal names no vector store; Chroma appeared only in an earlier diagram.



# private notes

uv run python -m scripts.run_step4_demo

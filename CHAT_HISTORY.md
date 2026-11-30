# Chat history and progress log

Running record of the build sessions with Claude Code, so a new session can pick up where the last one stopped.
**Claude: read `CLAUDE.md` first (it lists the design files to read, in order), then this file and `docs/api_findings.md`.**
Where this file, the README or the .docx disagree with `docs/design/design_v4.4.md`, the design file wins.

Last updated: 2026-11-29

---

## 1. Project in one paragraph

Master's thesis (MDT999, Design Science Research): an agentic AI middleware between **Pixxi CRM** (UAE real estate) and an LLM. Pixxi webhooks and a timer wake an orchestrator; four agents read CRM data, reason with the LLM and write back AI-tagged notes and reminders; humans act on them in Pixxi. Source documents in this folder:

- `CLAUDE.md` + `docs/design/`: **design v4.4 (current)**: components C1–C9 (C9 = observability), Agents 1–4 (Qualification, Scoring, Re-engagement, Recommendation), modules M1 (Profile bootstrap) and M2 (Response prioritisation); `gap_list.md` = build order; `plan_to_5_dec.md` = time plan and cut list; `evaluation_batches.md` = three test batches.
- `Agentic AI Middleware Architecture Flow, Rationale and Decisions.docx`: v3 architecture, superseded where it differs from v4.4.
- `README.md`: hard rules, architecture (v4.4 section), working agreement.
- Official Pixxi API: https://api-docs.pixxicrm.com, saved as `docs/pixxi_openapi.yaml`.

## 2. Where we are

**Deadline: submission 5 Dec 2026.** Old README steps 1–4 are done (step 2 partly: checks 1, 2, 3, 9 need a real account). From 29 Nov the work follows `docs/design/gap_list.md`:

| Gap | Status |
| --- | --- |
| 1. Renames (old Agent 1 Intake → M1, agents 1–4) | ✅ Done 29 Nov |
| 14. Stale docs (README architecture, decisions.md, this file) | ✅ Done 29 Nov |
| 2. C9 observability skeleton (tracer, `trace_events`, traced wrappers, export) | ✅ Done 29 Nov (not committed yet; the user commits) |
| 3. Supervisor orchestrator (rules in `policy.py`, LLM chooses among allowed options) | ✅ Done 29 Nov (not committed yet; the user commits) |
| 4. Agent loop base (`BaseAgent` in `src/agents/loop.py`) | ✅ Done 29 Nov (not committed yet; the user commits) |
| 7. M2 Response prioritisation (`src/modules/prioritisation.py`) | ✅ Done 29 Nov (not committed yet; the user commits) |
| 5. Agent 1 Qualification (`src/agents/qualification.py`) | ✅ Done 29 Nov (not committed yet; the user commits) |
| 6. Agent 2 Scoring (`src/agents/scoring.py`, calls M2) + priority in the dashboard | ✅ Done 29 Nov (not committed yet; the user commits) |
| 8. Agent 3 Re-engagement (`src/agents/reengagement.py`) + `Orchestrator.sweep()` | ✅ Done 29 Nov (not committed yet; the user commits) |
| 15. Tests (fake LLM in `tests/fakes.py`) | ◐ Ongoing; 247 offline tests + 1 live |
| 13. Dashboard trace view: "What's happening" tab (`ui/story.py`) | ✅ Done early 29 Nov (user request) |
| 9. Agent 4 Property recommendation (`src/agents/recommendation.py`) + ADD_LISTINGS fan-out | ✅ Done 29 Nov (not committed yet; the user commits) |
| 10. C1 Scheduler (`src/ingest/scheduler.py`, run-now endpoint, dashboard button, demo `--sweep`) | ✅ Done 29 Nov (not committed yet; the user commits) |
| 11. Three evaluation batches (`data/synthetic/batches/`, generator `data/synthetic/batches.py`) | ✅ Done 29 Nov (not committed yet; the user commits) |
| 12. Evaluation harness (`eval/harness.py`, `metrics.py`, `report.py`, `run.py`, `fake.py`) | ✅ Done 30 Nov, dry runs pass (not committed yet; the user commits) |
| Real evaluation runs (run 2 after the Agent 1 fix: `eval/results/20261129T214604Z`) | ✅ Done 30 Nov |
| **Human ratings + user decisions on M2, Agent 2 and Agent 4 reverse metric (see "Resume here")** | **⏭ NEXT** |

## 3. Decisions made by the user (do not re-ask)

- **LLM:** switchable provider (`LLM_PROVIDER=openai|anthropic`). Dev uses OpenAI `gpt-4.1-mini`. The user has an OpenAI key with only **~$5**, so **minimise real calls** (token cap, per-process call limit, live tests only on request). The declared model for the final evaluation is still open; decide before step 10. No Anthropic key.
- **Tests never call the real model** (9 Nov; clarified 29 Nov): offline tests use the fake chat model `tests/fakes.py` through `LLMService(chat_model=...)`; a few real-model tests stay marked `live` (`uv run pytest -m live`).
- **D3:** hybrid orchestrator (LLM chooses, code enforces rules). **D4:** plain-timer scheduler. **D5:** no vector store.
- **Test bed:** no Pixxi account, so use a **mock that mirrors the official API as closely as possible**. Switch to the real API later through `.env` only.
- **Never use `PUT /lead/update`.** It exists in the real API (the proposal wrongly said it doesn't). Not using it is a *design choice*: human oversight, PDPL, reassignment risk, and omitted fields get cleared.
- **Reminders:** create + read only (never `PUT /reminder` or `DELETE /reminder/{id}`).
- **Scope style:** build one step at a time and stop when its tests pass.
- **Package manager:** uv (`pyproject.toml` + `uv.lock`), not pip.
- **Git:** git identity is configured (`ashfaqk44-ux`); remote `origin` exists. Work on a feature branch (currently `feature-opneai-key`); never push to main without being asked.
- **Names (v4.4):** Agents 1–4 = Qualification, Scoring, Re-engagement, Recommendation; M1 = Profile bootstrap, M2 = Response prioritisation. Note ids: `agent_1_qualification`, `agent_2_scoring`, `agent_3_reengagement`, `agent_4_recommendation`, `m1_profile_bootstrap`, `m2_prioritisation`; old `agent_1_intake` notes must still be read.
- **Prompts:** add a new version file; never edit a released one (`agent_1_intake_v1/v2` kept for the audit trail).
- **Batch A mix** (20 Nov): new 25 / contacted 30 / qualified 20 / dormant 25. Batches B (hot, 50 leads) and C (quiet, 50) per `evaluation_batches.md`. Dormant = 31+ days without human activity.

## 4. What exists in the repo

| Path | What |
| --- | --- |
| `src/config.py` | Settings from `.env` (pydantic-settings); secrets as SecretStr. LLM: provider, model, temperature, `LLM_MAX_TOKENS`, `LLM_MAX_CALLS_PER_PROCESS`, prices for the cost estimate |
| `src/pixxi/http.py` | `PixxiHttp`: `X-PIXXI-TOKEN` header, envelope unwrap, `PixxiError`, 2 s read spacing, 429 retry, GET/POST only |
| `src/pixxi/models.py` | `Lead`, `ActivityLog`, `Listing`, `Agent`, `Reminder`, `MatchResult`, `Page`; parses `"min\|max"` ranges, Pixxi timestamps (Asia/Dubai), `Lead.scoring_view()` excludes nationality/gender |
| `src/pixxi/read_tools.py` | C6: list/iter leads, find_lead, activity logs, listings, single listing, agents, reminders, Pixxi matching. `READ_PATHS` allowlist |
| `src/pixxi/write_client.py` | C8: `add_note` (POST addLog/{AppName}), `create_reminder` (POST /reminder). `WRITE_PATHS` allowlist, write ledger, JSONL audit log |
| `src/audit/note.py` | `AgentNote`; `to_message()` = readable text (+ optional `action_items` bullet list) + ASCII trailer `-- pixxi-agent-note/1 {json}`; `parse_message`, `is_ai_message` |
| `src/audit/store.py` | C5 SQLite `MiddlewareStore`: write ledger, webhook dedup, webhook decision log, `trace_events` (C9) |
| `src/observability/` | **C9**: `Tracer` (one per run; event kinds run_start, read, llm_call, decision, commit_check, write, abstain, error, run_end; raises `TraceError` if an event cannot be stored), `TracedReadTools` (only the reads in `TRACED_READS`), `TracedLLMService`, `TracedWriteClient`, `export.py` (`--list`, `--run <id>`) |
| `src/ingest/webhook_receiver.py` | C3: `create_app()` factory; one route per event `/webhooks/pixxi/<slug>?key=SECRET`; ignores duplicates, AI-tagged notes/reminders, and UPDATE_LEADS within 120 s of our own write |
| `src/agents/base.py`, `src/orchestrator/state.py` | Contracts: `AgentResult`, `ReminderRequest`, `Agent` protocol, `LeadState` |
| `src/llm/service.py` | C7 `LLMService`: provider from config, structured output (pydantic via function calling), spend guard, logs every call to `eval/runs/llm_calls.jsonl` (tokens, cost, latency, prompt version) |
| `src/llm/prompts/` | Versioned prompt files, never edited once used: `agent_1_intake_v1.md`, `agent_1_intake_v2.md` (both superseded), `m1_profile_bootstrap_v1.md` (current, same text as intake v2) |
| `src/modules/profile_bootstrap.py` | **M1 Profile bootstrap** (was `src/agents/intake.py`, Agent 1 Intake; renamed 29 Nov): code computes portal facts, listing price-vs-budget check (±10 %), missing fields; LLM returns `IntakeHypothesis`; returns one note whose `action_items` are questions for the real estate agent. Skips leads it already bootstrapped (also under the old id `agent_1_intake`). The LLM never sees name/contact/nationality/gender |
| `src/orchestrator/graph.py` | C4 **supervisor** loop (start → supervisor ⇄ run_agent → commit). Code applies the rules first; the supervisor LLM (`c4_supervisor_v1.md`, `SupervisorChoice`) is asked only when there is a real choice; invalid answers refused; one retry then abstain. One tracer per run, traced tools/LLM to agents (`run(..., llm=)`); a trace failure stops the run |
| `src/modules/prioritisation.py` | **M2**: `priority_inputs` (code facts, no personal fields), `agent_workload`, `ResponsePrioritisation.assess(inputs, run_id=, llm=, tracer=)` → `PriorityResult` (`as_decision()`); `enforce_rules` keeps windows in `TIER_WINDOWS`; `M2_ENABLED=false` = baseline (24 h, no LLM). Prompt `m2_prioritisation_v1.md` |
| `src/agents/qualification.py` | **Agent 1 Qualification** on `BaseAgent`: perceive (portal facts, Layer 1 profile, masked human notes), precheck (no new note → abstain, no LLM), read menu (contact/viewing logs, enquired listing, earlier profile), `QualificationProposal` (categories + evidence quotes), `check_profile` (quotes must appear in the notes, budget, RENT rules), note with `decision.layer = 2`. Prompt `agent_1_qualification_v1.md`. Registered in `src/main.py` |
| `src/agents/scoring.py` | **Agent 2 Scoring** on `BaseAgent`: perceive (portal facts, Layer 1/2 profiles from state or notes, human recency), precheck (no Layer 1 / nothing new → abstain), read menu (listing, contact logs, workload, earlier score), `check_score` (range, factors, protected words, Layer 1/2 rules), act calls M2 → note with score + priority, `[AI]` reminder for urgent leads. Prompt `agent_2_scoring_v1.md` |
| `src/agents/reengagement.py` | **Agent 3 Re-engagement** on `BaseAgent`: perceive (human activity from logs, human reminders and unexplained `updateTime`; profiles, score, masked notes), precheck (not ACTIVE / not dormant / already drafted → abstain, no LLM), read menu (listing, contact logs, Pixxi matches), `check_draft` (length, no contact data, no protected words, amounts from the data, real personalisation), act → M2 + note with draft (`action_heading`) + reminder. `clock=` for tests. Prompt `agent_3_reengagement_v1.md` |
| `src/agents/recommendation.py` | **Agent 4 Property recommendation** on `BaseAgent`: forward (lead → listings, needs Layer 2) and reverse (new listing → this lead); code `fit()` (tolerance, type, bedrooms, property type, area), candidates only in tolerance, `check_picks`, note with picks + `pixxi_baseline` + empty `relevance_rating`. `Orchestrator.match_new_listing` does the ADD_LISTINGS fan-out. Prompt `agent_4_recommendation_v1.md` |
| `src/ingest/scheduler.py` | **C1 Scheduler**: timer thread → `Orchestrator.sweep()`; `run_now()`, `run_now_in_background()`, one sweep at a time, `status()`. Wired in `src/main.py` (lifespan; `POST /scheduler/run-now?key=`, `GET /scheduler/status`). Off unless `SCHEDULER_ENABLED=true` |
| `src/agents/reads.py` | Read-menu items shared by agents: `contact_and_viewing_logs`, `enquired_listing` |
| `src/audit/privacy.py` | `redact(text, names)`: masks e-mail, phone numbers and the client's name in free text before it goes to the LLM |
| `src/agents/loop.py` | **`BaseAgent`** for Agents 1–4: perceive → up to 4 × (reason: read / propose / abstain) → check → act. Subclass sets `agent_id`, `Proposal`, `PROMPT_NAME`, `read_menu` (`ReadOption`), implements `perceive`, `check`, `act`. Prompt placeholders: `$facts $observations $read_menu $history $steps_left`. One retry, then abstain; traced as `decision`/`loop` |
| `src/orchestrator/policy.py` | C4 rules in code: `POLICY` (`AgentSpec` per agent/module: events, preconditions, `first_for`), `RunFacts` (lazy facts via C4's traced reads), `candidates`, `eligible`. New agents need a spec here or the orchestrator refuses them | as LangGraph: route → run_agents → commit. Commit checks lead/agent of every write; an error writes nothing. Logs `eval/runs/orchestrator_runs.jsonl` |
| `src/main.py` | `create_app()` = receiver wired to the orchestrator (`uvicorn src.main:create_app --factory`) |
| `mock_pixxi/app.py` + `fixtures/` | Mock Pixxi mirroring the spec; worst-case webhooks; forbidden PUT/DELETE calls recorded; `/mock/*` endpoints simulate humans; Authorize button on /docs. `MOCK_FIXTURES_DIR` (or `fixtures_dir=`) loads another dataset |
| `data/synthetic/generate_seed.py` + `seed/` | Deterministic seed set: `leads.json` (11 existing), `arrivals.json` (5 new → ADD_LEADS), `listings.json` (14), `agents.json`, `ground_truth.json` |
| `data/synthetic/batches.py` + `batches/{A_reference,B_hot,C_quiet}/` | **Evaluation batches**: leads, listings, agents, activity_logs (in Pixxi), arrivals, listing_arrivals, note_arrivals (to replay), ground_truth (expected answers), manifest. Reference time 2026-11-30 10:00 Dubai. Regenerate: `uv run python -m data.synthetic.generate_seed --all-batches` |
| `eval/` | **Evaluation harness**: `harness.run_batch` (replay + raw results), `metrics.compute` (vs ground truth, Wilson intervals, autonomy, hard rules, cost), `report` (results.md, comparison.md, rating_sheet.csv), `fake.ScriptedChatModel` (dry runs only), CLI `eval.run run|report`. Results in `eval/results/<UTC timestamp>/` (dry runs `-dryrun`, git-ignored) |
| `scripts/subscribe_webhooks.py` | Registers receiver callback URLs with Pixxi/mock (`--list`, `--unsubscribe`) |
| `scripts/check_llm.py` | One tiny LLM call to check the API key works |
| `scripts/run_step4_demo.py` | Pipeline demo with the real LLM in its OWN temporary mock (not the dashboard's): route, notes per agent, priority, reminders, calls per agent; `--note` adds a human note (Agent 1 + Agent 2) |
| `ui/story.py` | Builds the dashboard's story from the C9 trace: `read_runs`, `read_trace` (read-only SQLite), `build_story` (plain-English `Step`s), `build_flow` + `flow_html` (diagram), `run_summary`, `run_label` |
| `ui/dashboard.py`, `ui/data.py` | **Live Streamlit dashboard** (http://localhost:8501): metrics (leads, new in 24 h, AI notes, LLM calls/spend), leads table with Layer 1 status, lead detail with AI note cards and human notes, webhook feed (accepted/ignored + reason), orchestrator runs. Sidebar buttons (mock only): new lead arrives, agent logs a note, reset. `ui/data.py` holds the testable data functions |
| `scripts/dev_up.ps1` | Runs the offline tests (stops if any fail; `-SkipTests` skips them), then starts mock (seed data) + receiver/orchestrator + subscriptions + dashboard in separate windows; refuses if ports 8001/8002/8501 are busy |
| `pyproject.toml`, `uv.lock` | Pinned dependencies, pytest config (`live` marker deselected by default) |
| `tests/` | 140 offline tests + 1 `live` test (`test_live_m1.py`); C9 tests in `test_observability.py`; supervisor tests in `test_supervisor.py`; loop tests in `test_agent_loop.py` (demo agent, test prompt in `tests/prompts/`); M2 tests in `test_prioritisation.py`; Agent 1 tests in `test_qualification.py`; Agent 2 tests in `test_scoring.py`; Agent 3 and sweep tests in `test_reengagement.py` (seed data, fixed clock 2026-11-09); Agent 4 and fan-out tests in `test_recommendation.py`. `conftest.py` wires mock → receiver; `make_pipeline` wires seed mock → receiver → orchestrator; `fakes.py` has `FakeChatModel` (scripted answers, records what the LLM was sent) |
| `CLAUDE.md`, `docs/design/` | Instructions for the coding assistant and the v4.4 design pack (design, gap list, plan to 5 Dec, evaluation batches, drawio diagrams) |
| `docs/` | `pixxi_openapi.yaml`, `api_findings.md`, `decisions.md` (incl. "Thesis text to update") |

## 5. How to run (Windows, PowerShell, from this folder)

```
uv sync                                         # create/update .venv from uv.lock
uv run pytest -v                                # offline tests (free, no LLM)
uv run pytest -m live -s                        # live test: 1 real LLM call (~$0.001)
uv run python -m scripts.check_llm              # is the API key OK? (~13 tokens)
uv run python -m scripts.run_step4_demo --limit 1          # pipeline demo, 1 new lead: M1 + Agent 2 + M2 (~$0.003)
uv run python -m scripts.run_step4_demo --limit 1 --note   # + a human note: Agent 1 + Agent 2 again (~$0.007)
uv run python -m scripts.run_step4_demo --limit 0 --sweep  # only the C1 scheduler sweep: Agent 3 drafts (~$0.001 per dormant lead)
# The demo runs its OWN temporary mock: its leads never appear in the dashboard (port 8001).
uv run python data/synthetic/generate_seed.py   # regenerate the seed set (deterministic)
uv run python -m data.synthetic.generate_seed --all-batches   # regenerate evaluation batches A, B, C
uv run python -m eval.run run --all --with-baseline --scripted   # FREE dry run of the whole evaluation (not evidence)
uv run python -m eval.run run --batch A_reference --max-cost 1.0  # real run, one batch (~$0.4)
uv run python -m eval.run run --all --with-baseline --max-cost 3.0  # real runs A, B, C + A without M2 (~$1-1.5)
uv run python -m eval.run report --results eval/results/<run>     # after filling rating_sheet.csv
# Load a batch into the mock instead of the seed: $env:MOCK_FIXTURES_DIR="data/synthetic/batches/A_reference"
uv run python -m src.observability.export --list             # C9: recent runs in data/middleware.sqlite
uv run python -m src.observability.export --run <run id>     # C9: one run's trace as JSON (--out file.json)
```

**Live dashboard (easiest):** `powershell -ExecutionPolicy Bypass -File scripts\dev_up.ps1` (runs the offline tests first; if one fails nothing starts; `-SkipTests` to skip them), then open http://localhost:8501 and click **➕ New lead arrives** (≈ $0.0008 each). Or start the three servers below by hand and run `uv run streamlit run ui/dashboard.py`.

Three-terminal version over real HTTP (agents run on each accepted webhook; LLM calls cost credit):

```
$env:MOCK_FIXTURES_DIR="data/synthetic/seed"; uv run uvicorn mock_pixxi.app:app --port 8001   # terminal 1: mock Pixxi
uv run uvicorn src.main:create_app --factory --port 8002                                       # terminal 2: receiver + orchestrator
uv run python -m scripts.subscribe_webhooks                                                    # terminal 3: connect them, then POST a lead to /mock/leads
```

`src.ingest.webhook_receiver:create_app` still works as a receiver that only records events (no agents).

- Dependencies live in `pyproject.toml` (pinned; pytest in the `dev` group) with `uv.lock`. Add packages with `uv add <pkg>` / `uv add --dev <pkg>`, never pip.
- Docs page: http://127.0.0.1:8001/docs. Click **Authorize** (top right), enter `mock-token`, click Authorize, then Close.
- Calling the mock from code: URL must include `/pixxiapi` (e.g. `/pixxiapi/v1/agent/list`) and the header is `X-PIXXI-TOKEN: mock-token`, **not** `Authorization: Bearer`. Most reads are POST with a JSON body.
- Simulate humans: `POST /mock/leads/{id}/notes`, `POST /mock/leads`; inspect `GET /mock/state`; reset `POST /mock/reset`.
- Logs: `eval/runs/llm_calls.jsonl`, `eval/runs/orchestrator_runs.jsonl`, `data/audit/writes.jsonl` (all git-ignored).

## 6. Gotchas learned

- Python 3.11 is not installed; the venv uses **3.12** (`.venv`). Windows needs the `tzdata` package for Asia/Dubai.
- The venv's `python.exe` is a launcher that spawns a child process. Stop servers with `taskkill /PID <pid> /T /F`, not `Stop-Process`, or a stale server keeps the port (this caused 404s once).
- PowerShell 5.1 strips quotes from `python -c` arguments. Put longer snippets in a script file in the scratchpad instead.
- Long Bash heredocs containing Python triple-quoted strings sometimes fail to parse in this shell; use the Write/Edit tools for multi-line file content.
- Starlette's TestClient uses `httpx2`, so code catches the project's own `PixxiError`, never httpx exception classes.
- `Settings.model_copy(update=...)` skips validation: pass secrets as `SecretStr(...)`, not plain strings.
- `AgentNote` uses the alias `schema`; dump with `by_alias=True` whenever the dict is validated again (bit us in the orchestrator).
- **Stale servers:** on 2026-11-09 the user still had old servers from step 3 on 8001 (mock with default fixtures) and 8002 (`src.ingest.webhook_receiver`, which runs no agents). A new server on the same port then fails with WinError 10048. Check with `netstat -ano | findstr :8002` and stop with `taskkill /PID <pid> /T /F`. `scripts/dev_up.ps1` checks this.
- After `POST /mock/reset` (or restarting the mock) the webhook subscriptions are gone: rerun `scripts.subscribe_webhooks`.
- Streamlit 1.67: use `width="stretch"`, not the deprecated `use_container_width`. `AppTest` (`streamlit.testing.v1`) can drive the dashboard headlessly for checks.
- Pixxi quirks: ids are sometimes strings, `communityId` can be `"null"`, `bedRooms` can be `-1`, listing pages have no page count, and lead activity-log pages use different key names (all handled in `models.py`).

## 7. Open items / next steps

1. **Next: the real evaluation runs** (decide the declared model first; run batch A, check the cost, then B, C and A without M2), then fill the rating sheets (Agent 3 drafts 1-5, Agent 4 relevance) and run `eval.run report`. Harness `--max-calls` replaces raising `LLM_MAX_CALLS_PER_PROCESS` for these runs. Gap 13 (Trace page) was done early as the dashboard story view. Then writing, per the plan, following `plan_to_5_dec.md` and its cut list. The Trace page in the dashboard is gap 13.
1a. Gap 11 (three batches) replaces old step 5. **Ask the user** whether human notes are generated by template (free) or by the LLM (costs credit).
1b. ~~With gap 6, show priority in the dashboard~~: done 29 Nov. (user asked 29 Nov; agreed to do it then): `ui/data.py` `latest_priority(notes)` (newest AI note with `priority_tier`), a "Priority" column in `lead_row` (`🔴 urgent · 3 h` / `🟡 standard · 24 h` / `🟢 low · 72 h` / `—`), a priority badge on note cards in `ui/dashboard.py` (tier, contact window, "baseline" when M2 is off, reassignment-suggested flag), sort urgent first, and tests in `tests/test_dashboard_data.py`.
2. M1 prompt (same text as intake v2) sometimes adds a generic filler question ("any specific amenities?"). Harmless; revisit if the evaluation shows it matters.
3. ~~README §5 Python 3.11~~: fixed to 3.12 on 29 Nov.
4. When a Pixxi **test account with synthetic data only** exists: run the unverified checks listed at the bottom of `docs/api_findings.md`.
5. Update the thesis text per `docs/decisions.md` → "Thesis text to update" (notably: no-PUT is a design choice, not an API limit).
6. ~~Git identity and first commit~~: done (4 commits by 9 Nov).
7. "Second flagged agent" (D6): probably resolved by v4.4 (old Agent 1 and old M1 both became modules); confirm with the user.
9. Proposal Table 3.4 still shows the old stage mix (30/35/20/15); the user fixes it in the documentation chat.
8. Declared LLM for the final evaluation (OpenAI vs Claude) is still open; decide before step 10.

## 8. Session log

### Session 1 — 2026-11-08
- Read the architecture .docx and README. User chose: mock only, Claude (no key yet), accept D3–D5 defaults, step 1 first.
- **Step 1** built: venv, config, GET read tools, simple mock, docs. Installed Git via winget; repo initialised, not committed.
- User shared the official Pixxi API docs. Findings: `PUT /lead/update` exists, reads are POST, header `X-PIXXI-TOKEN`, notes via `addLog/{AppName}`, webhook subscribe API, no signatures. User decided: never PUT, reminders create+read, keep a spec-mirroring mock, then do step 3.
- **Realigned the whole repo with the official API** and **built step 3**. 62 tests pass; live run confirmed AI note events ignored and human note events accepted.
- Added an Authorize button to the mock's /docs page (the user hit 401s), and explained the `X-PIXXI-TOKEN` header and the `/pixxiapi` URL prefix.
- Created this file.

### Session 2 — 2026-11-09
- Migrated from pip to **uv**: `requirements.txt` + `pytest.ini` replaced by `pyproject.toml` (Python 3.12 only, `package = false`, pytest in the `dev` group, `[tool.pytest.ini_options]`) and `uv.lock`.
- User has an OpenAI key (~$5 credit) and no Anthropic key. Decided: provider switchable, dev on `gpt-4.1-mini`, declared evaluation model still open. Added `langchain-openai` and the LLM settings. Checked the key with `scripts/check_llm.py` (1 call, 13 tokens).
- **Built step 4** (user asked for no fake LLM; use the real one):
  - Seed set: 16 leads (11 existing + 5 arrivals), 14 listings, ground truth; deterministic generator; the mock can load it.
  - C7 `LLMService` with versioned prompt files, structured output, call log and spend guard. Agent 1 (facts by code, hypothesis and questions by the LLM, idempotent). Fixed-route LangGraph orchestrator with a checking commit node. `src/main.py` wires receiver → orchestrator.
  - `AgentNote` gained optional `action_items` (questions for the real estate agent); backward compatible.
  - A live run of prompt v1 on the 5 arrivals showed re-asked facts, mortgage questions for a rental lead, and "Studio-1" shown as "1BR". Wrote prompt **v2** (v1 kept) plus a code fix so payment method and investor status are not "missing" for RENT leads. Re-run: all 5 notes good; 910008 correctly flagged as enquiring about a listing above budget.
  - Results: 88 offline tests + 1 live test pass. Demo: 5 notes, 0 forbidden calls, all self-caused webhooks ignored.
  - Total OpenAI spend this session ≈ **$0.01** (one Agent 1 call ≈ $0.0008, about 1.1K tokens).
  - Decisions recorded in `docs/decisions.md` (seed dataset, Agent 1 design, LLM inputs, confirmation prompt, idempotency, orchestrator, prompt versioning, prompt v2, spend control). `data/audit/` added to `.gitignore`.
- Explained the whole thesis in plain language (user asked "explain like I'm a donkey").
- **Built the live dashboard** (user chose Streamlit + simulate buttons): `ui/dashboard.py`, `ui/data.py`, 8 new offline tests (96 total), `scripts/dev_up.ps1`, Streamlit pinned in a `ui` dependency group (`default-groups = ["dev", "ui"]`). Verified end to end on spare ports 8011/8012 with Streamlit `AppTest`: a button click created a lead, Agent 1's note card and questions appeared, the feed showed `ADD_LEADS` accepted and the self-caused `ADD_LEAD_NOTE`/`UPDATE_LEADS` ignored; a human note was accepted with `no_route` (Agent 2 not built yet). Spend for the check ≈ $0.002. Logged LLM spend on this machine so far ≈ **$0.014**.

### Session 3 — 2026-11-29
- Read the new design pack (`CLAUDE.md`, `docs/design/`: design v4.4, gap list, plan to 5 Dec, evaluation batches) and explained the changes to the user: renaming (old Agent 1 → M1, old M1 → M2, agents 1–4), C9 observability, the four-step agent loop with abstain, supervisor orchestrator, three evaluation batches with expected answers written first. Deadline 5 Dec.
- User decided: fake LLM in offline tests (follows the 9 Nov "never call the real model in tests" rule), reuse `LLMService(chat_model=...)`; batch A mix 25/30/20/25 (20 Nov decision); new prompt version instead of editing v1/v2; old `agent_1_intake` notes stay readable.
- Removed the ` (1)` suffix from the `docs/design/` file names so they match `CLAUDE.md`.
- **Gap 1:** `src/agents/intake.py` → `src/modules/profile_bootstrap.py` (`ProfileBootstrap`, `ProfileHypothesis`, `AGENT_ID = "m1_profile_bootstrap"`, `LEGACY_IDS`, `BOOTSTRAP_IDS`); new prompt `m1_profile_bootstrap_v1.md`; fixed route `ADD_LEADS` → M1; dashboard and scripts use the new name. Tests renamed (`test_profile_bootstrap.py`, `test_live_m1.py`).
- **Gap 15 start:** `tests/fakes.py` `FakeChatModel`; new tests for the fake through the real service, an ADD_LEADS → M1 note run with the fake, and old `agent_1_intake` notes still counting as Layer 1. 101 offline tests pass. No LLM spend this session.
- **Gap 14:** README §3 replaced with the pack section (+ terminology and note ids), §4 layout, §5 Python 3.12 and switchable LLM, §8 batch mix 25/30/20/25 and pointer to the gap list, fake-LLM rule; decisions.md rows for batch mix, renaming, fake LLM, and a thesis-text item for Table 3.4.
- User committed gaps 1 and 14 (`762f6a9`). From now on **the user commits; Claude does not commit**.
- **Gap 2 (C9 skeleton):** `trace_events` table in `src/audit/store.py`; `src/observability/` (`Tracer`, `ActorTracer`, traced wrappers, `export.py`); orchestrator creates one tracer per run, hands agents only traced tools and a traced LLM (`run(..., llm=)`), traces route, result (decision/abstain), commit checks, writes, errors, run start/end; trace failure stops the run before any write. 19 new tests in `tests/test_observability.py`; 120 offline tests pass. No LLM spend.
- User committed gap 2 (`2b7ae59`).
- **Gap 3 (supervisor):** `src/orchestrator/policy.py` (rules per agent/module, lazy `RunFacts`), new `src/orchestrator/graph.py` (supervisor loop; M1 first by rule; LLM asked only when there is a choice; refuse/retry/abstain/fallback; step limit 4; each agent once per run), prompt `c4_supervisor_v1.md`, `main.py` passes the LLM as `supervisor_llm`. 20 new tests in `tests/test_supervisor.py`; 140 offline tests pass. Cost per new lead unchanged (one M1 call) until more agents are registered. No LLM spend.
- User committed gap 3 (`b09a6f7`).
- **Gap 4 (agent loop):** `src/agents/loop.py` (`BaseAgent`, `LoopContext`, `ReadOption`, `decision_model`); orchestrator passes `tracer=` to agents; M1 accepts and ignores it. 14 new tests in `tests/test_agent_loop.py`; 154 offline tests pass. No LLM spend.
- User asked whether finishing the gaps means everything is done: no. The gaps build the system and the evaluation tooling; still separate: running batches A/B/C, human rubric scoring (re-engagement 1-5, recommendation relevance), choosing the declared model, thesis writing and Table 3.4 / proposal fixes, slides and demo recording.
- `scripts/dev_up.ps1` now runs `uv run pytest -q` before starting anything (user request); `-SkipTests` switch. Failure path verified (exit 1, no windows).
- User committed gap 4 and the dev_up test step (`2555733`).
- **Gap 7 (M2):** `src/modules/prioritisation.py`, prompt `m2_prioritisation_v1.md`, settings `m2_enabled` / `m2_baseline_window_hours`. 17 new tests in `tests/test_prioritisation.py`; 171 offline tests pass. No LLM spend. Limitation noted: workload = count of active leads (no "queued high-priority" count yet).
- User committed gap 7 (`1512a57`). User chose to keep the build order (gap 5, then gap 6 with the priority display).
- **Gap 5 (Agent 1 Qualification):** `src/agents/qualification.py`, prompt `agent_1_qualification_v1.md`, `src/audit/privacy.py` (`redact`), `BaseAgent.precheck` hook, registered in `src/main.py`, dashboard note form mentions Agent 1 and its cost. 17 new tests in `tests/test_qualification.py`; 188 offline tests pass. No LLM spend. Cost note: a human note in the dashboard now costs about 2 LLM calls (supervisor + Agent 1), about $0.002.
- User committed gap 5 (`bb36d77`). User asked who makes the decisions (answered: code rules at the receiver, rulebook and commit check; GPT in M1, the supervisor's real choices and inside agents, always checked by code) and whether two leads can share an id (no in real Pixxi; duplicates of the same lead are handled by receiver dedup and M1 idempotency; found that the mock's `POST /mock/leads` overwrites a lead when a body carries an existing id: fix offered, user said skip for now).
- **Gap 6 (Agent 2 Scoring):** `src/agents/scoring.py`, prompt `agent_2_scoring_v1.md`, `src/agents/reads.py` (shared reads, Agent 1 now uses them), policy: Agent 2 not on UPDATE_LEADS, `after=agent_1_qualification`; registered in `src/main.py`. Dashboard: Priority column, Urgent-first toggle, priority badge and factors on note cards, sidebar cost text. Tests: 22 in `tests/test_scoring.py`, 5 new in `tests/test_dashboard_data.py`; older tests updated because a new lead now makes a supervisor call (Agent 2 is a real option); live test made tolerant of Agent 2. 215 offline tests pass. No LLM spend. Cost per new lead now about 4 calls (~$0.003).
- User ran the demo and did not see Agent 1/2. Found: (1) Agent 2 did run on 910001, the old demo output hid it; (2) on 910004 gpt-4.1-mini left out the required `reason` twice, so Agent 2 abstained (bug); (3) Agent 1 needs a human note, which the demo never wrote. Then a 404 in the dashboard: lead 910004 only existed in the demo's private mock, not in the dashboard's mock on 8001.
- Fixes: `reason` optional in the loop schema and `SupervisorChoice` (tests added); demo rewritten (route, notes per agent, priority, reminders, calls per agent; `--note`); dashboard note form is a dropdown of existing leads with a clear 404 message. Verified the demo with a fake-LLM dry run (no cost) and the dashboard against the running mock (read-only). 219 offline tests pass.
- User asked whether the project has telemetry: yes, local only (C9 trace_events, llm_calls.jsonl, orchestrator_runs.jsonl, webhook_log, write ledger, audit JSON in each note); nothing is sent to an external service. Recommended keeping it local for the PoC (PDPL, the requirement is met, no time); external export (OpenTelemetry/LangSmith) = future work.
- User committed gap 6 (`8debb1e`).
- **Gap 8 (Agent 3 Re-engagement):** `src/agents/reengagement.py`, prompt `agent_3_reengagement_v1.md`, policy (Agent 3 first on SCHEDULER, no Layer 1 rule), `Orchestrator.sweep()`, `AgentNote.action_heading`, dashboard draft box, registered in `src/main.py`. A bug found by the tests and fixed: AI notes were only counted as AI activity and never read for their content. 28 tests in `tests/test_reengagement.py` + 1 note-format test; 247 offline tests pass. No LLM spend. Agent 3 cannot be triggered from the dashboard yet (gap 10).
- User: the dashboard did not explain the flow; and why was gap 9 skipped? Answered: no good reason (Agent 3 needs the timer to be visible), should have asked; back to the list order after the dashboard. User chose "diagram + story".
- **Dashboard story view:** `ui/story.py` + new first tab "🧭 What's happening" in `ui/dashboard.py` (flow diagram, outcome/writes/GPT calls/cost, numbered plain-English steps from the C9 trace, details toggle, follow-newest toggle, run picker, glossary). Old views kept in "📋 Leads & notes" and "🔧 Technical log". Checked against the user's real trace data (read-only). 8 tests in `tests/test_story.py`.
- Dashboard terminology made professional (user request): Doorbell → C3 Webhook receiver, Manager → C4 Orchestrator / Supervisor (LLM), Timer → C1 Scheduler, Safety check → C4 Commit check, Written to Pixxi → C8 Write client, GPT → LLM, "validation passed/failed", "re-planning", "abstained". Use these names in all user-facing text from now on. 255 offline tests pass.
- User asked whether a note starts Agent 1 (yes, via the supervisor, which usually picks it; also explained the LLM call limit of 50 per process and the setup conditions). Open suggestion, not decided: make Agent 1 first by rule on ADD_LEAD_NOTE (one fewer LLM call). User asked where human notes come from: dashboard form, demo `--note`, the mock fixture note on 900002, and (gap 11) generated batch notes; the seed set has none.
- User committed the dashboard story view (`9c6fd2f`).
- **Gap 9 (Agent 4):** `src/agents/recommendation.py`, prompt `agent_4_recommendation_v1.md`, `Orchestrator.match_new_listing` (ADD_LISTINGS fan-out) + `listing_id` in run state, policy (Agent 4 after Agent 1; first on ADD_LISTINGS; `known_layer`), mock `POST /mock/listings`, dashboard "🏢 New listing published" button, Agent 4 note heading on cards, story/flow for fan-out runs. 21 new tests; 276 offline tests pass. No LLM spend.
- The user removed the LangGraph diagram changes themselves ("forget about langgraph"); it is not in the repo. Do not bring it back unless asked.
- **Gap 10 (C1 Scheduler):** `src/ingest/scheduler.py`; settings `SCHEDULER_ENABLED` (false) / `SCHEDULER_INTERVAL_MINUTES` (1440) in config and `.env.example`; `src/main.py` lifespan + `POST /scheduler/run-now?key=` + `GET /scheduler/status`; `create_receiver(..., lifespan=)`; dashboard sidebar status + "⏰ Run scheduler now"; demo `--sweep` (and `--limit 0` now means no new leads). 9 tests in `tests/test_scheduler.py`; 285 offline tests pass. Fake-LLM dry run of the demo sweep: 11 lead runs, 4 drafts. Restart the servers to get the scheduler endpoints.
- User asked whether new leads, notes and the scheduler can run at the same time: yes (worker thread per webhook, sweep in its own thread). Found and fixed: no per-lead lock (duplicate profiles/scores possible) and unlocked read spacing. Now: per-lead RLock in `Orchestrator.handle` (trace event `lead_lock` when a run waited), read-spacing lock in `PixxiHttp`. 6 tests in `tests/test_concurrency.py` (the duplicate-notes test fails without the lock: 2 profiles, passes with it: 1). User set `LLM_MAX_CALLS_PER_PROCESS=100` (enough for ~15-20 dashboard actions; evaluation needs ~2,000).
- User asked about call/WhatsApp transcripts: no dedicated input (C2 Interaction capture is future work; Pixxi has `callRecordingUrl` audio links and no WhatsApp API); text pasted into Pixxi notes/contact logs is used by Agent 1. User chose to include transcript-style notes in the batches.
- User committed gap 10 (`9a20a92`) and the concurrency fix.
- **Gap 11 (batches):** `data/synthetic/batches.py`, CLI on `generate_seed.py`, `data/synthetic/batches/{A_reference,B_hot,C_quiet}/` written (687 KB). 31 tests in `tests/test_batches.py` (proportions, determinism, recency, notes only for high compliance, every expected Layer 2 provable by Agent 1's quote check, three note styles, no personal data in notes, expected matches within tolerance, all leads load into the mock). 322 offline tests pass. No LLM spend.
- User committed gap 11 (`038f4ad`). User asked: is Agent 3 agentic (yes by the four-point test, dormancy is code on purpose; the evaluation measures how often it reads/re-plans), can cost be zero (a local model via Ollama for development, but the declared evaluation model should stay gpt-4.1-mini per README/proposal; not added), how Agent 4 works without real listings (synthetic listings in Pixxi's schema through the real endpoints; tests the method, not market accuracy; limitation).
- **Gap 12 (harness):** `eval/harness.py`, `eval/metrics.py`, `eval/report.py`, `eval/run.py`, `eval/fake.py`; Agent 2 clock; `lead_update_time_seen` in every AI note + Agent 3 uses it (bug found by the dry run); `.gitignore` for dry-run results. Dry runs (scripted LLM, free): A 378 calls, B 378, C 137, A without M2 302; 0 hard-rule violations; high-intent ≤4 h: 100% with M2 vs 0% without. 13 tests in `tests/test_eval.py` + 3 in `test_reengagement.py`; 335 offline tests pass. No LLM spend.
- **Real evaluation, run 1 (by the user):** batch A `eval/results/20261129T204429Z` complete: 448 calls, $0.28, 14 min, 205 runs, 0 errors, 0 hard-rule violations. Agent 1 precision 96% / recall 74% (target 80%), Agent 2 band 67%, M2 high-intent ≤4 h 0% (n=4, median 6 h), Agent 3 100%/100%, Agent 4 within tolerance 100%, among expected 97%, reverse recall 22% (not yet analysed). Also an incomplete attempt `20261129T203033Z` (155 calls).
- Found from the call log: Agent 1 evidence-field schema too strict (18 failed calls). User chose: stop the second full run (`20261129T213530Z`, stopped after 264 calls, $0.17), fix, re-run. Fixed (`Evidence.field` str + `evidence_ignored`; Agent 3 `personalisation_used` str), 3 regression tests, 338 offline tests pass. Full re-run started (A, B, C, A without M2). Open question from the user: how the M2 4-hour result affects the thesis.
- Real LLM spend so far ≈ $0.60 (development ~$0.05, run attempts ~$0.55).
- **Real evaluation, run 2 (after the fix) = THE RESULTS:** `eval/results/20261129T214604Z/` (A 478 calls $0.30, B 452 $0.29, C 176 $0.11, A without M2 418 $0.28; total 1,524 calls, $0.97, ~47 min; 723 runs with no human input, 0 errors, 0 hard-rule violations). Agent 1 precision 96/98/97%, recall 93/96/94% (target 80% met). Intent 78-96%. Agent 2 score band A 63%, B 45%, C 73% (over-scores medium as high: A 11/31, B 16/25; never under-scores high). M2 high-intent ≤4 h 0% (n=4/4/2), median window 6 h with M2 vs 24 h without (prompt rule "urgent = high intent and a fresh lead"; these leads are weeks old). Agent 3 100% recall, precision, correct abstains. Agent 4 within tolerance 100%, among expected 98/79/94%, Pixxi baseline overlap 79-94%, reverse precision 90/52/75%, reverse recall 12-22% (ground truth `reverse_matches` in `batches._matches` uses only budget and type; Agent 4 also checks area and bedrooms and abstains with those reasons). M1 coverage 100%.
- Real LLM spend total ≈ $1.57 (development ~$0.05, run attempts ~$0.55, run 2 $0.97). Not results: `20261129T203033Z`, `20261129T213530Z` (incomplete). Run 1 `20261129T204429Z` = pre-fix run, reported as such.

## Resume here (state on 30 Nov 2026)
All 15 gaps are done and the real evaluation has run. 338 offline tests pass. Open items, in order:
1. **User: fill the rating sheets** `eval/results/20261129T214604Z/<batch>/rating_sheet.csv` (Agent 3 drafts 1-5, Agent 4 relevant yes/no), then `uv run python -m eval.run report --results eval/results/20261129T214604Z` (no LLM cost).
2. **User decisions still open:**
   - M2 4-hour target: report as a finding (recommended: 4x faster than without M2, target missed because of the "fresh lead" rule, tiny n), or one prompt v2 iteration checked on a practice batch.
   - Agent 2 over-scoring: report as a finding, or a prompt v2 on a practice batch.
   - Agent 4 reverse recall: do not change the ground truth after seeing results (E7); report it with the abstain reasons, optionally add a clearly labelled post-hoc metric that also requires area and bedrooms.
   - Optional: LLM judge as a second rater (gpt-4.1 vs mini), mock request-body logging switch, read interval 0 in mock mode, mock duplicate-lead-id fix (user said skip for now).
3. Then writing up (plan_to_5_dec.md). Any new real LLM run needs the user's go-ahead.

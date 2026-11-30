# Architectural Decision Record

This file walks through the full git history of the project, one commit at a time. For each commit it gives the original commit message, a plain summary of what changed, and the reasoning behind it. It is written for readers who know nothing about the project.

History covered: 18 commits, 9 November 2026 to 30 November 2026, all on branch `feature-opneai-key`.

---

## 1. What this project is, in plain words

**The setting.** Real estate companies in the UAE use a CRM called **Pixxi** to keep track of their *leads*: people who have shown interest in buying or renting a property. Human salespeople ("real estate agents") call these leads, log notes, set reminders and try to close deals.

**The problem.** Leads go cold, notes pile up unread, and it is hard to know who to call first or which property to suggest.

**The idea.** A piece of software (a *middleware*) sits between Pixxi and an AI language model (an *LLM*, here OpenAI's gpt-4.1-mini). It watches what happens in the CRM, thinks about each lead, and writes helpful **notes and reminders** back into Pixxi for the human salespeople to read.

**What it never does.** It never contacts a client, never reassigns a lead to another salesperson, and never edits or deletes anything in Pixxi. It only *adds* notes and reminders, each clearly tagged as written by AI. Humans stay in charge.

**Why it exists.** It is the practical part of a master's thesis. That is why every decision is written down and every action the system takes is logged: an examiner must be able to see exactly what happened and why.

**No real data.** There is no access to a real Pixxi account, so the project uses a fake copy of Pixxi (a *mock*) built from Pixxi's official API documentation, filled with made-up (synthetic) clients.

### Short glossary

| Term | Meaning |
| --- | --- |
| Lead | A potential client in the CRM |
| Real estate agent | A human salesperson |
| Agent (alone) | An AI agent: a piece of software that reads data, reasons with the LLM, and proposes an action or decides to do nothing |
| Module (M1, M2) | A smaller AI helper that does one reasoning job but has no decision loop of its own |
| Layer 1 profile | What we know about a lead from the portal they came from (budget, property type, etc.) |
| Layer 2 profile | What a human salesperson has *confirmed* by talking to the lead, taken from their notes |
| Webhook | A message Pixxi sends when something happens (new lead, new note, new listing) |
| Mock | A fake Pixxi server used for testing |
| Abstain | The AI decides there is nothing useful to do and says why. This counts as a normal, valid result |
| C1 to C9 | The numbered building blocks of the system (see the table below) |

### The building blocks

| ID | Name | Job |
| --- | --- | --- |
| C1 | Scheduler | A timer that wakes the system, e.g. once a day, to look for forgotten leads |
| C3 | Webhook receiver | Receives the messages Pixxi sends |
| C4 | Orchestrator | The coordinator: decides which agent runs, and checks every proposed write before it is sent |
| C5 | Audit store | A small local database (SQLite) that keeps the history |
| C6 | Read tools | The only way to read data from Pixxi |
| C7 | LLM service | The only way to talk to the AI model |
| C8 | Write client | The only way to write to Pixxi: add a note or create a reminder, nothing else |
| C9 | Observability layer | Records every single action with a trace ID, so any run can be followed step by step |

### The four agents and two modules

| Name | What it does |
| --- | --- |
| M1 Profile bootstrap | For a brand-new lead: builds the first profile (Layer 1) and writes a note with questions to confirm |
| Agent 1 Qualification | When a salesperson logs a note: reads it and builds the confirmed profile (Layer 2) |
| Agent 2 Scoring | Gives each lead a score from 0 to 100 and an intent level |
| M2 Response prioritisation | Says how urgent a lead is and within how many hours someone should respond |
| Agent 3 Re-engagement | Finds leads nobody has touched for 30+ days and drafts a message for a human to review and send |
| Agent 4 Property recommendation | Suggests listings that fit a lead's budget, and finds leads that fit a newly published listing |

---

## 2. Timeline at a glance

| # | Date | Commit | Message | In one line |
| --- | --- | --- | --- | --- |
| 1 | 09 Nov | `a2570ae` | Initial commit | Foundation: fake Pixxi, read/write tools, note format, webhook receiver, audit store |
| 2 | 09 Nov | `2fec0fe` | Testing open ai api key | Made the AI provider switchable; chose OpenAI for development |
| 3 | 09 Nov | `7c20529` | Initial leads working by using open ai gpt-4-mini | First working AI agent end to end, plus a synthetic test dataset |
| 4 | 09 Nov | `c210c6e` | added streamlit ui | A live dashboard to watch the system |
| 5 | 29 Nov | `762f6a9` | Agent 1 refactoring | New design (v4.4) adopted; old "Agent 1" renamed to module M1 |
| 6 | 29 Nov | `2b7ae59` | Added observability layer | C9: every action is now traced |
| 7 | 29 Nov | `b09a6f7` | Added gap 3 | Fixed route replaced by a supervisor that chooses agents, with rules in code |
| 8 | 29 Nov | `2555733` | Added Gap 4 and unittests when running power shell script | Shared four-step thinking loop for all agents; tests run before start-up |
| 9 | 29 Nov | `1512a57` | Added Gap 7 Response Prioritisation M2 | M2: urgency and response window |
| 10 | 29 Nov | `bb36d77` | Added Agent 1 Qualification | Agent 1 reads human notes and builds the confirmed profile |
| 11 | 29 Nov | `8debb1e` | Added Agent 2 Scoring and Re prioritisation | Agent 2 scores leads and sets reminders for urgent ones |
| 12 | 29 Nov | `8f39a3b` | Added Gap 8 - Agent 3 Re engagement | Agent 3 drafts messages for dormant leads |
| 13 | 29 Nov | `9c6fd2f` | Added UI changes and storyboard | Dashboard "What's happening" story view |
| 14 | 29 Nov | `895a5f5` | Added Gap 9 - Agent Recommendation | Agent 4 recommends properties |
| 15 | 29 Nov | `d237c85` | Added Gap 10 - scheduler | C1 timer that wakes the system |
| 16 | 29 Nov | `9a20a92` | Added Gap 10 - scheduler (fixed) | Fix for runs happening at the same time |
| 17 | 30 Nov | `038f4ad` | added gap 11 Batches | Three test datasets (100, 50, 50 leads) with expected answers |
| 18 | 30 Nov | `1557692` | Added Gap 12 Evaluation | Evaluation harness that runs the batches and measures results |

The phrase "Gap N" in many messages refers to `docs/design/gap_list.md`, a numbered build list of what was missing compared to the target design. The project was built in that order.

The work happened in two bursts: a first prototype on 9 November (commits 1 to 4), then, after a design review with the thesis supervisor, the full build on 29 and 30 November (commits 5 to 18).

---

## 3. Commit by commit

### 1. `a2570ae` — "Initial commit" (9 Nov)

**What changed:** 47 new files, about 8,700 lines. This is the skeleton of the whole system.

- **Pixxi's official API spec** (`docs/pixxi_openapi.yaml`) saved into the repo as the single source of truth.
- **A fake Pixxi server** (`mock_pixxi/app.py`) that copies the real API's paths, field names and rate limits, with sample leads, listings and activity logs.
- **Read tools** (`src/pixxi/read_tools.py`) and a **write client** (`src/pixxi/write_client.py`) that can only add notes and create reminders.
- **Note format** (`src/audit/note.py`): every AI note is readable text for humans plus one hidden machine line (`-- pixxi-agent-note/1 {json}`) so the system can recognise its own notes later.
- **Webhook receiver** (`src/ingest/webhook_receiver.py`) with a *loop guard*: it ignores events caused by the system's own writes so it does not trigger itself forever.
- **Audit store** (`src/audit/store.py`), settings (`src/config.py`), a decisions log and tests.

**Why:**
- No Pixxi account existed, so a faithful fake was the only way to build and test. Switching to the real Pixxi later is just a settings change.
- Tests check the fake against the official spec, so the fake cannot quietly drift from reality.
- Pixxi *does* allow editing and deleting leads, but the system deliberately never does. Reasons: humans keep authority, editing a lead can reassign it, a partial update can wipe fields, and "add-only" is easy to audit. This is a design choice, not a technical limit.

### 2. `2fec0fe` — "Testing open ai api key" (9 Nov)

**What changed:** settings now let you pick the AI provider (`LLM_PROVIDER=openai|anthropic`) and model. The OpenAI library was added. Tests for the new settings.

**Why:** the plan originally said Claude, but only an OpenAI key with a small budget (about USD 5) was available. Making the provider a setting means no code changes are needed to switch. Development uses `gpt-4.1-mini`: cheap and good at returning structured answers.

### 3. `7c20529` — "Initial leads working by using open ai gpt-4-mini" (9 Nov)

**What changed:** the first time the full chain worked with a real AI model.

- **First agent** (`src/agents/intake.py`, later renamed M1): for a new lead, code works out the hard facts (budget, listing price, whether the price fits the budget within ±10%, missing fields), and the AI interprets them and writes questions for the salesperson to confirm.
- **LLM service** (`src/llm/service.py`): one place for all AI calls, with a cost log, a per-call output cap and a per-process call limit.
- **Versioned prompts** (`src/llm/prompts/agent_1_intake_v1.md`, `_v2.md`). v2 was written after v1's first live run asked silly questions (for example "investment or home?" for a lead already marked as investor).
- **Orchestrator** (`src/orchestrator/graph.py`) as a fixed route: new lead → this agent → check → write.
- **Synthetic dataset** (`data/synthetic/`): 16 made-up leads and 14 listings from a generator with a fixed seed, plus the expected answers.

**Why:**
- *Code computes facts, the AI interprets.* Facts from code are reliable and checkable; the AI adds judgement. The note stores both so a reviewer can see which part came from where.
- *No personal data to the AI.* Name, phone, e-mail, nationality, gender and birthdate are never sent (tested), for privacy law (PDPL) and to avoid bias.
- *Never edit a released prompt.* Each change is a new file, and the version is stored with every note, so the thesis can say exactly which prompt produced which output.
- *Tests never call the real AI*, to keep cost near zero.

### 4. `c210c6e` — "added streamlit ui" (9 Nov)

**What changed:** a web dashboard (`ui/dashboard.py`, `ui/data.py`) showing leads, AI notes, receiver decisions, runs and AI spend, refreshing automatically. A start-up script (`scripts/dev_up.ps1`) launches everything.

**Why:** to make the system visible for development, demos and the thesis defence. The dashboard only reads. Its buttons only talk to the fake Pixxi (add a test lead, add a test note, reset) and are disabled against a real Pixxi.

### 5. `762f6a9` — "Agent 1 refactoring" (29 Nov)

**What changed:** after a supervisor review, the design was updated to **version 4.4** and added to `docs/design/`: the design document, architecture diagrams, build list (`gap_list.md`), time plan to the 5 December deadline, and evaluation plan. A `CLAUDE.md` file with working rules was added.

The code was renamed to match (gap 1): the old "Agent 1 Intake" became **module M1 Profile bootstrap** (`src/modules/profile_bootstrap.py`), with a new prompt file `m1_profile_bootstrap_v1.md`. A fake AI model for tests was added (`tests/fakes.py`).

**Why:**
- The old "agent" had no decision loop of its own, so it is a *module*, not an *agent*. The four real agents were renumbered 1 to 4.
- The old prompt files were kept untouched (released prompts are never edited), so notes from the 9 November runs can still be traced to the prompt that wrote them. Notes with the old ID are still recognised, so no lead gets a second first-note.
- The fake AI lets every test run the real code for free; only the network call is replaced.

### 6. `2b7ae59` — "Added observability layer" (29 Nov)

**What changed:** new folder `src/observability/` (gap 2): a `Tracer` per run, a `trace_events` table in the database, and *wrappers* around the read tools, the AI service and the write client that log every call. An export command dumps one run as JSON.

**Why:** the supervisor required that *every* action be logged so that a wrong action can be found and followed up. Wrappers mean the existing classes did not need rewriting. Agents only get the wrapped versions, so nothing can happen unlogged. If logging fails, the run stops: an unlogged action is not allowed. Logs contain IDs and counts, not client details.

### 7. `b09a6f7` — "Added gap 3" (29 Nov)

**What changed:** the fixed route was replaced by a **supervisor** (gap 3). Rules live in code (`src/orchestrator/policy.py`): which agent may run on which event, what each one needs first, M1 always first for a new lead, each agent at most once per run, at most 4 steps. When more than one agent is allowed, the AI supervisor (prompt `c4_supervisor_v1.md`) picks one and gives a reason. If it picks something not allowed, code refuses.

**Why:** *the AI chooses, code enforces.* Rules such as "never send anything" are facts, not judgement, so they belong in code where they are reliable and testable. The AI is only asked when there is a real choice, which keeps cost down. Every decision is logged with who made it (rule, AI, refused, fallback).

### 8. `2555733` — "Added Gap 4 and unittests when running power shell script" (29 Nov)

**What changed:**
- A shared **four-step loop** for all agents (`src/agents/loop.py`, gap 4): *read* (code gathers basic facts), then up to 4 rounds of *reason* (the AI may ask to read one more item from a menu, propose an action, or abstain), *check* (code validates the proposal; if it fails, the AI is told why and tries again), then *act or abstain*. One retry on an error, then abstain with the reason.
- The start-up script now runs all tests first. If any fail, nothing starts.

**Why:** the thesis defines an agent as *autonomous* only if it chooses what to read, its path is not fixed in advance, it can act or abstain, and it can re-plan. Putting this loop in one base class gives every agent those properties in the same way, and the trace shows each step so autonomy can be measured. The test-first start-up was a user request: a broken build should never reach a demo.

### 9. `1512a57` — "Added Gap 7 Response Prioritisation M2" (29 Nov)

**What changed:** module **M2** (`src/modules/prioritisation.py`). Code computes timing facts (hours since created, days since last human contact, the salesperson's workload). The AI returns a tier (urgent, standard, low), a response window and a reason. Code forces the window to stay inside the tier's range (urgent 1 to 4 h, standard 4 to 24 h, low 24 to 168 h). A switch (`M2_ENABLED=false`) turns M2 off to produce a baseline for comparison.

**Why:** the thesis goal is a response window of 4 hours or less for high-intent leads, compared with a normal 24 to 72 hours. The on/off switch allows a fair "with versus without" comparison. Any reassignment idea stays a suggestion for a human.

Note: gap 7 was built before gaps 5 and 6 because Agents 2 and 3 depend on it.

### 10. `bb36d77` — "Added Agent 1 Qualification" (29 Nov)

**What changed:** **Agent 1** (`src/agents/qualification.py`, gap 5). When a salesperson logs a note, it reads the newest notes and builds the confirmed **Layer 2 profile**: purpose, budget range, flexibility, timeline, financing, intent level. New `src/audit/privacy.py` masks e-mails, phone numbers and the client's name in free-text notes before they reach the AI.

**Why:**
- Every "confirmed" value must come with an **exact quote** that really appears in the notes. Code checks this. If the AI cannot quote it, the value must be "unknown". This stops the AI from inventing facts.
- Fixed categories make the result measurable against expected answers (target: 80% accuracy).
- If there is no new note since last time, the agent stops *before* calling the AI, saving money.

### 11. `8debb1e` — "Added Agent 2 Scoring and Re prioritisation" (29 Nov)

**What changed:** **Agent 2** (`src/agents/scoring.py`, gap 6). Scores each lead 0 to 100 with up to 6 factors and an intent level, using Layer 1 and, when available, Layer 2. It then calls M2 for urgency. For an urgent lead it creates an `[AI]` reminder for the salesperson. The dashboard got a "Priority" column with an "urgent first" toggle. The demo script was expanded.

**Why:**
- Code checks that no scoring factor mentions nationality, gender or similar protected traits, so the anti-bias rule is enforced on every answer, not just requested in the prompt.
- A confirmed (Layer 2) profile carries more weight, because a human confirmed it.
- Agent 2 was set to wait for Agent 1, so the score uses the latest confirmed profile.
- A live demo showed the AI sometimes omitted its "reason" field, which made a valid score get rejected. The reason is now optional and recorded as "no reason given".

### 12. `8f39a3b` — "Added Gap 8 - Agent 3 Re engagement" (29 Nov)

**What changed:** **Agent 3** (`src/agents/reengagement.py`, gap 8). On a timer run it checks whether a lead is **dormant** (more than 30 days with no human activity, computed by code). If so, it drafts a short message and creates a reminder asking the salesperson to review and send it. A sweep function runs one check per active lead.

**Why:**
- The system never contacts a client; a human always reviews and sends.
- "Dormant" is a fact, so code decides it. A lead that is not dormant costs nothing.
- The system's own AI notes must never make a lead look active.
- Code checks the draft: length 40 to 700 characters, no contact details, no protected traits, and every amount must match a real budget or listing price. This stops invented prices in a message a client might read.
- An empty rating field is left in each note for a human to score the draft later (target: 75% rated 4 out of 5 or higher).

### 13. `9c6fd2f` — "Added UI changes and storyboard" (29 Nov)

**What changed:** a new first dashboard tab, **"What's happening"** (`ui/story.py`). Pick a run and see a flow diagram of which parts it went through, the outcome, the writes, the AI calls and their cost, then numbered plain-English steps built from the trace. Labels use the official component names (C1, C3, C4, C8, Agents 1 to 4, M1, M2, "LLM").

**Why:** user feedback that the old dashboard did not show the flow ("I have no clue what is going on"). The story is built only from the trace log, so it shows exactly what was recorded. It also covers the planned trace page (gap 13, done early) and serves as the live demo for the defence.

### 14. `895a5f5` — "Added Gap 9 - Agent Recommendation" (29 Nov)

**What changed:** **Agent 4** (`src/agents/recommendation.py`, gap 9).

- *Forward match:* after a lead is qualified, code lists listings of the right type within ±10% of the budget and ranks them by fit; the AI picks 1 to 3 with reasons, or abstains.
- *Reverse match:* when a new listing is published, code finds active leads that fit and starts one run per lead.
- Pixxi's own matching result is stored as a baseline but **not shown to the AI**, so the comparison stays fair.
- The fake Pixxi got a "publish new listing" endpoint, and the dashboard a button for it.

**Why:** targets of 85% of picks within budget tolerance and 90% judged relevant by a human. Code only allows in-tolerance picks, so the first target is guaranteed by design. Pixxi's own matching is the comparison point.

### 15. `d237c85` — "Added Gap 10 - scheduler" (29 Nov)

**What changed:** **C1 Scheduler** (`src/ingest/scheduler.py`, gap 10): a simple timer that wakes the orchestrator every N minutes (default once a day). A "run now" button in the dashboard and a protected `run-now` web endpoint. Off by default.

**Why:** the timer only wakes the system; the agents do the thinking, which keeps it cheap and testable. It is off by default because each sweep can call the AI and spend money. The run-now endpoint needs the secret key so nobody on the network can trigger paid sweeps.

### 16. `9a20a92` — "Added Gap 10 - scheduler (fixed)" (29 Nov)

**What changed:** a fix for runs happening at the same time. Webhook runs and the scheduler run in parallel threads. Now:
- Runs for the **same lead** take turns (a per-lead lock in `src/orchestrator/graph.py`); runs for different leads still run in parallel. Waiting time is logged.
- The 2-second minimum gap between reads to Pixxi now holds across all threads (`src/pixxi/http.py`).
- New tests in `tests/test_concurrency.py`.

**Why:** with two notes arriving at the same moment, both runs passed the "did I already do this?" check and the lead got two profiles. With the lock it gets one. The read spacing protects Pixxi's limit of 2,000 requests per hour.

### 17. `038f4ad` — "added gap 11 Batches" (30 Nov)

**What changed:** three generated test datasets (`data/synthetic/batches/`, gap 11), each from a fixed seed so they can be regenerated exactly:

| Batch | Leads | Seed | Character |
| --- | --- | --- | --- |
| A_reference | 100 | 101 | A normal mix of leads |
| B_hot | 50 | 202 | Busy market: many new leads, more listings |
| C_quiet | 50 | 303 | Quiet pipeline: half dormant, sparse data, many edge cases |

Each batch has leads, listings, events to replay, and a `ground_truth.json` with the **expected answers**. Human notes come in three styles: plain notes, call summaries and pasted WhatsApp chats, with no personal details.

**Why:**
- AI agents should be tested on several different random sets, not one fixed input (supervisor request).
- The generator first decides what each made-up client wants, then writes the notes from that. So the expected answers exist **before** any agent runs and cannot be tuned to match the AI's output.
- Dormant leads are oversampled so Agent 3 has enough cases to measure.

### 18. `1557692` — "Added Gap 12 Evaluation" (30 Nov)

**What changed:** the **evaluation harness** in `eval/` (gap 12).

- `eval/harness.py` replays a batch through the real system with no human input: new leads, notes, new listings, one scheduler sweep. It saves everything raw.
- `eval/metrics.py` compares the results with the expected answers and gives each number a 95% confidence interval.
- `eval/report.py` writes result tables and a rating sheet for the human scores.
- `eval/fake.py` is a scripted AI for free dry runs that test the harness itself.
- The first real run on batch A was committed (`eval/results/20261129T204429Z/`).
- Two small fixes in the agents: Agent 2 uses the batch's fixed clock (results do not depend on the day the run happens), and every AI note now records the lead's last-update time it saw, so Agent 3 is not fooled into thinking a dormant lead is active.

**Why:** saving raw results separately from scoring means human ratings and metric fixes never need new AI spend. The dry run found a real bug (Agent 3 drafted for a lead that had been active 2 days earlier), which the last-update fix solved.

**First real results on batch A** (448 AI calls, USD 0.28 in total):

| Measure | Result | Target |
| --- | --- | --- |
| Agent 1: confirmed fields correct (precision) | 96.3% | 80% or more |
| Agent 1: expected fields found (recall) | 74.3% | 80% or more |
| Agent 3: dormant leads with a draft | 100% | |
| Agent 3: non-dormant leads correctly left alone | 100% | |
| Agent 4: picks within budget tolerance | 100% | 85% or more |
| Agent 4: reverse matches found (recall) | 22.5% | |
| M2: high-intent leads with a window of 4 h or less | 0% (only 4 cases) | |
| Runs completed without human input | 100% (205 runs) | |
| Hard-rule violations | 0 | 0 |

Human ratings (Agent 3 drafts, Agent 4 relevance) were not yet filled in.

---

## 4. Decisions that run through the whole history

These ideas show up again and again across the commits:

1. **Humans keep authority.** The system only adds tagged notes and reminders. It never contacts clients, reassigns leads, or edits or deletes anything.
2. **Code computes facts, the AI judges.** Budgets, dates, tolerances and rules are computed in code. The AI only interprets and explains, and code checks its answers.
3. **Every action is logged.** From commit 6 on, nothing happens without a trace record. If logging fails, the run stops.
4. **Doing nothing is a valid answer.** Agents abstain with a reason, and code often abstains before calling the AI to save money.
5. **Privacy first.** Personal details are never sent to the AI; free-text notes are masked. All data is synthetic.
6. **Reproducible.** Prompts are versioned and never edited, datasets come from fixed seeds, expected answers are written before agents run, and the evaluation uses a fixed clock.
7. **Cheap.** Output caps, call limits, cost logging, tests that never call the real AI, and the AI only asked when there is a real choice. The whole first evaluation cost under 30 US cents.

## 5. Not in git yet

The folder `eval/results/20261129T213530Z/` exists locally but is not committed. It looks like a later evaluation run. It is not covered above.

For the full reasoning behind each decision, see `docs/decisions.md`. For the target design, see `docs/design/design_v4.4.md`.

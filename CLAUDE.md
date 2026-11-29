# CLAUDE.md

Instructions for the coding assistant working in this repo. The README has the background; this file says what to do now.

## Read first, in this order

1. `docs/design/design_v4.4.md` (what to build)
2. `docs/design/gap_list.md` (build order)
3. `docs/design/plan_to_5_dec.md` (time and cut list)
4. `docs/design/evaluation_batches.md` (what the evaluation needs)
5. `docs/decisions.md` (why things are the way they are)

Where the README or `Agentic AI Middleware Architecture Flow, Rationale and Decisions.docx` disagrees with `docs/design/design_v4.4.md`, the design file wins.

## Deadline

Submission is 5 December 2026. Follow the plan. Do the smallest thing that satisfies the design. Do not add features that are not in the gap list. If something would take more than the plan allows, apply the cut list and say so.

## Names

- Agents: Agent 1 Qualification, Agent 2 Scoring and re-prioritisation, Agent 3 Re-engagement, Agent 4 Property recommendation.
- Modules (not agents): M1 Profile bootstrap, M2 Response prioritisation.
- Components C1 to C9 as in the design file. C9 is the observability layer.
- Human sales staff are "real estate agents". "Agent" alone means an AI agent.
- Layer 1 and Layer 2 are data layers. Architecture levels are "tiers".

## Hard rules (also enforced in code and tested)

- No PUT, PATCH or DELETE to Pixxi. Writes only through `WriteClient.add_note` and `create_reminder`, always tagged.
- Never contact a lead. Never reassign a lead.
- No personal data in LLM prompts. No nationality or gender in scoring.
- Do not invent Pixxi endpoints. Unverified behaviour goes in `mock_pixxi/` and `docs/api_findings.md`.
- Secrets stay in `.env`. Never print or commit keys. Synthetic data only.

## How to build an agent

- Agents extend `BaseAgent` and run the four-step loop: read, reason, check, then act or abstain. Step limit 4.
- Code computes facts (budget checks, recency, tolerance bands). The LLM interprets and explains. Do not ask the LLM for facts that code can compute.
- LLM output is a Pydantic model. Prompts are versioned files in `src/llm/prompts/`. Never edit a released version; add a new one.
- An agent never writes directly. It returns a proposal. C4 runs the commit check and C8 writes.
- Abstaining is a normal result. Return it with a reason.

## Observability (C9) is required

Every read, LLM call, decision, commit check, write, abstain and error must produce a `trace_events` row with the run's trace ID. Agents receive the traced wrappers, never the raw tools. A new tool or step without a trace event is a bug. If logging fails, stop the run.

## Testing

- Tests never call a real model. Use the fake LLM. Real-model tests are marked `live` and run only on request.
- Each new part needs tests, including that hard rules cannot be broken and that actions produce traces.
- Run `uv run pytest` before finishing any task. Keep it green.

## Evaluation

- Three batches (100, 50 and 50 leads) from the generator with fixed seeds. Write the expected answers before running agents.
- Raise `LLM_MAX_CALLS_PER_PROCESS` in `.env` for evaluation runs. Keep total spend under USD 5 and report cost per batch.

## Working agreement

- Work on a feature branch. Never push to main without being asked.
- Short commits with plain messages. After each task, add or update the matching row in `docs/decisions.md` (date, ID, decision, reason).
- Plain wording in docs and comments. No filler.
- If the design file and the code cannot both be right, stop and ask rather than guessing.

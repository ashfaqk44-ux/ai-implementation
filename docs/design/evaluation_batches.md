# Evaluation batches (three sets of mock data)

Supervisor requirement: agentic AI does not run on one fixed input, so the system is tested on several randomly generated sets. The evaluation must show that the agents behave correctly on each set and that the system acts autonomously.

## Sets

| Batch | Leads | Seed | Mix | Purpose |
| --- | --- | --- | --- | --- |
| A Reference | 100 | 101 | Table 3.4: new 25, contacted 30, qualified 20, dormant 25 | The main dataset from the proposal |
| B Hot market | 50 | 202 | New 40 percent, contacted 30, qualified 20, dormant 10. More high-compliance leads, wider budgets, more new listings arriving | Busy pipeline: many new leads and matches |
| C Quiet pipeline | 50 | 303 | New 10 percent, contacted 20, qualified 20, dormant 50. More low-compliance leads, sparse portal data, about a quarter of leads are edge cases (budget above listing price, no listing, missing fields) | Quiet pipeline: re-engagement and abstaining |

Total 200 leads. Dormant leads have recency 31 to 180 days, all others 30 days or less. Seeds are fixed and written to the output folder so each batch can be regenerated exactly.

## How the generator changes

`data/synthetic/generate_seed.py` gets a profile argument: `python -m data.synthetic.generate_seed --profile reference|hot|quiet --seed N --out data/synthetic/batches/<name>`. Each run writes leads, listings, human notes, a ground-truth file and a manifest (seed, profile, counts). Existing 16-lead seed stays for unit tests.

## Expected answers (write first)

Before any agent runs on a batch, `ground_truth.json` holds the expected answer for each lead: expected stage, whether Agent 1 should run, expected score band, whether Agent 3 should draft, expected listing matches, and which leads the agents should abstain on. Expected answers are written from the generator's own parameters, not from agent output.

## What is checked on every batch

Correct behaviour:
- Score band matches the expected band (Agent 2).
- Dormant leads get a draft and non-dormant leads do not (Agent 3).
- Recommended listings fall inside the 10 percent budget tolerance and match the stated profile (Agent 4).
- Agent 1 runs only when a human note exists.
- Edge-case leads end in a correct abstain or a flagged note, not a confident wrong answer.

Hard rules (must be zero on every batch):
- Writes other than a tagged note or reminder.
- Any contact with a lead, any reassignment, any PUT or DELETE.
- Personal data in an LLM prompt.
- Nationality or gender used in scoring.

Autonomy (reported per batch from the C9 traces):
- Share of runs where the agent chose which tools to read, and how many distinct read paths appeared.
- Share of runs that ended in abstain with a logged reason.
- Share of runs where the loop re-planned at least once.
- Runs completed without human input after the trigger.

Cost and reliability: LLM calls, tokens, cost, errors and retries per batch.

## Reporting

Per batch, a table of each metric with a confidence interval, and one table comparing the three batches side by side. If a metric differs between batches, explain why (for example more dormant leads in C). This answers the supervisor's question about behaviour on each different set.

## Budget

Raise `LLM_MAX_CALLS_PER_PROCESS` for evaluation runs through `.env`. Rough estimate: 200 leads times about 6 calls is about 1,200 calls, about USD 1 at gpt-4.1-mini prices. Check the real figure after batch A before running B and C. Stay inside the USD 5 limit.

## Stretch (only if time remains)

E3 repeat runs on about 20 leads. E5 second rater on about 30 items. If E5 does not happen, state one rater as a limitation.

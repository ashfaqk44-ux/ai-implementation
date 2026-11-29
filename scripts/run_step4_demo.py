"""Pipeline demo: new synthetic leads arrive and the agents work on them, with the REAL LLM.

For each new lead: M1 writes the Layer 1 note, then the supervisor may run Agent 2, which
scores the lead and asks M2 for the priority (urgent leads also get a reminder). With
--note, a real estate agent then logs a note on the lead: the supervisor runs Agent 1
(Layer 2 profile from the note) and Agent 2 re-scores.

Important: this script runs its OWN temporary Pixxi (the mock, in memory, inside this
process), loaded with the seed dataset, plus the receiver and orchestrator. Nothing it creates
is visible in the dashboard, which talks to the mock server on port 8001; everything is gone
when the script ends. Use the dashboard (scripts/dev_up.ps1) to work with leads interactively.

Usage:
    uv run python -m scripts.run_step4_demo                    # all 5 arrivals (~$0.015)
    uv run python -m scripts.run_step4_demo --limit 1          # one lead (~$0.003)
    uv run python -m scripts.run_step4_demo --limit 1 --note   # plus a human note (~$0.007)
    uv run python -m scripts.run_step4_demo --lead 910008
    uv run python -m scripts.run_step4_demo --limit 0 --sweep  # only the C1 scheduler sweep (Agent 3)

Logs: eval/runs/llm_calls.jsonl, eval/runs/orchestrator_runs.jsonl, data/audit/writes.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from pydantic import SecretStr

from mock_pixxi.app import create_app as create_mock
from src.audit.note import TRAILER_PREFIX, parse_message
from src.audit.store import MiddlewareStore
from src.config import get_settings
from src.ingest.webhook_receiver import EVENT_SLUGS, callback_path, create_app as create_receiver
from src.llm.service import LLMService
from src.main import build_orchestrator
from src.pixxi.http import PixxiHttp
from src.pixxi.read_tools import ReadTools
from src.pixxi.write_client import WriteClient

SEED_DIR = Path(__file__).resolve().parent.parent / "data" / "synthetic" / "seed"
RECEIVER = "http://receiver.local"
NAMES = {"m1_profile_bootstrap": "M1 Profile bootstrap", "agent_1_qualification": "Agent 1 Qualification",
         "agent_2_scoring": "Agent 2 Scoring", "agent_3_reengagement": "Agent 3 Re-engagement",
         "agent_4_recommendation": "Agent 4 Recommendation", "m2_prioritisation": "M2 Response prioritisation",
         "C4": "C4 Supervisor"}


def human_note_for(lead: dict) -> str:
    """A plausible note a real estate agent might log after a first call, from the lead's portal fields."""
    budget = (lead.get("budget") or "").split("|")
    top = budget[-1] if budget and budget[-1] else None
    amount = f"AED {float(top) / 1e6:.2f}M" if top and float(top) >= 1e6 else (f"AED {top}" if top else "not given")
    if (lead.get("clientType") or "").upper() == "RENT":
        return (f"Called client. Looking to rent, budget up to {amount} per year, wants to move in within "
                "2 months, prefers 4 cheques.")
    pay = {"CASH": "paying cash", "MORTGAGE": "needs a mortgage, pre-approval in progress"}.get(
        (lead.get("payMethod") or "").upper(), "financing not discussed yet")
    return f"Called client. Confirmed budget up to {amount}, {pay}, wants to buy within 3 months."


def show_run(title: str, run: dict, mock_state, llm: LLMService) -> None:
    print(f"\n--- {title}: {run['event']}  ->  {run['outcome']}")
    print("Route: " + (" -> ".join(NAMES.get(a, a) for a in run.get("route") or []) or "no agent ran"))
    if run.get("outcome") != "completed" and run.get("detail"):
        print(f"Detail: {run['detail']}")
    for log in mock_state.logs:
        note = parse_message(log.get("message"))
        if note is not None and note.run_id == run["run_id"]:
            print(f"\n  [{NAMES.get(note.agent_id, note.agent_id)}]")
            for line in log["message"].split(TRAILER_PREFIX)[0].rstrip().splitlines():
                print(f"    {line}")
    for r in mock_state.reminders:
        note = parse_message(r.get("description"))
        if note is not None and note.run_id == run["run_id"]:
            print(f"\n  Reminder for the real estate agent: {r['title']}  (due {r.get('reminder_start_time')})")
    calls: dict[str, list] = defaultdict(list)
    for rec in llm.records:
        if rec.run_id == run["run_id"]:
            calls[rec.agent_id].append(rec)
    if calls:
        parts = [f"{NAMES.get(a, a)} {len(rs)}" + (" (failed)" if not all(r.ok for r in rs) else "")
                 for a, rs in calls.items()]
        cost = sum(r.cost_usd or 0 for rs in calls.values() for r in rs)
        print(f"\n  LLM calls: {', '.join(parts)}  ·  ~${cost:.4f}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=None, help="process only the first N arrivals")
    parser.add_argument("--lead", type=int, action="append", help="process only this lead id (repeatable)")
    parser.add_argument("--note", action="store_true",
                        help="after each new lead, log a human note on it (runs Agent 1, then Agent 2 again)")
    parser.add_argument("--sweep", action="store_true",
                        help="at the end, run the C1 scheduler sweep once (Agent 3 drafts for dormant leads)")
    args = parser.parse_args()

    base = get_settings()
    if base.llm_api_key is None or not base.llm_api_key.get_secret_value().strip():
        print("No LLM API key in .env (OPENAI_API_KEY). Add it and retry.")
        return 1
    secret = "demo-secret"
    settings = base.model_copy(update={"pixxi_base_url": "http://mock.local", "pixxi_token": SecretStr("mock-token"),
                                       "pixxi_min_read_interval": 0, "webhook_secret": SecretStr(secret),
                                       "webhook_public_base_url": RECEIVER})
    # Fresh bookkeeping per demo run, so earlier runs do not trigger the loop guard.
    store = MiddlewareStore(Path(tempfile.mkdtemp()) / "demo.sqlite")

    holder: dict = {}
    receiver = TestClient(create_receiver(settings=settings, store=store,
                                          handler=lambda e: holder["orch"].handle(e, scenario_id="pipeline-demo")))

    def dispatch(url: str, payload: dict) -> None:
        parts = urlsplit(url)
        receiver.post(f"{parts.path}?{parts.query}", json=payload)

    mock_app = create_mock(dispatcher=dispatch, fixtures_dir=SEED_DIR)
    with receiver, TestClient(mock_app) as mock:
        http = PixxiHttp(settings, client=mock)
        llm = LLMService(settings)
        orch = build_orchestrator(settings, store, ReadTools(settings, http=http),
                                  WriteClient(store=store, settings=settings, http=http), llm)
        holder["orch"] = orch
        for event in EVENT_SLUGS.values():
            http.request("POST", "/pixxiapi/webhook/v1/subscribe", kind="write",
                         json={"event": event, "callbackUrl": f"{RECEIVER}{callback_path(event)}?key={secret}"})

        arrivals = json.loads((SEED_DIR / "arrivals.json").read_text(encoding="utf-8"))
        if args.lead:
            arrivals = [a for a in arrivals if a["id"] in args.lead]
        arrivals = arrivals[: args.limit] if args.limit is not None else arrivals
        state = mock_app.state.mock
        print(f"Model: {settings.llm_provider}/{settings.llm_model}   arrivals: {len(arrivals)}"
              f"{'   + a human note on each' if args.note else ''}")
        print("(This demo uses its own temporary Pixxi; nothing here shows up in the dashboard.)")

        for lead in arrivals:
            print("\n" + "=" * 100)
            print(f"Lead {lead['id']} ({lead.get('clientSource')}, {lead.get('clientType')}, "
                  f"budget {(lead.get('budget') or '-').replace('|', '-')})")
            before = len(orch.runs)
            mock.post("/mock/leads", json=lead)  # fires ADD_LEADS
            for run in orch.runs[before:]:
                show_run("New lead", run, state, llm)
            if args.note:
                text = human_note_for(lead)
                print(f"\n>>> Real estate agent logs a note: \"{text}\"")
                before = len(orch.runs)
                mock.post(f"/mock/leads/{lead['id']}/notes", json={"message": text})  # fires ADD_LEAD_NOTE
                for run in orch.runs[before:]:
                    show_run("After the human note", run, state, llm)

        if args.sweep:
            print("\n" + "=" * 100)
            print("C1 Scheduler: one sweep over all active leads (Agent 3 decides which are dormant)")
            sweep_runs = orch.sweep(scenario_id="pipeline-demo")
            drafted = [r for r in sweep_runs if r.get("notes_posted")]
            print(f"{len(sweep_runs)} lead runs; {len(drafted)} draft(s); the others were not dormant, "
                  "not active, or already had a recent draft (no LLM call)")
            for run in drafted:
                show_run(f"Scheduled check, lead {run['lead_id']}", run, state, llm)

        ignored = sum(1 for r in store.webhook_log() if r["decision"] == "ignored")
        tokens_in = sum(r.input_tokens or 0 for r in llm.records)
        tokens_out = sum(r.output_tokens or 0 for r in llm.records)
        failed = sum(1 for r in llm.records if not r.ok)
        print("\n" + "=" * 100)
        print(f"LLM calls: {llm.calls_made}{f' ({failed} failed)' if failed else ''}   "
              f"tokens: {tokens_in} in / {tokens_out} out   estimated cost: ${llm.total_cost():.4f}")
        print(f"Runs: {len(orch.runs)}   notes: {sum(r.get('notes_posted') or 0 for r in orch.runs)}   "
              f"reminders: {len(state.reminders)}")
        print(f"Webhooks: {len(store.webhook_log())} received, {ignored} ignored as self-writes/duplicates")
        print(f"Forbidden PUT/DELETE calls: {len(state.forbidden_calls)}")
    return 0 if all(r["outcome"] in ("completed", "skipped", "no_route") for r in orch.runs) else 1


if __name__ == "__main__":
    sys.exit(main())

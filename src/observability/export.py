"""Export one run's trace as JSON (for the thesis and for debugging).

    uv run python -m src.observability.export --list              # recent runs
    uv run python -m src.observability.export --run <trace id>    # one run as JSON
    uv run python -m src.observability.export --run <id> --out run.json

Reads the SQLite store from STATE_DB in .env (default data/middleware.sqlite), or --db.
Read-only: it never changes the store.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.audit.store import MiddlewareStore
from src.config import get_settings


def export_run(store: MiddlewareStore, trace_id: str) -> dict:
    events = store.trace_events(trace_id)
    return {
        "trace_id": trace_id,
        "events": len(events),
        "errors": sum(1 for e in events if e["kind"] == "error"),
        "llm_calls": sum(1 for e in events if e["kind"] == "llm_call"),
        "cost_usd": round(sum(e["cost_usd"] or 0 for e in events if e["kind"] == "llm_call"), 6),
        "actors": sorted({e["actor"] for e in events}),
        "trace": events,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export C9 traces from the SQLite store.")
    parser.add_argument("--db", type=Path, default=None, help="SQLite file (default: STATE_DB from settings)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", help="trace id (= orchestrator run_id) to export")
    group.add_argument("--list", action="store_true", help="list recent runs")
    parser.add_argument("--out", type=Path, default=None, help="write the JSON to this file instead of stdout")
    args = parser.parse_args(argv)

    db = args.db or get_settings().state_db
    if not Path(db).exists():
        print(f"No store at {db}", file=sys.stderr)
        return 1
    store = MiddlewareStore(db)
    try:
        if args.list:
            for r in store.trace_runs():
                print(f"{r['started']}  {r['trace_id']}  events={r['events']}  errors={r['errors']}")
            return 0
        data = export_run(store, args.run)
        if not data["events"]:
            print(f"No trace events for {args.run}", file=sys.stderr)
            return 1
        text = json.dumps(data, indent=2, ensure_ascii=False)
        if args.out:
            args.out.write_text(text, encoding="utf-8")
            print(f"Wrote {data['events']} events to {args.out}")
        else:
            print(text)
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())

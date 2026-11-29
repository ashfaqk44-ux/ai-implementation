"""Local SQLite store for the middleware's own bookkeeping (not Pixxi data).

- write_ledger: every write the system made to Pixxi. The webhook receiver uses it to
  recognise UPDATE_LEADS events caused by the system's own writes (loop guard).
- webhook_seen: de-duplication keys for incoming webhooks.
- webhook_log: every webhook received and what the receiver decided, with the reason.
- trace_events: every action of C4, the modules and the agents, recorded by C9
  (src/observability/). One trace_id per run (= the orchestrator's run_id).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS write_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    agent_id TEXT,
    run_id TEXT,
    written_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ledger_lead ON write_ledger (lead_id, written_at);
CREATE TABLE IF NOT EXISTS webhook_seen (
    key TEXT PRIMARY KEY,
    received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS webhook_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    event TEXT NOT NULL,
    object_id TEXT,
    decision TEXT NOT NULL,
    reason TEXT NOT NULL,
    payload TEXT
);
CREATE TABLE IF NOT EXISTS trace_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    actor TEXT NOT NULL,
    lead_id INTEGER,
    step INTEGER,
    name TEXT,
    payload TEXT,
    prompt TEXT,
    model TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,
    duration_ms REAL,
    error TEXT,
    scenario_id TEXT
);
CREATE INDEX IF NOT EXISTS ix_trace_run ON trace_events (trace_id, seq);
CREATE INDEX IF NOT EXISTS ix_trace_lead ON trace_events (lead_id);
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MiddlewareStore:
    def __init__(self, path: Path | str = ":memory:"):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)

    # -- write ledger -------------------------------------------------------
    def record_write(self, lead_id: int, kind: str, agent_id: str | None, run_id: str | None,
                     at: datetime | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO write_ledger (lead_id, kind, agent_id, run_id, written_at) VALUES (?,?,?,?,?)",
                (int(lead_id), kind, agent_id, run_id, (at or _now()).isoformat()),
            )

    def wrote_recently(self, lead_id: int, within_seconds: int, now: datetime | None = None) -> bool:
        cutoff = ((now or _now()) - timedelta(seconds=within_seconds)).isoformat()
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM write_ledger WHERE lead_id = ? AND written_at >= ? LIMIT 1",
                (int(lead_id), cutoff),
            ).fetchone()
        return row is not None

    def writes(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM write_ledger ORDER BY id")]

    # -- webhooks -----------------------------------------------------------
    def mark_seen(self, key: str) -> bool:
        """Return True if the key is new (first delivery), False if it is a duplicate."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO webhook_seen (key, received_at) VALUES (?, ?)",
                (key, _now().isoformat()),
            )
            return cur.rowcount == 1

    def log_webhook(self, event: str, object_id: str | None, decision: str, reason: str,
                    payload: dict | None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO webhook_log (received_at, event, object_id, decision, reason, payload) "
                "VALUES (?,?,?,?,?,?)",
                (_now().isoformat(), event, object_id, decision, reason,
                 json.dumps(payload, ensure_ascii=False) if payload is not None else None),
            )

    def webhook_log(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM webhook_log ORDER BY id")]

    # -- trace events (C9) ---------------------------------------------------
    TRACE_COLUMNS = ("trace_id", "seq", "ts", "kind", "actor", "lead_id", "step", "name", "payload", "prompt",
                     "model", "input_tokens", "output_tokens", "cost_usd", "duration_ms", "error", "scenario_id")

    def add_trace_event(self, row: dict) -> None:
        """Insert one trace event. `payload` is stored as JSON. Raises on any database error."""
        values = [row.get(c) for c in self.TRACE_COLUMNS]
        values[self.TRACE_COLUMNS.index("payload")] = json.dumps(row.get("payload"), ensure_ascii=False, default=str)
        with self._lock, self._conn:
            self._conn.execute(
                f"INSERT INTO trace_events ({', '.join(self.TRACE_COLUMNS)}) "
                f"VALUES ({', '.join('?' for _ in self.TRACE_COLUMNS)})",
                values,
            )

    def trace_events(self, trace_id: str | None = None, *, lead_id: int | None = None, actor: str | None = None,
                     kind: str | None = None, errors_only: bool = False, limit: int | None = None) -> list[dict]:
        """Trace events in recording order, filtered; payload parsed back from JSON."""
        where, args = [], []
        for column, value in (("trace_id", trace_id), ("lead_id", lead_id), ("actor", actor), ("kind", kind)):
            if value is not None:
                where.append(f"{column} = ?")
                args.append(value)
        if errors_only:
            where.append("(kind = 'error' OR error IS NOT NULL)")
        sql = "SELECT * FROM trace_events" + (f" WHERE {' AND '.join(where)}" if where else "") + " ORDER BY id"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        with self._lock:
            rows = [dict(r) for r in self._conn.execute(sql, args)]
        for r in rows:
            r["payload"] = json.loads(r["payload"]) if r["payload"] else None
        return rows

    def trace_runs(self, limit: int = 50) -> list[dict]:
        """One row per trace (newest first): id, start time, number of events, errors."""
        with self._lock:
            return [dict(r) for r in self._conn.execute(
                "SELECT trace_id, MIN(ts) AS started, COUNT(*) AS events, "
                "SUM(CASE WHEN kind = 'error' THEN 1 ELSE 0 END) AS errors "
                "FROM trace_events GROUP BY trace_id ORDER BY MIN(id) DESC LIMIT ?", (int(limit),))]

    def close(self) -> None:
        self._conn.close()

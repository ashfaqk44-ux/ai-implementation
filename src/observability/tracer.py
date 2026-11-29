"""C9 Observability: the Tracer (design v4.4, section 5).

One Tracer per run. C4 creates it and hands traced tools to every agent and module, so every
read, LLM call, decision, commit check, write, abstain and error becomes one row in the
`trace_events` table of the SQLite store (C5), under the run's trace id (= run_id).

Rule: an unlogged action is not allowed. If an event cannot be stored, the Tracer raises
TraceError and the run stops; the orchestrator reports the failure.

Payloads are kept short (long strings and lists are cut) and never hold personal data: the
wrappers record ids, counts and the structured LLM output, not lead records.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any, Literal

from src.audit.store import MiddlewareStore

EventKind = Literal["run_start", "read", "llm_call", "decision", "commit_check", "write", "abstain", "error", "run_end"]
EVENT_KINDS: frozenset[str] = frozenset(EventKind.__args__)  # type: ignore[attr-defined]
ORCHESTRATOR = "C4"

MAX_STRING = 500
MAX_ITEMS = 20
MAX_DEPTH = 4


class TraceError(RuntimeError):
    """A trace event could not be recorded. The run must stop."""


def shorten(value: Any, depth: int = 0) -> Any:
    """Make a payload small and JSON-friendly: cut long strings, long lists and deep nesting."""
    if depth > MAX_DEPTH:
        return "..."
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING else value[:MAX_STRING] + f"... (+{len(value) - MAX_STRING} chars)"
    if isinstance(value, dict):
        items = list(value.items())
        out = {str(k): shorten(v, depth + 1) for k, v in items[:MAX_ITEMS]}
        if len(items) > MAX_ITEMS:
            out["..."] = f"+{len(items) - MAX_ITEMS} keys"
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        out = [shorten(v, depth + 1) for v in items[:MAX_ITEMS]]
        if len(items) > MAX_ITEMS:
            out.append(f"... (+{len(items) - MAX_ITEMS} items)")
        return out
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


class Tracer:
    def __init__(self, store: MiddlewareStore, trace_id: str, *, lead_id: int | None = None,
                 scenario_id: str | None = None):
        self.store = store
        self.trace_id = trace_id
        self.lead_id = lead_id
        self.scenario_id = scenario_id
        self.events: list[dict] = []  # what was recorded in this run, in order
        self._seq = 0
        self._lock = threading.Lock()

    def emit(
        self,
        kind: EventKind,
        *,
        actor: str = ORCHESTRATOR,
        name: str | None = None,
        payload: Any = None,
        lead_id: int | None = None,
        step: int | None = None,
        prompt: str | None = None,
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_usd: float | None = None,
        duration_ms: float | None = None,
        error: str | None = None,
    ) -> dict:
        """Record one event. Raises TraceError if it cannot be stored."""
        if kind not in EVENT_KINDS:
            raise TraceError(f"unknown trace event kind {kind!r}")
        with self._lock:
            self._seq += 1
            row = {
                "trace_id": self.trace_id,
                "seq": self._seq,
                "ts": datetime.now(timezone.utc).isoformat(),
                "kind": kind,
                "actor": actor,
                "lead_id": self.lead_id if lead_id is None else int(lead_id),
                "step": step,
                "name": name,
                "payload": shorten(payload),
                "prompt": prompt,
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": cost_usd,
                "duration_ms": None if duration_ms is None else round(duration_ms, 1),
                "error": None if error is None else shorten(error),
                "scenario_id": self.scenario_id,
            }
            try:
                self.store.add_trace_event(row)
            except Exception as exc:  # any storage problem stops the run
                raise TraceError(f"could not record {kind} event for {self.trace_id}: {type(exc).__name__}: {exc}") from exc
            self.events.append(row)
            return row

    def for_actor(self, actor: str) -> "ActorTracer":
        return ActorTracer(self, actor)


class ActorTracer:
    """A Tracer bound to one actor (an agent or module id), with a step counter.

    Each traced tool call by this actor is one step, so the trace shows how many steps the
    actor took (the four-step loop limit of gap 4 is checked against this later).
    """

    def __init__(self, tracer: Tracer, actor: str):
        self.tracer = tracer
        self.actor = actor
        self.step = 0

    @property
    def trace_id(self) -> str:
        return self.tracer.trace_id

    def next_step(self) -> int:
        self.step += 1
        return self.step

    def emit(self, kind: EventKind, **fields: Any) -> dict:
        fields.setdefault("step", self.step or None)
        return self.tracer.emit(kind, actor=self.actor, **fields)

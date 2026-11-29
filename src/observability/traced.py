"""C9 traced wrappers around C6 (read tools), C7 (LLM service) and C8 (write client).

Wrappers, not rewrites: the existing classes stay unchanged. C4 gives agents and modules the
wrapped versions only. Each call records one trace event, with its duration; a failing call
records an `error` event and the original exception is raised again.

TracedReadTools exposes only the read operations in TRACED_READS. Anything else (for example
the raw `http` client) is not reachable through it, so an agent cannot bypass the trace.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from src.agents.base import ReminderRequest
from src.audit.note import AgentNote
from src.llm.service import LLMService, Prompt
from src.observability.tracer import ActorTracer, Tracer
from src.pixxi.models import Page
from src.pixxi.read_tools import ReadTools
from src.pixxi.write_client import WriteClient

# Every read operation of C6 an agent may use. A new read tool must be added here to be usable.
TRACED_READS: frozenset[str] = frozenset({
    "list_leads", "iter_leads", "find_lead",
    "list_activity_logs", "iter_activity_logs",
    "list_listings", "get_listing",
    "list_agents", "list_reminders", "get_matches",
})


def _ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000


def _describe(result: Any) -> dict:
    """What a read returned, as ids and counts only (no personal data in traces)."""
    if result is None:
        return {"found": False}
    if isinstance(result, Page):
        return {"items": len(result.items), "total": result.total,
                "ids": [getattr(i, "id", None) for i in result.items][:20]}
    if isinstance(result, list):
        return {"items": len(result), "ids": [getattr(i, "id", None) for i in result][:20]}
    return {"found": True, "id": getattr(result, "id", None)}


class TracedReadTools:
    """C6 read tools for one actor in one run."""

    def __init__(self, tools: ReadTools, tracer: ActorTracer):
        self._tools = tools
        self._tracer = tracer

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name not in TRACED_READS:
            raise AttributeError(f"{name!r} is not a traced read tool")
        target = getattr(self._tools, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            step = self._tracer.next_step()
            start = time.perf_counter()
            params = {"args": list(args), **kwargs}
            try:
                result = target(*args, **kwargs)
                if name.startswith("iter_"):
                    # Read the whole sequence now, so the event can say what was read and
                    # nothing reaches the agent untraced. The agent still gets an iterator.
                    result = list(result)
            except Exception as exc:
                self._tracer.emit("error", name=name, step=step, payload={"params": params},
                                  duration_ms=_ms(start), error=f"{type(exc).__name__}: {exc}")
                raise
            self._tracer.emit("read", name=name, step=step, duration_ms=_ms(start),
                              payload={"params": params, "result": _describe(result)})
            return iter(result) if name.startswith("iter_") else result

        return call

    def __dir__(self) -> list[str]:
        return sorted(TRACED_READS)


class TracedLLMService:
    """C7 LLM service for one actor in one run. Same `structured` call as LLMService."""

    def __init__(self, llm: LLMService, tracer: ActorTracer):
        self._llm = llm
        self._tracer = tracer

    @property
    def model_name(self) -> str:
        return self._llm.model_name

    @property
    def calls_made(self) -> int:
        return self._llm.calls_made

    def structured(self, prompt: Prompt, variables: dict[str, Any], schema: type, *, run_id: str,
                   agent_id: str, scenario_id: str | None = None):
        step = self._tracer.next_step()
        before = len(self._llm.records)
        start = time.perf_counter()
        inputs = {"variables": sorted(variables), "schema": schema.__name__}
        try:
            parsed, record = self._llm.structured(prompt, variables, schema, run_id=run_id,
                                                  agent_id=agent_id, scenario_id=scenario_id)
        except Exception as exc:
            record = self._llm.records[-1] if len(self._llm.records) > before else None
            self._tracer.emit("error", name="llm.structured", step=step, payload=inputs,
                              prompt=prompt.ref, model=self._llm.model_name,
                              input_tokens=getattr(record, "input_tokens", None),
                              output_tokens=getattr(record, "output_tokens", None),
                              cost_usd=getattr(record, "cost_usd", None),
                              duration_ms=_ms(start), error=f"{type(exc).__name__}: {exc}")
            raise
        self._tracer.emit("llm_call", name="llm.structured", step=step,
                          payload={**inputs, "output": parsed.model_dump(mode="json")},
                          prompt=record.prompt, model=record.model, input_tokens=record.input_tokens,
                          output_tokens=record.output_tokens, cost_usd=record.cost_usd,
                          duration_ms=record.latency_s * 1000)
        return parsed, record


class TracedWriteClient:
    """C8 write client used by C4's commit node. Records one `write` event per post."""

    def __init__(self, writer: WriteClient, tracer: Tracer):
        self._writer = writer
        self._tracer = tracer

    def add_note(self, note: AgentNote) -> None:
        self._write("add_note", self._writer.add_note, note, note.lead_id,
                    {"agent_id": note.agent_id, "summary": note.summary})

    def create_reminder(self, req: ReminderRequest) -> None:
        self._write("create_reminder", self._writer.create_reminder, req, req.lead_id,
                    {"agent_id": req.agent_id, "title": req.marked_title, "start_time": req.start_time})

    def _write(self, name: str, fn: Callable[[Any], None], item: Any, lead_id: int, info: dict) -> None:
        start = time.perf_counter()
        try:
            fn(item)
        except Exception as exc:
            self._tracer.emit("error", name=name, lead_id=lead_id, payload=info, duration_ms=_ms(start),
                              error=f"{type(exc).__name__}: {exc}")
            raise
        self._tracer.emit("write", name=name, lead_id=lead_id, payload=info, duration_ms=_ms(start))

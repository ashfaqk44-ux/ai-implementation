"""C4 Orchestrator: supervisor version (gap 3; design v4.4, D3).

A LangGraph StateGraph:

    start -> supervisor <-> run_agent
               |
               +-> commit -> END        (finish after at least one agent ran)
               +-> END                  (finish with nothing run, or no option for this event)

- start:      finds the agents that may run on this event at all (src/orchestrator/policy.py).
              None -> outcome "no_route", nothing is read and no LLM is called.
- supervisor: picks the next step. Code first applies the hard rules: it removes every option
              a rule forbids, runs an agent first where a rule says so (M1 for a new lead), and
              finishes when nothing is allowed or the step limit is reached. Only when there is
              a real choice does the supervisor LLM choose, among the allowed options or
              "finish". Code checks the answer: anything not allowed is refused and the run
              finishes. If the LLM fails, it is retried once, then the supervisor abstains.
- run_agent:  runs the chosen agent or module with traced tools. An agent error stops the run
              before anything is written.
- commit:     the single audited exit point. Code checks every note and reminder (right lead,
              right agent, AI-tagged) and posts it through the traced write client (C8).

Short-term memory is the run state (lead facts, agents done, their results). Each agent runs
at most once per run.

Observability (C9): one Tracer per run (trace id = run_id). Every supervisor decision (with the
options, the blocked agents and why, the choice, who chose: rule, llm or fallback), every
agent result (decision or abstain), commit check, write and error is a row in `trace_events`.
If a trace event cannot be stored, the run stops with outcome "error".

Every run also appends one row to eval/runs/orchestrator_runs.jsonl.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from src.agents.base import AgentResult
from src.audit.note import AgentNote
from src.audit.store import MiddlewareStore
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMBudgetError, LLMError, LLMService, load_prompt
from src.observability import (
    ORCHESTRATOR,
    ActorTracer,
    TraceError,
    Tracer,
    TracedLLMService,
    TracedReadTools,
    TracedWriteClient,
)
from src.orchestrator.policy import POLICY, SCHEDULER, AgentSpec, RunFacts, candidates, eligible
from src.orchestrator.state import LeadState
from src.pixxi.read_tools import ReadTools
from src.pixxi.write_client import WriteClient

log = logging.getLogger("pixxi.orchestrator")

SUPERVISOR_PROMPT = "c4_supervisor_v1"  # file in src/llm/prompts/
MAX_STEPS = 4  # agent runs per orchestrator run (design v4.4: step limit 4)
FINISH = "finish"


class SupervisorChoice(BaseModel):
    """What the supervisor LLM returns (structured output)."""

    next: str = Field(description='One allowed agent id, or "finish"')
    # Optional: a missing reason must not throw away a valid choice (see src/agents/loop.py).
    reason: str = Field(default="", description="One or two short sentences naming the facts used")


class RunState(TypedDict, total=False):
    run_id: str
    scenario_id: str | None
    event: str
    lead_id: int | None
    listing_id: int | None  # ADD_LISTINGS runs: the new listing (reverse match)
    lead: LeadState
    options: list[str]  # agents that may run on this event at all
    route: list[str]  # agents run so far, in order
    next: str | None  # the supervisor's choice for the next step
    finish_reason: str
    results: dict[str, dict]  # agent_id -> AgentResult (as dict)
    notes_posted: int
    reminders_posted: int
    outcome: str  # completed | no_route | skipped | error
    detail: str


class CommitRuleError(RuntimeError):
    """An agent returned a write that breaks a hard rule; nothing from the run is posted."""


def new_run_id(event: str, lead_id: int | None) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{event.lower()}-{lead_id}-{stamp}-{uuid.uuid4().hex[:6]}"


@dataclass
class _RunContext:
    """Objects one run needs that do not belong in the graph state."""

    tracer: Tracer
    c4: ActorTracer  # C4's own reads and supervisor LLM calls
    facts: RunFacts


def _result_summary(raw: dict) -> dict:
    """An agent's result as the supervisor sees it: summaries and status strings only."""
    result = AgentResult.model_validate(raw)
    return {"notes": [n.summary for n in result.notes], "reminders": len(result.reminders),
            "status": [v for v in result.state_updates.values() if isinstance(v, str)]}


class Orchestrator:
    def __init__(
        self,
        read_tools: ReadTools,
        write_client: WriteClient,
        agents: dict[str, Any],
        run_log: Path | None = None,
        store: MiddlewareStore | None = None,
        supervisor_llm: LLMService | None = None,
        policy: dict[str, AgentSpec] | None = None,
        max_steps: int = MAX_STEPS,
        budget_tolerance: float = 0.10,
    ):
        self.tools = read_tools
        self.budget_tolerance = budget_tolerance  # for the ADD_LISTINGS fan-out (Section 3.12)
        self.writer = write_client
        self.agents = agents
        self.store = store or write_client.store  # C5: where C9 stores the trace
        self.supervisor_llm = supervisor_llm
        self.policy = policy or POLICY
        unknown = set(agents) - set(self.policy)
        if unknown:
            raise ValueError(f"agents without a policy spec: {sorted(unknown)}")
        self.max_steps = max_steps
        self.prompt = load_prompt(SUPERVISOR_PROMPT)
        self.run_log = run_log
        self.runs: list[RunState] = []
        self._ctx: dict[str, _RunContext] = {}
        # One run per lead at a time (runs for different leads stay parallel). Reentrant, so a run
        # whose own write is delivered back in the same thread (in-process tests) does not deadlock.
        self._lead_locks: dict[int, threading.RLock] = {}
        self._lead_locks_guard = threading.Lock()
        self.graph = self._build()

    # -- graph ------------------------------------------------------------------
    def _build(self):
        g = StateGraph(RunState)
        g.add_node("start", self._start)
        g.add_node("supervisor", self._supervisor)
        g.add_node("run_agent", self._run_agent)
        g.add_node("commit", self._commit)
        g.add_edge(START, "start")
        g.add_conditional_edges("start", lambda s: "supervisor" if s.get("options") else END)
        g.add_conditional_edges("supervisor", self._after_supervisor)
        g.add_conditional_edges("run_agent", lambda s: END if s.get("outcome") == "error" else "supervisor")
        g.add_edge("commit", END)
        return g.compile()

    @staticmethod
    def _after_supervisor(state: RunState) -> str:
        if state.get("next"):
            return "run_agent"
        return "commit" if state.get("route") else END

    def _start(self, state: RunState) -> dict:
        ctx = self._ctx[state["run_id"]]
        options = candidates(state["event"], set(self.agents), self.policy)
        if not options or state.get("lead_id") is None:
            detail = f"no agent runs on {state['event']}" if not options else "event has no lead id"
            ctx.tracer.emit("decision", name="supervisor",
                            payload={"options": [], "choice": FINISH, "by": "rule", "reason": detail})
            return {"options": [], "outcome": "no_route", "detail": detail}
        lead: LeadState = {"lead_id": state["lead_id"], "trigger": state["event"]}
        if state.get("listing_id") is not None:
            lead["listing_id"] = state["listing_id"]
        return {"options": options, "lead": lead, "route": [], "results": {}}

    def _supervisor(self, state: RunState) -> dict:
        ctx = self._ctx[state["run_id"]]
        ctx.facts.lead = state["lead"]
        done = state["route"]
        allowed, blocked = eligible(ctx.facts, state["options"], done, self.policy)
        payload: dict[str, Any] = {"options": allowed, "blocked": blocked, "done": done}

        forced = [a for a in allowed if state["event"] in self.policy[a].first_for]
        if len(done) >= self.max_steps:
            choice, by, reason = FINISH, "rule", f"step limit of {self.max_steps} reached"
        elif forced:
            choice, by, reason = forced[0], "rule", f"{forced[0]} runs first on {state['event']}"
        elif not allowed:
            choice, by, reason = FINISH, "rule", "no allowed option left"
        elif self.supervisor_llm is None:
            choice, by, reason = allowed[0], "fallback", "no supervisor LLM configured: first allowed option"
        else:
            choice, by, reason = self._ask_supervisor(state, ctx, allowed, blocked)

        ctx.tracer.emit("decision", name="supervisor", payload={**payload, "choice": choice, "by": by,
                                                                 "reason": reason})
        if choice == FINISH:
            return {"next": None, "finish_reason": reason}
        return {"next": choice}

    def _ask_supervisor(self, state: RunState, ctx: _RunContext, allowed: list[str],
                        blocked: dict[str, str]) -> tuple[str, str, str]:
        """One structured LLM call; one retry on an LLM error, then abstain (finish)."""
        llm = TracedLLMService(self.supervisor_llm, ctx.c4)
        requests = [r for raw in state["results"].values() for r in AgentResult.model_validate(raw).requests]
        variables = {
            "lead": ctx.facts.summary(),
            "options": {a: self.policy[a].description for a in allowed},
            "blocked": blocked or "none",
            "done": {a: _result_summary(r) for a, r in state["results"].items()} or "nothing yet",
            "requests": requests or "none",
        }
        error = ""
        for _attempt in range(2):
            try:
                answer, _ = llm.structured(self.prompt, variables, SupervisorChoice, run_id=state["run_id"],
                                           agent_id=ORCHESTRATOR, scenario_id=state.get("scenario_id"))
            except LLMBudgetError as exc:  # no retry: the limit will not change
                return FINISH, "abstain", f"supervisor LLM not available: {exc}"
            except LLMError as exc:
                error = str(exc)
                continue
            choice = answer.next.strip()
            if choice == FINISH or choice in allowed:
                return choice, "llm", (answer.reason or "").strip() or "no reason given"
            return FINISH, "refused", f"supervisor chose {choice!r}, which is not allowed now; run finishes"
        return FINISH, "abstain", f"supervisor LLM failed twice: {error}"

    def _run_agent(self, state: RunState) -> dict:
        ctx = self._ctx[state["run_id"]]
        agent_id = state["next"]
        lead: LeadState = dict(state["lead"])
        results = dict(state["results"])
        route = [*state["route"], agent_id]
        agent = self.agents[agent_id]
        actor = ctx.tracer.for_actor(agent_id)
        # Agents and modules only ever get the traced tools (C9), never the raw ones.
        tools = TracedReadTools(self.tools, actor)
        llm = TracedLLMService(agent.llm, actor) if getattr(agent, "llm", None) is not None else None
        try:
            result: AgentResult = agent.run(lead, tools, run_id=state["run_id"], tracer=actor,
                                            scenario_id=state.get("scenario_id"), llm=llm)
        except TraceError:
            raise
        except Exception as exc:  # stop the run; nothing is written
            log.exception("agent %s failed on lead %s", agent_id, state["lead_id"])
            actor.emit("error", name="run", error=f"{type(exc).__name__}: {exc}",
                       payload={"stopped": "run stops before any write"})
            return {"route": route, "next": None, "outcome": "error",
                    "detail": f"{agent_id}: {type(exc).__name__}: {exc}"}
        results[agent_id] = result.model_dump(mode="json", by_alias=True)
        lead.update(result.state_updates)
        summary = {"notes": [n.summary for n in result.notes],
                   "reminders": [r.marked_title for r in result.reminders],
                   "state_updates": result.state_updates, "requests": result.requests}
        if result.notes or result.reminders:
            actor.emit("decision", name="result", step=actor.step + 1, payload=summary)
        else:
            reasons = [v for v in result.state_updates.values() if isinstance(v, str)]
            actor.emit("abstain", name="result", step=actor.step + 1,
                       payload={**summary, "reason": "; ".join(reasons) or "no proposal"})
        return {"route": route, "results": results, "lead": lead, "next": None}

    def _commit(self, state: RunState) -> dict:
        lead_id = state["lead_id"]
        tracer = self._ctx[state["run_id"]].tracer
        to_post: list[tuple[str, Any]] = []
        for agent_id, raw in state.get("results", {}).items():
            result = AgentResult.model_validate(raw)
            items = [("note", n) for n in result.notes] + [("reminder", r) for r in result.reminders]
            for kind, item in items:
                info = {"kind": kind, "from": agent_id, "labelled": item.agent_id, "lead_id": item.lead_id}
                try:
                    self._check(item.agent_id, item.lead_id, agent_id, lead_id)
                except CommitRuleError as exc:
                    tracer.emit("commit_check", name="commit_check", payload={**info, "passed": False},
                                error=str(exc))
                    raise
                tracer.emit("commit_check", name="commit_check", payload={**info, "passed": True})
                to_post.append((kind, item))
        writer = TracedWriteClient(self.writer, tracer)
        notes = reminders = 0
        for kind, item in to_post:
            if kind == "note":
                assert isinstance(item, AgentNote) and item.ai_generated is True
                writer.add_note(item)
                notes += 1
            else:
                writer.create_reminder(item)
                reminders += 1
        outcome = "completed" if notes or reminders else "skipped"
        detail = "; ".join(str(v) for v in (state.get("lead") or {}).values() if isinstance(v, str)
                           and v.startswith(("skipped", "bootstrapped")))
        return {"notes_posted": notes, "reminders_posted": reminders, "outcome": outcome,
                "detail": detail or state.get("finish_reason", "")}

    @staticmethod
    def _check(item_agent: str, item_lead: int, agent_id: str, lead_id: int) -> None:
        if item_agent != agent_id:
            raise CommitRuleError(f"{agent_id} returned a write labelled as {item_agent}")
        if int(item_lead) != int(lead_id):
            raise CommitRuleError(f"{agent_id} tried to write to lead {item_lead} during a run for lead {lead_id}")

    # -- entry points --------------------------------------------------------------
    def handle(self, event: WebhookEvent, scenario_id: str | None = None) -> RunState:
        """Webhook receiver handler: run the graph for one accepted event."""
        if event.event == "ADD_LISTINGS" and event.lead_id is None:
            return self.match_new_listing(event, scenario_id=scenario_id)
        run_id = new_run_id(event.event, event.lead_id)
        initial: RunState = {"run_id": run_id, "scenario_id": scenario_id, "event": event.event,
                             "lead_id": event.lead_id, "route": [], "notes_posted": 0, "reminders_posted": 0}
        if event.event == "ADD_LISTINGS" and (event.payload or {}).get("id") is not None:
            initial["listing_id"] = int(event.payload["id"])
        tracer = Tracer(self.store, run_id, lead_id=event.lead_id, scenario_id=scenario_id)
        c4 = tracer.for_actor(ORCHESTRATOR)
        lead = {"lead_id": event.lead_id, "trigger": event.event}
        self._ctx[run_id] = _RunContext(tracer, c4, RunFacts(event.event, lead, TracedReadTools(self.tools, c4)))
        trace_failed = False
        lead_lock = self._lead_lock(event.lead_id)
        locked = False
        try:
            tracer.emit("run_start", name=event.event, payload={"event": event.event, "lead_id": event.lead_id})
            if lead_lock is not None:
                waited = time.perf_counter()
                if not lead_lock.acquire(blocking=False):
                    lead_lock.acquire()  # another run is working on this lead: wait for it to finish
                    tracer.emit("decision", name="lead_lock",
                                payload={"waited_s": round(time.perf_counter() - waited, 2),
                                         "reason": "another run was working on this lead; waited for it to finish"})
                locked = True
            final: RunState = self.graph.invoke(initial)
            if final.get("outcome") is None:  # supervisor finished before any agent ran
                final = {**final, "outcome": "skipped", "detail": final.get("finish_reason", "")}
        except CommitRuleError as exc:
            final = {**initial, "outcome": "error", "detail": f"commit refused: {exc}"}
        except TraceError as exc:  # logging failed: the run stops and the failure is reported
            log.error("run %s stopped: %s", run_id, exc)
            final = {**initial, "outcome": "error", "detail": f"trace failed: {exc}"}
            trace_failed = True
        finally:
            if locked:
                lead_lock.release()
            self._ctx.pop(run_id, None)
        if not trace_failed:
            try:
                tracer.emit("run_end", name=final.get("outcome"),
                            payload={k: final.get(k) for k in ("outcome", "detail", "route", "notes_posted",
                                                               "reminders_posted")})
            except TraceError as exc:
                final = {**final, "outcome": "error", "detail": f"trace failed: {exc}"}
        self.runs.append(final)
        self._log(final)
        log.info("run %s %s lead=%s -> %s %s", run_id, event.event, event.lead_id,
                 final.get("outcome"), final.get("detail", ""))
        return final

    def sweep(self, scenario_id: str | None = None) -> list[RunState]:
        """A timer run (C1 calls this; gap 10 adds the timer): one SCHEDULER run per ACTIVE lead.

        The sweep itself is traced under its own trace id (actor C1): the lead list it read and how
        many runs it started. Each lead's run is an ordinary traced run, in which Agent 3 decides
        (code first) whether the lead is dormant.
        """
        if not candidates(SCHEDULER, set(self.agents), self.policy):
            return []
        sweep_id = new_run_id(SCHEDULER, "all")
        tracer = Tracer(self.store, sweep_id, scenario_id=scenario_id)
        c1 = tracer.for_actor("C1")
        tracer.emit("run_start", name=SCHEDULER, actor="C1", payload={"event": SCHEDULER, "sweep": True})
        leads = list(TracedReadTools(self.tools, c1).iter_leads(status="ACTIVE"))
        tracer.emit("decision", name="sweep", actor="C1",
                    payload={"active_leads": len(leads), "lead_ids": [l.id for l in leads]})
        runs = [self.handle(WebhookEvent(event=SCHEDULER, payload={}, lead_id=l.id), scenario_id=scenario_id)
                for l in leads]
        tracer.emit("run_end", name="completed", actor="C1",
                    payload={"runs": len(runs), "notes_posted": sum(r.get("notes_posted") or 0 for r in runs),
                             "errors": sum(1 for r in runs if r.get("outcome") == "error")})
        return runs

    def match_new_listing(self, event: WebhookEvent, scenario_id: str | None = None) -> RunState:
        """ADD_LISTINGS fan-out (reverse match): find the leads a new listing could suit, by code,
        and start one ADD_LISTINGS run per lead, in which Agent 4 decides.

        Candidate leads: ACTIVE, the listing type suits the lead (RENT for tenants, NEW/SELL for
        buyers), and the price is within the budget tolerance of the lead's portal budget. The
        fan-out is traced under its own trace id (actor C4).
        """
        from src.agents.recommendation import listing_types_for  # local: agents import the orchestrator state

        listing_id = (event.payload or {}).get("id")
        trace_id = new_run_id("ADD_LISTINGS", f"listing{listing_id}")
        summary: RunState = {"run_id": trace_id, "scenario_id": scenario_id, "event": event.event, "lead_id": None,
                             "listing_id": listing_id, "route": [], "notes_posted": 0, "reminders_posted": 0}
        if listing_id is None or not candidates("ADD_LISTINGS", set(self.agents), self.policy):
            return {**summary, "outcome": "no_route", "detail": "no listing id or no agent for ADD_LISTINGS"}
        tracer = Tracer(self.store, trace_id, scenario_id=scenario_id)
        c4 = tracer.for_actor(ORCHESTRATOR)
        tracer.emit("run_start", name="ADD_LISTINGS",
                    payload={"event": "ADD_LISTINGS", "listing_id": listing_id, "fan_out": True})
        tools = TracedReadTools(self.tools, c4)
        try:
            listing = tools.get_listing(int(listing_id))
        except Exception as exc:  # listing withdrawn before we looked
            tracer.emit("error", name="get_listing", error=f"{type(exc).__name__}: {exc}")
            tracer.emit("run_end", name="error", payload={"runs": 0, "fan_out": True})
            return {**summary, "outcome": "error", "detail": f"listing {listing_id} not readable"}
        tol, price = self.budget_tolerance, listing.price
        matched = []
        for lead in tools.iter_leads(status="ACTIVE"):
            if price is None or lead.budget_max is None or (listing.listingType or "") not in listing_types_for(lead.clientType):
                continue
            if (lead.budget_min or 0) * (1 - tol) <= price <= lead.budget_max * (1 + tol):
                matched.append(lead.id)
        tracer.emit("decision", name="fan_out",
                    payload={"listing_id": listing_id, "price_aed": price, "listing_type": listing.listingType,
                             "tolerance": tol, "candidate_leads": matched,
                             "reason": "ACTIVE leads whose budget (± tolerance) and type fit the listing"})
        runs = [self.handle(WebhookEvent(event="ADD_LISTINGS", payload=event.payload, lead_id=lead_id),
                            scenario_id=scenario_id) for lead_id in matched]
        notes = sum(r.get("notes_posted") or 0 for r in runs)
        tracer.emit("run_end", name="completed",
                    payload={"runs": len(runs), "notes_posted": notes, "fan_out": True,
                             "errors": sum(1 for r in runs if r.get("outcome") == "error")})
        return {**summary, "outcome": "completed" if runs else "skipped", "notes_posted": notes,
                "detail": f"{len(matched)} candidate lead(s), {notes} recommendation note(s)"}

    def _lead_lock(self, lead_id: int | None) -> threading.RLock | None:
        if lead_id is None:
            return None
        with self._lead_locks_guard:
            return self._lead_locks.setdefault(int(lead_id), threading.RLock())

    def _log(self, final: RunState) -> None:
        if self.run_log is None:
            return
        self.run_log.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **{k: final.get(k) for k in ("run_id", "scenario_id", "event", "lead_id", "route", "outcome",
                                         "detail", "notes_posted", "reminders_posted")},
        }
        with self.run_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

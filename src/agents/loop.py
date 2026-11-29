"""The agent loop shared by Agents 1 to 4 (gap 4; design v4.4, section 3).

Every agent runs the same short loop, at most MAX_STEPS times:

    perceive (code)  ->  [ reason (LLM)  ->  read more | propose | abstain ]  x up to 4
                                              |           |
                                         read via the    check (code)
                                         agent's menu    -> ok: act (build notes/reminders)
                                                         -> problems: tell the LLM, re-plan

- perceive: the facts the agent always needs, read and computed by code. precheck may then
            abstain at once when code already knows there is nothing to do (no LLM call).
- reason:   the LLM sees the facts, what it has read so far, the read menu, earlier attempts
            and the steps left, and chooses: read one more thing, propose, or abstain.
            The agent therefore chooses what to read, and its path is not fixed in advance.
- check:    code checks the proposal against facts it can compute (budget tolerance, dormancy,
            the hard rules). Problems go back to the LLM, which can re-plan.
- act:      turns an accepted proposal into notes and reminders. Nothing is written here:
            the orchestrator (C4) runs its commit check and posts through C8.

Abstaining is a normal result and always carries a reason. An LLM or HTTP error is retried
once; a second failure ends the run in an abstain with the error as the reason. Reaching the
LLM spend limit abstains at once. A trace failure (TraceError) is never turned into an
abstain: it stops the whole run, because an unlogged action is not allowed.

Each loop step is recorded as a `decision` event (actor = the agent) when C4 passes a tracer.
Subclasses define the proposal model, the read menu, the prompt and the four hooks.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, create_model

from src.agents.base import AgentResult
from src.llm.service import PROMPTS_DIR, LLMBudgetError, LLMService, Prompt, load_prompt
from src.observability.tracer import TraceError

MAX_STEPS = 4

P = TypeVar("P", bound=BaseModel)


@dataclass(frozen=True)
class ReadOption:
    """One thing an agent may choose to read. `fn(tools, ctx, **args)` returns JSON-friendly
    data for the LLM. It must leave out personal data (names, phone, e-mail, nationality,
    gender, birthdate, the assigned agent's details)."""

    description: str
    fn: Callable[..., Any]


@dataclass
class LoopContext:
    """Short-term memory of one agent run."""

    state: dict[str, Any]
    tools: Any  # traced read tools
    llm: Any  # traced LLM service
    run_id: str
    scenario_id: str | None
    tracer: Any = None  # ActorTracer, or None outside the orchestrator
    facts: dict[str, Any] = field(default_factory=dict)  # from perceive (code)
    observations: dict[str, Any] = field(default_factory=dict)  # reads the agent chose
    history: list[dict[str, Any]] = field(default_factory=list)  # earlier loop steps and feedback
    step: int = 0

    @property
    def lead_id(self) -> int:
        return int(self.state["lead_id"])


def decision_model(proposal: type[BaseModel], name: str) -> type[BaseModel]:
    """The structured-output schema of the reason step for one agent: what to do next, plus
    the agent's own proposal model when it proposes.

    `reason` comes right after `action` and is optional: models fill fields in order, and a
    missing reason must not throw away an otherwise valid answer (seen with gpt-4.1-mini,
    which does not always fill every field under non-strict function calling)."""
    return create_model(
        name,
        action=(Literal["read", "propose", "abstain"],
                Field(description="read: read one more item from the menu; propose: give the proposal; "
                                  "abstain: do nothing (say why)")),
        reason=(str, Field(default="", description="One or two short sentences: why this action")),
        read=(str | None, Field(default=None, description="Menu item to read, when action is read")),
        read_args=(dict[str, Any], Field(default_factory=dict, description="Arguments for the read, if any")),
        proposal=(proposal | None, Field(default=None, description="The proposal, when action is propose")),
    )


NO_REASON = "no reason given"


class BaseAgent(Generic[P]):
    """Subclass and set agent_id, Proposal, PROMPT_NAME and read_menu; implement act()."""

    agent_id: ClassVar[str]
    Proposal: ClassVar[type[BaseModel]]
    PROMPT_NAME: ClassVar[str]
    read_menu: ClassVar[dict[str, ReadOption]] = {}
    max_steps: ClassVar[int] = MAX_STEPS
    prompts_dir: ClassVar[Path] = PROMPTS_DIR  # tests point this at their own prompt files

    def __init__(self, llm: LLMService | None = None, settings: Any = None):
        self.llm = llm
        self.settings = settings
        self.prompt: Prompt = load_prompt(self.PROMPT_NAME, self.prompts_dir)
        self._schema = decision_model(self.Proposal, f"{type(self).__name__}Decision")

    # -- hooks for subclasses ----------------------------------------------------------
    def perceive(self, ctx: LoopContext) -> None:
        """Read and compute the facts the agent always needs into ctx.facts. Default: none."""

    def precheck(self, ctx: LoopContext) -> str | None:
        """After perceive: a reason to abstain without asking the LLM (for example, nothing new
        since the last run), or None to continue. Default: continue."""
        return None

    def prompt_variables(self, ctx: LoopContext) -> dict[str, Any]:
        """Variables for the agent's prompt. The default covers the loop placeholders:
        $facts, $observations, $read_menu, $history, $steps_left."""
        return self.loop_variables(ctx)

    def check(self, ctx: LoopContext, proposal: P) -> list[str]:
        """Code checks on a proposal. Return problems (empty list = accepted)."""
        return []

    def act(self, ctx: LoopContext, proposal: P, reason: str) -> AgentResult:
        """Turn an accepted proposal into notes and reminders (nothing is written here)."""
        raise NotImplementedError

    # -- the loop --------------------------------------------------------------------
    def run(self, state: dict[str, Any], tools: Any, *, run_id: str, scenario_id: str | None = None,
            llm: Any = None, tracer: Any = None) -> AgentResult:
        ctx = LoopContext(state=dict(state), tools=tools, llm=llm or self.llm, run_id=run_id,
                          scenario_id=scenario_id, tracer=tracer)
        failed = self._retry(lambda: self.perceive(ctx), ctx, "perceive")
        if failed:
            return self._abstain(ctx, failed)
        early = self.precheck(ctx)
        if early:  # code already knows there is nothing to do: no LLM call
            return self._abstain(ctx, early)
        while ctx.step < self.max_steps:
            ctx.step += 1
            decision: Any = None

            def reason() -> None:
                nonlocal decision
                decision = self.reason(ctx)

            failed = self._retry(reason, ctx, "reason")
            if failed:
                return self._abstain(ctx, failed)

            if decision.action == "abstain":
                return self._abstain(ctx, (decision.reason or "").strip() or NO_REASON)

            if decision.action == "read":
                feedback = self._read(ctx, decision)
                self._record(ctx, "read", decision.reason, read=decision.read, args=decision.read_args,
                             feedback=feedback)
                continue

            proposal = decision.proposal
            if proposal is None:
                self._record(ctx, "propose", decision.reason, problems=["action was propose but no proposal given"])
                continue
            problems = self.check(ctx, proposal)
            self._record(ctx, "propose", decision.reason, proposal=proposal.model_dump(mode="json"),
                         problems=problems)
            if not problems:
                result = self.act(ctx, proposal, (decision.reason or "").strip() or NO_REASON)
                result.state_updates.setdefault(self.agent_id, "acted")
                result.state_updates.setdefault(f"{self.agent_id}_steps", ctx.step)
                return result
        return self._abstain(ctx, f"step limit of {self.max_steps} reached without an accepted proposal")

    def reason(self, ctx: LoopContext) -> Any:
        """One structured LLM call. Subclasses rarely override this."""
        if ctx.llm is None:
            raise RuntimeError(f"{self.agent_id} has no LLM service")
        decision, _ = ctx.llm.structured(self.prompt, self.prompt_variables(ctx), self._schema,
                                         run_id=ctx.run_id, agent_id=self.agent_id, scenario_id=ctx.scenario_id)
        return decision

    def loop_variables(self, ctx: LoopContext) -> dict[str, Any]:
        return {
            "facts": ctx.facts or "none",
            "observations": ctx.observations or "nothing read yet",
            "read_menu": {name: opt.description for name, opt in self.read_menu.items()} or "nothing to read",
            "history": ctx.history or "this is the first step",
            "steps_left": self.max_steps - ctx.step,
        }

    # -- helpers ----------------------------------------------------------------------
    def _read(self, ctx: LoopContext, decision: Any) -> str:
        name = (decision.read or "").strip()
        option = self.read_menu.get(name)
        if option is None:
            return f"{name!r} is not on the read menu; choose one of {sorted(self.read_menu)}"
        key = name if not decision.read_args else f"{name}({json.dumps(decision.read_args, sort_keys=True)})"
        if key in ctx.observations:
            return f"{key} was already read; its result is in observations"
        result: list[Any] = []
        failed = self._retry(lambda: result.append(option.fn(ctx.tools, ctx, **decision.read_args)), ctx, f"read {name}")
        if failed:
            ctx.observations[key] = {"error": failed}
            return f"read failed: {failed}"
        ctx.observations[key] = result[0]
        return "ok"

    def _retry(self, fn: Callable[[], None], ctx: LoopContext, what: str) -> str | None:
        """Run fn; retry once on error. Returns None on success, else the abstain reason."""
        error = ""
        for _attempt in range(2):
            try:
                fn()
                return None
            except TraceError:
                raise  # never hide a logging failure
            except LLMBudgetError as exc:
                return f"{what}: LLM spend limit reached: {exc}"
            except Exception as exc:  # LLM or HTTP error
                error = f"{type(exc).__name__}: {exc}"
        return f"{what} failed twice: {error}"

    def _record(self, ctx: LoopContext, action: str, reason: str, **details: Any) -> None:
        entry = {"step": ctx.step, "action": action, "reason": (reason or "").strip() or NO_REASON, **details}
        ctx.history.append(entry)
        if ctx.tracer is not None:
            ctx.tracer.emit("decision", name="loop", payload=entry)

    def _abstain(self, ctx: LoopContext, reason: str) -> AgentResult:
        if ctx.tracer is not None:
            ctx.tracer.emit("decision", name="loop", payload={"step": ctx.step, "action": "abstain", "reason": reason})
        return AgentResult(state_updates={self.agent_id: f"abstained: {reason}", f"{self.agent_id}_steps": ctx.step})

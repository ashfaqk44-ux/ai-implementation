"""C4 rules enforced by code (design v4.4, D3: the supervisor LLM chooses, code enforces).

Each agent or module has a spec: which events it may run on and which facts must hold first.
The supervisor may only choose among the options this file allows; anything else is refused.
These rules are facts, not judgments (for example "Agent 1 needs a human note"), so they live
in code where they are reliable, testable and auditable, not in the prompt.

Specs for agents that are not built yet are listed so the rules are written down in one place.
An agent only becomes an option once it is registered with the orchestrator.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from src.audit.note import parse_message

SCHEDULER = "SCHEDULER"  # trigger name for runs started by the timer (C1, gap 10)


class RunFacts:
    """Facts about the lead that rules need, read lazily (only when a rule asks) through the
    traced read tools of C4, so every read is in the trace and no read happens without need."""

    def __init__(self, event: str, lead: dict[str, Any], tools: Any):
        self.event = event
        self.lead = lead  # run state: updated with each agent's state_updates
        self._tools = tools

    @cached_property
    def _notes(self) -> list:
        return list(self._tools.iter_activity_logs(self.lead["lead_id"], log_type="Note"))

    @cached_property
    def human_notes(self) -> int:
        """Notes written by people (AI-tagged notes do not count)."""
        return sum(1 for log in self._notes if parse_message(log.message) is None)

    @property
    def layer(self) -> int:
        """Data layer known in this run: 2 if a confirmed profile exists, 1 after M1, else 0."""
        return int(self.lead.get("layer") or 0)

    @property
    def has_layer1_note(self) -> bool:
        """True after M1 ran in this run, or if an earlier M1 note (or old agent_1_intake note) exists."""
        return self.layer >= 1 or self._logged_layer1

    @cached_property
    def _logged_layer1(self) -> bool:
        from src.modules.profile_bootstrap import BOOTSTRAP_IDS

        return any((n := parse_message(log.message)) is not None and n.agent_id in BOOTSTRAP_IDS
                   for log in self._notes)

    @property
    def known_layer(self) -> int:
        """Like `layer`, but also counts profiles from earlier runs (Agent 1 / M1 notes in Pixxi).
        Reads the activity log, so only rules that need it use it."""
        if self.layer >= 2:
            return self.layer
        return max(self.layer, self._logged_layer)

    @cached_property
    def _logged_layer(self) -> int:
        from src.modules.profile_bootstrap import BOOTSTRAP_IDS

        ids = {n.agent_id for log in self._notes if (n := parse_message(log.message)) is not None}
        return 2 if "agent_1_qualification" in ids else (1 if ids & BOOTSTRAP_IDS else 0)

    def summary(self) -> dict[str, Any]:
        """What the supervisor is told about the lead: facts only, no personal data."""
        return {"event": self.event, "lead_id": self.lead.get("lead_id"), "layer": self.layer}


Rule = Callable[[RunFacts], str | None]  # returns None if allowed, else the reason it is not


def needs_human_note(f: RunFacts) -> str | None:
    return None if f.human_notes > 0 else "needs at least one human-written note"


def needs_layer1(f: RunFacts) -> str | None:
    return None if f.has_layer1_note else "needs a Layer 1 profile (M1) first"


def needs_layer2_unless_new_listing(f: RunFacts) -> str | None:
    if f.event == "ADD_LISTINGS":
        return None  # reverse match: Layer 1 is enough
    return None if f.known_layer >= 2 else "forward match needs a Layer 2 profile (Agent 1) first"


@dataclass(frozen=True)
class AgentSpec:
    agent_id: str
    description: str  # what the supervisor reads about this option
    events: frozenset[str]  # triggers it may run on
    rules: tuple[Rule, ...] = ()
    first_for: frozenset[str] = field(default_factory=frozenset)  # events where code runs it first, no LLM
    after: tuple[str, ...] = ()  # agents that must run first in this run when they are allowed


POLICY: dict[str, AgentSpec] = {s.agent_id: s for s in (
    AgentSpec("m1_profile_bootstrap",
              "M1 Profile bootstrap: builds the Layer 1 profile of a new lead and a first note with questions.",
              events=frozenset({"ADD_LEADS"}), first_for=frozenset({"ADD_LEADS"})),
    AgentSpec("agent_1_qualification",
              "Agent 1 Qualification: turns human-written notes into a confirmed Layer 2 profile.",
              events=frozenset({"ADD_LEAD_NOTE"}), rules=(needs_human_note,)),
    AgentSpec("agent_2_scoring",
              "Agent 2 Scoring and re-prioritisation: scores the lead from Layer 1, re-scores when Layer 2 "
              "appears, and asks M2 for priority and contact window.",
              # Not on UPDATE_LEADS: Pixxi may fire it with every note (mock: worst case), which
              # would start a second run and a second supervisor call for the same note.
              events=frozenset({"ADD_LEADS", "ADD_LEAD_NOTE"}), rules=(needs_layer1,),
              after=("agent_1_qualification",)),  # score the confirmed profile, not the old one
    AgentSpec("agent_3_reengagement",
              "Agent 3 Re-engagement: for a dormant lead, drafts a message for a human to send.",
              # Runs first by rule on a timer run (that is what the run is for), so no supervisor
              # LLM call per lead. No Layer 1 rule: older leads have no M1 note but can be dormant.
              # Agent 3 checks dormancy itself (code, in its precheck) and abstains if not dormant.
              events=frozenset({SCHEDULER}), first_for=frozenset({SCHEDULER})),
    AgentSpec("agent_4_recommendation",
              "Agent 4 Property recommendation: matches the lead to listings within the budget tolerance "
              "(forward), or a new listing to leads (reverse).",
              # ADD_LISTINGS: C4 first finds the leads whose budget fits (fan-out), then one run per lead in
              # which Agent 4 runs first by rule (that is what the run is for; no supervisor call).
              events=frozenset({"ADD_LEAD_NOTE", "ADD_LISTINGS"}), rules=(needs_layer2_unless_new_listing,),
              first_for=frozenset({"ADD_LISTINGS"}), after=("agent_1_qualification",)),
)}


def candidates(event: str, registered: set[str], policy: dict[str, AgentSpec] = POLICY) -> list[str]:
    """Agents that may run on this event at all (no reads needed). Policy order is kept."""
    return [a for a, spec in policy.items() if a in registered and event in spec.events]


def eligible(facts: RunFacts, options: list[str], done: list[str],
             policy: dict[str, AgentSpec] = POLICY) -> tuple[list[str], dict[str, str]]:
    """Split options into allowed now and blocked (with the reason). Each agent runs once per run."""
    allowed, blocked = [], {}
    for agent_id in options:
        if agent_id in done:
            continue
        reason = next((r for rule in policy[agent_id].rules if (r := rule(facts)) is not None), None)
        if reason is None:
            allowed.append(agent_id)
        else:
            blocked[agent_id] = reason
    # Ordering rule: an agent waits while an agent it must follow is still allowed and not done.
    for agent_id in list(allowed):
        waiting_for = [a for a in policy[agent_id].after if a in allowed]
        if waiting_for:
            allowed.remove(agent_id)
            blocked[agent_id] = f"waits for {', '.join(waiting_for)} to run first"
    return allowed, blocked

"""Turn C9 trace events into a plain-English story and a flow diagram for the dashboard.

Read-only: opens the middleware's SQLite store (`trace_events`, written by src/observability)
in read-only mode. No Streamlit here, so it can be tested.

One run = one trace (trace id = the orchestrator's run_id): everything that happened because of
one Pixxi webhook (a new lead, a note logged) or one scheduled check.

Wording uses the component names of design v4.4 (C1 Scheduler, C3 Webhook receiver, C4
Orchestrator with its supervisor and commit check, C8 Write client, Agents 1-4, M1, M2).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

NAMES = {
    "C4": "Orchestrator (C4)", "C1": "Scheduler (C1)",
    "m1_profile_bootstrap": "M1 Profile bootstrap",
    "agent_1_qualification": "Agent 1 Qualification",
    "agent_2_scoring": "Agent 2 Scoring",
    "agent_3_reengagement": "Agent 3 Re-engagement",
    "agent_4_recommendation": "Agent 4 Recommendation",
    "m2_prioritisation": "M2 Response prioritisation",
}
EVENTS = {
    "ADD_LEADS": "New lead created (ADD_LEADS)",
    "ADD_LEAD_NOTE": "Note logged by a real estate agent (ADD_LEAD_NOTE)",
    "UPDATE_LEADS": "Lead updated (UPDATE_LEADS)",
    "SCHEDULER": "Scheduled dormancy check (SCHEDULER)",
    "ADD_LISTINGS": "New listing published (ADD_LISTINGS)",
}
SHORT_EVENTS = {"ADD_LEADS": "New lead", "ADD_LEAD_NOTE": "Note logged", "UPDATE_LEADS": "Lead updated",
                "SCHEDULER": "Scheduled check", "ADD_LISTINGS": "New listing"}
READS = {
    "find_lead": "the lead", "list_leads": "the lead list", "iter_leads": "the lead list",
    "list_activity_logs": "the notes and activity log", "iter_activity_logs": "the notes and activity log",
    "get_listing": "the property listing", "list_listings": "listings", "list_agents": "the agent list",
    "list_reminders": "reminders", "get_matches": "Pixxi's matching listings",
}


def name(actor: str | None) -> str:
    return NAMES.get(actor or "", actor or "?")


# -- reading the store (read-only) --------------------------------------------------------------

def _connect(db_path: Path) -> sqlite3.Connection | None:
    if not Path(db_path).exists():
        return None
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def read_runs(db_path: Path, lead_id: int | None = None, limit: int = 40) -> list[dict]:
    """Runs (traces) newest first: trace id, start time, lead, event, errors, cost. [] if none."""
    conn = _connect(db_path)
    if conn is None:
        return []
    where, args = ("WHERE lead_id = ?", [int(lead_id)]) if lead_id is not None else ("", [])
    try:
        with conn:
            rows = conn.execute(
                "SELECT trace_id, MIN(ts) AS started, MIN(id) AS first_id, MAX(lead_id) AS lead_id, "
                "MAX(CASE WHEN kind = 'run_start' THEN name END) AS event, "
                "SUM(CASE WHEN kind = 'error' THEN 1 ELSE 0 END) AS errors, "
                "SUM(CASE WHEN kind = 'write' THEN 1 ELSE 0 END) AS writes, "
                "ROUND(SUM(COALESCE(cost_usd, 0)), 6) AS cost_usd "
                f"FROM trace_events {where} GROUP BY trace_id ORDER BY first_id DESC LIMIT ?",
                [*args, int(limit)]).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [dict(r) for r in rows]


def read_trace(db_path: Path, trace_id: str) -> list[dict]:
    """All events of one run in recording order, payload parsed. [] if none."""
    conn = _connect(db_path)
    if conn is None:
        return []
    try:
        with conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM trace_events WHERE trace_id = ? ORDER BY id",
                                                  (trace_id,))]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    for r in rows:
        r["payload"] = json.loads(r["payload"]) if r.get("payload") else None
    return rows


# -- the story ----------------------------------------------------------------------------------

@dataclass
class Step:
    time: str
    icon: str
    who: str
    text: str
    llm: bool = False  # this step involved an LLM call
    status: str = "ok"  # ok | info | warn | error
    detail: dict[str, Any] = field(default_factory=dict)
    loop_step: int | None = None  # the agent's loop step (1 to MAX_STEPS) for loop decisions


def _time(e: dict) -> str:
    return (e.get("ts") or "")[11:19]


def _q(text: Any) -> str:
    return f"“{str(text).strip()}”" if text else ""


def _supervisor_text(p: dict) -> tuple[str, str]:
    choice, by, reason = p.get("choice"), p.get("by"), p.get("reason") or ""
    blocked = p.get("blocked") or {}
    not_allowed = "; ".join(f"{name(a)}: {r}" for a, r in blocked.items())
    tail = f" (not yet eligible: {not_allowed})" if not_allowed else ""
    if by == "rule" and choice != "finish":
        return f"Orchestrator: policy rule, {name(choice)} runs first (no LLM call).{tail}", "ok"
    if by == "rule":
        why = {"no allowed option left": "no further agent is eligible"}.get(reason, reason)
        return f"Orchestrator: {why} → run complete.{tail}", "info"
    if by == "llm" and choice == "finish":
        return f"Supervisor (LLM) selected the next step → finish the run. {_q(reason)}{tail}", "info"
    if by == "llm":
        return f"Supervisor (LLM) selected the next agent → {name(choice)}. {_q(reason)}{tail}", "ok"
    if by == "refused":
        return f"Orchestrator: the LLM selected an agent that is not eligible → rejected by policy, run complete. {reason}", "warn"
    if by == "abstain":
        return f"Orchestrator: LLM unavailable → the supervisor abstains, run complete. {reason}", "warn"
    return f"Orchestrator: {name(choice)} ({by}). {reason}", "info"


def _loop_text(who: str, p: dict) -> tuple[str, str]:
    action, reason = p.get("action"), p.get("reason")
    if action == "read":
        fb = p.get("feedback")
        extra = "" if fb in (None, "ok") else f" — not done: {fb}"
        return f"{who} requested more data: {p.get('read')}. {_q(reason)}{extra}", "ok" if fb == "ok" else "warn"
    if action == "propose" and p.get("problems"):
        return (f"{who} submitted a proposal; validation failed: " + "; ".join(p["problems"])
                + " → re-planning.", "warn")
    if action == "propose":
        return f"{who} submitted a proposal; validation passed. {_q(reason)}", "ok"
    if action == "abstain":
        return f"{who} abstained: {reason}", "info"
    return f"{who}: {action}", "info"


def build_story(events: list[dict]) -> list[Step]:
    """Plain-English steps for one run. Consecutive reads by the same actor are merged, the LLM
    call is attached to the decision it produced, and the commit checks are merged."""
    steps: list[Step] = []
    pending_llm: dict[str, dict] = {}  # actor -> llm_call event waiting for its decision
    i = 0
    while i < len(events):
        e = events[i]
        kind, actor, p = e["kind"], e.get("actor"), e.get("payload") or {}
        who = name(actor)

        if kind == "run_start":
            if p.get("fan_out"):
                steps.append(Step(_time(e), "📨", "Pixxi", f"Pixxi webhook: New listing published (ADD_LISTINGS), "
                                  f"listing {p.get('listing_id')}. The webhook receiver (C3) accepted it; the "
                                  "orchestrator (C4) looks for leads it could suit.", status="info"))
            elif p.get("sweep"):
                steps.append(Step(_time(e), "⏰", "Scheduler (C1)",
                                  "Scheduler (C1) started a sweep of all active leads.", status="info"))
            else:
                steps.append(Step(_time(e), "📨", "Pixxi", f"Pixxi webhook: {EVENTS.get(p.get('event'), p.get('event'))}, "
                                  f"lead {p.get('lead_id')}. The webhook receiver (C3) accepted it and started an "
                                  "orchestrator run.", status="info"))
        elif kind == "read":
            things, j = [], i
            while j < len(events) and events[j]["kind"] == "read" and events[j].get("actor") == actor:
                label = READS.get(events[j].get("name"), events[j].get("name"))
                if label not in things:
                    things.append(label)
                j += 1
            if actor == "C4":
                text = f"Orchestrator (C4) read {', '.join(things)} to evaluate agent eligibility."
            elif actor == "C1":
                text = f"Scheduler (C1) read {', '.join(things)} from Pixxi."
            else:
                text = f"{who} read {', '.join(things)} from Pixxi."
            steps.append(Step(_time(e), "👀", who, text, status="info",
                              detail={"reads": [x.get("name") for x in events[i:j]]}))
            i = j
            continue
        elif kind == "llm_call":
            pending_llm[actor] = e
        elif kind in ("decision", "abstain"):
            call = pending_llm.pop(actor, None)
            detail = {"payload": p}
            if call:
                detail["llm"] = {"prompt": call.get("prompt"), "model": call.get("model"),
                                 "tokens": f"{call.get('input_tokens')} in / {call.get('output_tokens')} out",
                                 "cost_usd": call.get("cost_usd")}
            n = e.get("name")
            if kind == "decision" and n == "supervisor":
                text, status = _supervisor_text(p)
                icon = "🧭"
            elif kind == "decision" and n == "lead_lock":
                text = (f"Orchestrator (C4): another run was working on this lead; this run waited "
                        f"{p.get('waited_s')} s for it to finish (one run per lead at a time).")
                status, icon = "info", "⏳"
            elif kind == "decision" and n == "fan_out":
                leads = p.get("candidate_leads") or []
                price = f"AED {p['price_aed']:,.0f}" if p.get("price_aed") else "no price"
                text = (f"Orchestrator (C4): {len(leads)} active lead(s) have a budget (±{(p.get('tolerance') or 0):.0%}) "
                        f"and type that fit this {p.get('listing_type')} listing at {price} → one Agent 4 run per lead"
                        + (f": {', '.join(map(str, leads))}." if leads else "."))
                status, icon = "info", "🧭"
            elif kind == "decision" and n == "sweep":
                text, status, icon = (f"Scheduler (C1): {p.get('active_leads')} active leads, one orchestrator run "
                                      "each.", "info", "⏰")
            elif kind == "decision" and n == "loop":
                text, status = _loop_text(who, p)
                icon = "🤔"
            elif kind == "decision" and n == "m2_prioritisation":
                text = (f"M2 Response prioritisation (called by {who}): {p.get('tier')} → contact within "
                        f"{p.get('contact_within_hours')} h. {p.get('rationale') or ''}")
                if p.get("adjustments"):
                    text += " (adjusted by code: " + "; ".join(p["adjustments"]) + ")"
                if p.get("source") == "baseline":
                    text += " (M2 disabled: baseline window)"
                status, icon = "ok", "⏱️"
            elif kind == "decision" and n == "result":
                notes = p.get("notes") or []
                rem = p.get("reminders") or []
                text = f"{who} returned its proposal to the orchestrator: {_q(notes[0]) if notes else ''}"
                if rem:
                    text += f" (+ {len(rem)} reminder)"
                status, icon = "ok", "📝"
            elif kind == "abstain":
                text, status, icon = f"{who} abstained; nothing to write: {p.get('reason')}", "info", "⏸️"
            else:
                text, status, icon = f"{who}: {n}", "info", "•"
            steps.append(Step(_time(e), icon, who, text, llm=bool(call), status=status, detail=detail,
                              loop_step=p.get("step") if kind == "decision" and n == "loop" else None))
        elif kind == "commit_check":
            checks, j = [], i
            while j < len(events) and events[j]["kind"] == "commit_check":
                checks.append(events[j])
                j += 1
            failed = [c for c in checks if not (c.get("payload") or {}).get("passed")]
            if failed:
                steps.append(Step(_time(e), "🛑", "Commit check",
                                  f"Commit check (C4) REJECTED the write: {failed[0].get('error')}. No data was written.",
                                  status="error"))
            else:
                steps.append(Step(_time(e), "🛡️", "Commit check",
                                  f"Commit check (C4): {len(checks)} item(s) validated (target lead, agent ID, AI tag) "
                                  "→ passed.", status="ok"))
            i = j
            continue
        elif kind == "write":
            what = "note" if e.get("name") == "add_note" else "reminder for the real estate agent"
            label = p.get("summary") or p.get("title")
            steps.append(Step(_time(e), "✅", "Write client (C8)",
                              f"Write client (C8) posted to Pixxi: {what} from {name(p.get('agent_id'))} {_q(label)}",
                              status="ok"))
        elif kind == "error":
            err = e.get("error") or ""
            if "did not match" in err:
                text = f"{who}: LLM response incomplete (missing field) → retrying."
            elif e.get("name") == "llm.structured":
                text = f"{who}: LLM call failed ({err.splitlines()[0][:120]}) → retrying or abstaining."
            elif e.get("name") == "run":
                text = f"{who} failed ({err.splitlines()[0][:120]}). The run stops; no data is written."
            else:
                text = f"{who}: {e.get('name')} failed ({err.splitlines()[0][:120]})."
            steps.append(Step(_time(e), "⚠️", who, text, status="warn", detail={"error": err}))
        elif kind == "run_end":
            if p.get("fan_out"):
                steps.append(Step(_time(e), "🏁", "Orchestrator (C4)", f"Fan-out complete: {p.get('runs')} lead run(s), "
                                  f"{p.get('notes_posted')} recommendation note(s) written.", status="info"))
            elif p.get("sweep") or "runs" in p:
                steps.append(Step(_time(e), "🏁", "Scheduler (C1)", f"Sweep complete: {p.get('runs')} lead runs, "
                                  f"{p.get('notes_posted')} note(s) written.", status="info"))
            else:
                steps.append(Step(_time(e), "🏁", "Orchestrator (C4)",
                                  f"Run complete ({p.get('outcome')}): {p.get('notes_posted') or 0} note(s) and "
                                  f"{p.get('reminders_posted') or 0} reminder(s) written.", status="info"))
        i += 1
    for actor, e in pending_llm.items():  # an LLM call without a following decision (should not happen)
        steps.append(Step(_time(e), "🤖", name(actor), f"{name(actor)} called the LLM ({e.get('prompt')}).", llm=True))
    return steps


def run_summary(events: list[dict]) -> dict[str, Any]:
    start = next((e for e in events if e["kind"] == "run_start"), {})
    end = next((e for e in reversed(events) if e["kind"] == "run_end"), {})
    p = end.get("payload") or {}
    return {
        "event": (start.get("payload") or {}).get("event") or start.get("name"),
        "outcome": p.get("outcome") or end.get("name"),
        "notes": p.get("notes_posted") or 0, "reminders": p.get("reminders_posted") or 0,
        "llm_calls": sum(1 for e in events if e["kind"] == "llm_call"),
        "cost_usd": round(sum(e.get("cost_usd") or 0 for e in events if e["kind"] == "llm_call"), 6),
        "errors": sum(1 for e in events if e["kind"] == "error"),
    }


# -- the flow diagram ----------------------------------------------------------------------------

@dataclass
class Node:
    label: str
    state: str  # done | skipped | error | idle


def build_flow(events: list[dict]) -> list[Node]:
    """The parts of the system this run went through, in order, with what happened in each."""
    start = next((e for e in events if e["kind"] == "run_start"), None)
    if start is None:
        return []
    if (start.get("payload") or {}).get("fan_out"):
        return [Node("📨 Pixxi webhook", "done"), Node("🔔 C3 Webhook receiver", "done"),
                Node("🧭 C4 Orchestrator: find fitting leads", "done"), Node("Agent 4: one run per lead", "done")]
    sweep = bool((start.get("payload") or {}).get("sweep"))
    timer = sweep or (start.get("payload") or {}).get("event") == "SCHEDULER"
    nodes = [Node("⏰ C1 Scheduler", "done")] if timer else [Node("📨 Pixxi webhook", "done"),
                                                           Node("🔔 C3 Webhook receiver", "done")]
    if sweep:
        return nodes + [Node("🧭 one orchestrator run per lead", "done")]
    nodes.append(Node("🧭 C4 Orchestrator", "done"))
    seen: list[str] = []
    for e in events:
        a = e.get("actor")
        if a and a not in ("C4", "C1") and a not in seen and e["kind"] in ("read", "llm_call", "decision", "abstain", "error"):
            seen.append(a)
    for a in seen:
        mine = [e for e in events if e.get("actor") == a]
        if any(e["kind"] == "decision" and e.get("name") == "result" for e in mine):
            state = "done"
        elif any(e["kind"] == "error" and e.get("name") == "run" for e in mine):
            state = "error"
        elif not any(e["kind"] == "abstain" for e in mine) and not any(e["kind"] == "run_end" for e in events):
            state = "running"  # no outcome yet and the run is not over (a live run, or a replay frame)
        else:
            state = "skipped"
        nodes.append(Node(name(a), state))
        if any(e["kind"] == "decision" and e.get("name") == "m2_prioritisation" for e in mine):
            nodes.append(Node("M2 Response prioritisation", "done"))
    checks = [e for e in events if e["kind"] == "commit_check"]
    if checks:
        ok = all((c.get("payload") or {}).get("passed") for c in checks)
        nodes.append(Node("🛡️ C4 Commit check", "done" if ok else "error"))
    else:
        nodes.append(Node("🛡️ C4 Commit check", "idle"))
    nodes.append(Node("✅ C8 Write client", "done" if any(e["kind"] == "write" for e in events) else "idle"))
    return nodes


STATE_STYLE = {
    "done": ("#1b7f3b", "#e6f4ea", "completed"),
    "running": ("#1a5fb4", "#e3edfb", "working…"),
    "skipped": ("#8a6d00", "#fff6d6", "abstained"),
    "error": ("#b3261e", "#fde7e7", "error"),
    "idle": ("#777", "#f1f1f1", "not reached"),
}


def flow_html(nodes: list[Node]) -> str:
    """The diagram as a row of boxes joined by arrows (HTML for st.markdown)."""
    boxes = []
    for n in nodes:
        fg, bg, title = STATE_STYLE[n.state]
        boxes.append(f'<span title="{title}" style="display:inline-block;padding:6px 10px;margin:4px 0;'
                     f'border:2px solid {fg};border-radius:8px;background:{bg};color:{fg};font-weight:600;'
                     f'white-space:nowrap">{n.label}</span>')
    arrow = '<span style="margin:0 6px;color:#999;font-size:18px">→</span>'
    legend = " &nbsp; ".join(f'<span style="color:{fg}">■</span> {t}' for fg, _, t in STATE_STYLE.values())
    return (f'<div style="line-height:2.4">{arrow.join(boxes)}</div>'
            f'<div style="font-size:12px;color:#666">{legend}</div>')


def run_label(run: dict) -> str:
    """One line for a run picker: time, event, lead."""
    t = (run.get("started") or "")[11:19]
    ev = SHORT_EVENTS.get(run.get("event"), run.get("event") or "?")
    lead = f"lead {run['lead_id']}" if run.get("lead_id") is not None else (
        "listing fan-out" if run.get("event") == "ADD_LISTINGS" else "all leads")
    flag = " ⚠️" if run.get("errors") else ""
    return f"{t} UTC · {ev} · {lead}{flag}"


# -- the "behind the scenes" panel of the My day tab ------------------------------------------

def flow_html_vertical(nodes: list[Node]) -> str:
    """The same diagram as flow_html, drawn top to bottom (for the narrow right panel)."""
    if not nodes:
        return '<div style="color:#777">No run yet.</div>'
    boxes = []
    for n in nodes:
        fg, bg, title = STATE_STYLE[n.state]
        boxes.append(f'<div title="{title}" style="padding:6px 10px;border:2px solid {fg};border-radius:8px;'
                     f'background:{bg};color:{fg};font-weight:600;text-align:center">{n.label}</div>')
    arrow = '<div style="text-align:center;color:#999;font-size:16px;line-height:1.4">↓</div>'
    legend = "<br>".join(f'<span style="color:{fg}">■</span> {t}' for fg, _, t in STATE_STYLE.values())
    return (f'<div>{arrow.join(boxes)}</div>'
            f'<div style="font-size:12px;color:#666;margin-top:6px">{legend}</div>')


RULE_BADGE = ("🛡️ Hard rules held: each item is labelled by the agent that made it and targets this run's lead "
              "(C4 commit check); C8 only adds AI-tagged notes and reminders (no PUT, PATCH or DELETE).")


def log_entries(db_path: Path, runs: int = 6, lead_id: int | None = None) -> list[dict]:
    """The newest runs (newest first, optionally of one lead), each with its plain-English steps in
    order, for the live log."""
    out = []
    for run in read_runs(db_path, lead_id=lead_id, limit=runs):
        events = read_trace(db_path, run["trace_id"])
        out.append({"label": run_label(run), "trace_id": run["trace_id"], "summary": run_summary(events),
                    "steps": build_story(events),
                    "rules_held": any(e["kind"] == "write" for e in events)
                    and all((e.get("payload") or {}).get("passed") for e in events if e["kind"] == "commit_check")})
    return out


def llm_today(db_path: Path, today: str) -> dict[str, Any]:
    """LLM calls and estimated cost recorded in trace_events on one UTC day ('YYYY-MM-DD')."""
    conn = _connect(db_path)
    if conn is None:
        return {"calls": 0, "cost_usd": 0.0}
    try:
        with conn:
            calls, cost = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(cost_usd), 0) FROM trace_events "
                "WHERE kind = 'llm_call' AND substr(ts, 1, 10) = ?", (today,)).fetchone()
    except sqlite3.Error:
        return {"calls": 0, "cost_usd": 0.0}
    finally:
        conn.close()
    return {"calls": calls, "cost_usd": round(cost, 6)}


def recent_abstentions(db_path: Path, limit: int = 10) -> list[dict]:
    """Agent runs that abstained after asking the LLM (so the AI looked and was not sure), newest first.

    Abstentions where code stopped before any LLM call (for example "lead is not dormant") are left
    out: there was nothing for a human to judge.
    """
    conn = _connect(db_path)
    if conn is None:
        return []
    try:
        with conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT a.trace_id, a.ts, a.lead_id, a.actor, a.payload FROM trace_events a "
                "WHERE a.kind = 'abstain' AND EXISTS (SELECT 1 FROM trace_events c WHERE c.trace_id = a.trace_id "
                "AND c.actor = a.actor AND c.kind = 'llm_call') ORDER BY a.id DESC LIMIT ?", (int(limit),))]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    for r in rows:
        r["reason"] = (json.loads(r["payload"]) if r.get("payload") else {}).get("reason") or "no reason given"
        r["who"] = name(r["actor"])
    return rows


def recent_lead_ids(runs: list[dict], now_iso: str, seconds: int = 90) -> set[int]:
    """Leads touched by runs that started in the last `seconds` (to highlight them on the page)."""
    now = datetime.fromisoformat(now_iso)
    out = set()
    for r in runs:
        try:
            started = datetime.fromisoformat(r.get("started") or "")
        except ValueError:
            continue
        if started.tzinfo is None and now.tzinfo is not None:
            started = started.replace(tzinfo=now.tzinfo)
        if r.get("lead_id") is not None and 0 <= (now - started).total_seconds() <= seconds:
            out.add(r["lead_id"])
    return out


# -- agent loops: one card per agent, one row per lap -------------------------------------------

@dataclass
class Lap:
    step: int
    decided: str  # what the LLM chose, in a few words
    reason: str  # the LLM's own reason
    check: str  # the code check verdict: "✅ ...", "❌ ..." or "—" (nothing to check)
    result: str  # what happened next
    llm: bool = True
    problems: list[str] = field(default_factory=list)


@dataclass
class AgentLoop:
    actor: str
    who: str
    laps: list[Lap]
    outcome: str  # acted | abstained | error | running
    outcome_text: str


def _short(value: Any, limit: int = 90) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _proposal_words(proposal: dict | None) -> str:
    """A few words for a proposal: its headline, or its first fields."""
    if not proposal:
        return "a proposal"
    if proposal.get("headline"):
        return _q(_short(proposal["headline"], 60))
    keys = [k for k, v in proposal.items() if v not in (None, "", [], {})][:3]
    return ", ".join(f"{k}={_short(proposal[k], 20)}" for k in keys) or "a proposal"


def agent_loops(events: list[dict]) -> list[AgentLoop]:
    """The read → reason → check → act/abstain loop of each agent in a run, lap by lap.

    Built from the agent's `loop` decision events (one per lap, with the LLM's choice and the code
    check's problems) and the orchestrator's result/abstain event for that agent. M1 and M2 are
    modules without a loop, so they have no card.
    """
    out: list[AgentLoop] = []
    actors = list(dict.fromkeys(e.get("actor") for e in events
                                if e["kind"] == "decision" and e.get("name") == "loop"))
    run_over = any(e["kind"] == "run_end" for e in events)
    for actor in actors:
        mine = [e for e in events if e.get("actor") == actor]
        laps: list[Lap] = []
        for e in mine:
            if not (e["kind"] == "decision" and e.get("name") == "loop"):
                continue
            p = e.get("payload") or {}
            step, action, reason = p.get("step") or 0, p.get("action"), _short(p.get("reason"), 200)
            if action == "read":
                fb = p.get("feedback")
                laps.append(Lap(step, f"read more: {p.get('read')}", reason,
                                "✅ read done" if fb in (None, "ok") else f"❌ {_short(fb, 80)}", "↻ next lap"))
            elif action == "propose" and p.get("problems"):
                laps.append(Lap(step, f"propose {_proposal_words(p.get('proposal'))}", reason,
                                f"❌ {len(p['problems'])} problem(s): {_short(p['problems'][0], 80)}",
                                "↻ told the LLM, re-plan", problems=list(p["problems"])))
            elif action == "propose":
                laps.append(Lap(step, f"propose {_proposal_words(p.get('proposal'))}", reason,
                                "✅ passed", "→ act: proposal to C4"))
            elif action == "abstain":
                if step == 0:  # precheck: code stopped before any LLM call
                    laps.append(Lap(0, "— (no LLM call)", reason, "code precheck", "⏸️ abstain", llm=False))
                elif laps and laps[-1].step == step:  # step limit reached after this lap
                    laps[-1].result += f" · ⏸️ abstain ({reason})"
                else:
                    laps.append(Lap(step, "abstain", reason, "—", "⏸️ abstain"))
        if any(e["kind"] == "decision" and e.get("name") == "result" for e in mine):
            outcome, text = "acted", "proposal accepted → C4 commit check → C8 write"
        elif any(e["kind"] == "error" and e.get("name") == "run" for e in mine):
            outcome, text = "error", "failed; the run stops and nothing is written"
        elif any(e["kind"] == "abstain" for e in mine):
            reason = next((e.get("payload") or {}).get("reason") for e in mine if e["kind"] == "abstain")
            outcome, text = "abstained", f"abstained: {_short(reason, 120)}"
        elif not run_over:
            outcome, text = "running", "working…"
        else:
            outcome, text = "abstained", "no result"
        out.append(AgentLoop(actor, name(actor), laps, outcome, text))
    return out


def replay_frames(events: list[dict]) -> list[int]:
    """For a replay: the event counts at which a new story step appears (show events[:n] per frame)."""
    frames: list[int] = []
    shown: list[str] = []
    for n in range(1, len(events) + 1):
        texts = [s.text for s in build_story(events[:n])]
        if texts != shown:  # a step was added or completed (an LLM call followed by its decision)
            frames.append(n)
            shown = texts
    if events and (not frames or frames[-1] != len(events)):
        frames.append(len(events))
    return frames

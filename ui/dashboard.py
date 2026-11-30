"""Live dashboard: see, step by step, what the system does with each lead, and why.

Tabs:
- My day: the landing page for a real estate agent (who to call first, drafts to send, listing
  matches, questions to confirm, new leads, reminders, where the AI was not sure), with an optional
  "Behind the scenes" panel on the right: the newest run's flow top to bottom and a live log.
- What's happening: pick a run (one Pixxi webhook or scheduled check) and read its story: a flow
  diagram of the components it went through, then numbered plain-English steps built from the C9
  trace (who read what, what the LLM was asked, what code validated, what was written).
- Leads & notes: the leads table (with priority) and each lead's notes as stored in Pixxi.
- Technical log: raw webhook decisions and orchestrator runs.

Run (with the mock, receiver and subscriptions running; see CHAT_HISTORY.md section 5):
    uv run streamlit run ui/dashboard.py        ->  http://localhost:8501

Read-only towards Pixxi. The sidebar buttons only call the mock's /mock/* endpoints, which
simulate a new lead arriving or a real estate agent logging a note; the middleware then reacts
exactly as it would to real Pixxi webhooks.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # `streamlit run` only adds ui/

import streamlit as st  # noqa: E402
from streamlit.errors import StreamlitAPIException  # noqa: E402

from src.pixxi.read_tools import PixxiError, ReadTools  # noqa: E402
from ui.data import (  # noqa: E402
    MIN_REFRESH_SECONDS,
    MockControl,
    count_ai_notes_written,
    dashboard_settings,
    fetch_leads,
    has_layer1_note,
    latest_priority,
    priority_badge,
    sort_urgent_first,
    lead_notes,
    lead_row,
    llm_usage,
    load_arrivals,
    load_seed_listings,
    next_listing,
    new_in_last,
    next_arrival,
    read_jsonl_tail,
    read_sqlite_rows,
    scheduler_caption,
    scheduler_run_now,
    scheduler_status,
    service_up,
)
from src.agents.loop import MAX_STEPS  # noqa: E402
from ui.my_day import NOTE_KINDS, build_my_day, countdown, describe_lead, human_note_text  # noqa: E402
from ui.story import (  # noqa: E402
    EVENTS,
    RULE_BADGE,
    agent_loops,
    build_flow,
    build_story,
    flow_html,
    flow_html_vertical,
    llm_today,
    log_entries,
    read_runs,
    read_trace,
    recent_abstentions,
    recent_lead_ids,
    replay_frames,
    run_label,
    run_summary,
)

STATUS_LEADS = 15  # in mock mode, check the Layer 1 note status of the newest N leads
MY_DAY_LEADS = {"mock": 40, "real": 15}  # leads whose notes the My day tab reads (real Pixxi: rate limit)

st.set_page_config(page_title="Pixxi Agents: live view", page_icon="🏠", layout="wide",
                   initial_sidebar_state="collapsed")

# The sidebar (Demo controls) starts closed. Make the button that opens it easy to see: a solid
# pill with a label instead of Streamlit's small grey arrow. The test id is Streamlit 1.67's.
st.markdown("""
<style>
[data-testid="stExpandSidebarButton"] {
    background: #ff4b4b; border-radius: 999px; padding: 4px 14px 4px 8px;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.25);
}
[data-testid="stExpandSidebarButton"]:hover { background: #e03a3a; }
[data-testid="stExpandSidebarButton"] * { color: #fff !important; }
[data-testid="stExpandSidebarButton"]::after {
    content: "Demo controls"; color: #fff; font-weight: 600; font-size: 14px; margin-left: 4px;
}
</style>
""", unsafe_allow_html=True)


@st.cache_resource
def resources():
    settings = dashboard_settings()
    return settings, ReadTools(settings), MockControl(settings)


settings, tools, mock = resources()
is_mock = settings.pixxi_mode == "mock"
runs_dir = settings.eval_runs_dir

# -- sidebar ---------------------------------------------------------------------------------
with st.sidebar:
    st.header("Connection")
    pixxi_ok = service_up(settings.pixxi_base_url.rstrip("/") + "/docs")
    receiver_ok = service_up(settings.webhook_public_base_url.rstrip("/") + "/health")
    st.write(f"{'🟢' if pixxi_ok else '🔴'} Pixxi ({settings.pixxi_mode}) · `{settings.pixxi_base_url}`")
    st.write(f"{'🟢' if receiver_ok else '🔴'} Receiver + orchestrator · `{settings.webhook_public_base_url}`")
    if not receiver_ok:
        st.caption("Start it with `uv run uvicorn src.main:create_app --factory --port 8002`, "
                   "then `uv run python -m scripts.subscribe_webhooks`.")
    sched = scheduler_status(settings) if receiver_ok else None
    if receiver_ok and sched is None:
        st.write("⚪ C1 Scheduler: not on this receiver yet. Restart the servers (scripts/dev_up.ps1).")
    else:
        st.write(scheduler_caption(sched))

    floor = MIN_REFRESH_SECONDS["mock" if is_mock else "real"]
    refresh = st.slider("Refresh every (seconds)", floor, 60, max(3, floor))

    st.header("Demo controls")
    st.caption("These buttons stand in for Pixxi events. A real estate agent would not see them.")
    if not is_mock:
        st.info("Simulation is only available against the mock.")
    else:
        st.caption(f"Each new lead: M1, the supervisor, and usually Agent 2 + M2 call the LLM "
                   f"(about 4 calls, ≈ $0.003 with {settings.llm_model}).")
        if st.button("➕ New lead arrives", width="stretch", disabled=not pixxi_ok):
            try:
                existing, _ = fetch_leads(tools, size=200)
                created = mock.new_lead(next_arrival(load_arrivals(), existing))
                st.session_state["selected_lead"] = created["id"]
                st.toast(f"Lead {created['id']} arrived ({created.get('clientSource')}). "
                         "The run appears in the 'What's happening' tab within a few seconds.")
            except Exception as exc:
                st.error(f"Could not create lead: {exc}")

        st.caption("A new listing: C4 finds the leads whose budget fits, then Agent 4 judges each "
                   "(about 1 LLM call per fitting lead).")
        if st.button("🏢 New listing published", width="stretch", disabled=not pixxi_ok):
            try:
                count = st.session_state.get("listings_published", 0)
                created = mock.new_listing(next_listing(load_seed_listings(), count))
                st.session_state["listings_published"] = count + 1
                st.toast(f"Listing {created['id']} published ({created.get('title')}, AED "
                         f"{created.get('price') or 0:,.0f}). The run appears in 'What's happening'.")
            except Exception as exc:
                st.error(f"Could not publish listing: {exc}")

        # Only leads that exist in this Pixxi (the mock on PIXXI_BASE_URL) can be chosen. Leads made by
        # scripts/run_step4_demo.py live in that script's own temporary mock and are not here.
        try:
            note_ids = [l.id for l in fetch_leads(tools, size=200)[0]] if pixxi_ok else []
        except Exception:
            note_ids = []
        with st.form("human_note", clear_on_submit=True):
            st.write("📝 Real estate agent logs a note")
            st.caption("Agent 1 (qualification), then Agent 2 (re-score + priority): about 5 LLM calls (≈ $0.004).")
            wanted = st.session_state.get("selected_lead")
            note_lead = st.selectbox("Lead", note_ids, index=note_ids.index(wanted) if wanted in note_ids else 0,
                                     placeholder="No leads yet", disabled=not note_ids)
            note_text = st.text_area("Note", placeholder="Called client: budget firm at 1.5M, wants handover in 2027, mortgage pre-approved.")
            if st.form_submit_button("Log note", disabled=not (pixxi_ok and note_ids)) and note_text.strip():
                try:
                    mock.human_note(int(note_lead), note_text.strip())
                    st.session_state["selected_lead"] = int(note_lead)
                    st.toast(f"Note logged on lead {int(note_lead)}. Agent 1's Layer 2 profile and Agent 2's "
                             "new score appear in a few seconds.")
                except Exception as exc:
                    if "404" in str(exc):
                        st.error(f"Lead {note_lead} is no longer in Pixxi (was the mock reset?). Pick another lead.")
                    else:
                        st.error(f"Could not log note: {exc}")

        st.caption("Scheduled dormancy check: one run per active lead; Agent 3 drafts a message for each "
                   "dormant lead without a recent draft (about 2 LLM calls per draft).")
        if st.button("⏰ Run scheduler now", width="stretch", disabled=sched is None):
            try:
                result = scheduler_run_now(settings)
                if result.get("status") == "busy":
                    st.toast("A sweep is already running.")
                else:
                    st.toast("Sweep started. Each lead's run appears in 'What's happening'.")
            except Exception as exc:
                st.error(f"Could not start the sweep: {exc}")

        if st.button("↺ Reset mock data", width="stretch", disabled=not pixxi_ok):
            mock.reset()
            st.session_state.pop("selected_lead", None)
            st.toast("Mock reset. Run `scripts.subscribe_webhooks` again to reconnect the receiver.")

st.title("🏠 Pixxi Agents: what is happening")

STATUS_COLOR = {"ok": "", "info": "", "warn": ":orange", "error": ":red"}


# -- my day: the landing page for a real estate agent (auto-refreshing) -----------------------
def _greeting() -> str:
    hour = datetime.now().hour
    return "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"


def _lead_label(lead_id: int, by_id: dict, fresh: set[int]) -> str:
    text = f"**Lead {lead_id}**"
    desc = describe_lead(by_id.get(lead_id))
    if desc:
        text += f" · {desc}"
    if lead_id in fresh:
        text += " · ✨ :blue[just updated by the AI]"
    return text


def log_call_box(lead_id: int, section: str, questions: list[str] | None = None) -> None:
    """Where the real estate agent logs what the client said. Logging a note fires ADD_LEAD_NOTE, so
    Agent 1 builds the Layer 2 profile and Agent 2 re-scores. On the mock this stands in for Pixxi's own
    note box; on real Pixxi the note is logged in Pixxi (the middleware only writes AI-tagged notes)."""
    with st.expander("📞 Log the call or chat"):
        if not is_mock:
            st.caption("Log the call in Pixxi. Agent 1 picks it up from the ADD_LEAD_NOTE webhook.")
            return
        with st.form(f"log_{section}_{lead_id}", clear_on_submit=True):
            kind = st.radio("Type", list(NOTE_KINDS), horizontal=True, key=f"kind_{section}_{lead_id}")
            hint = ("Cover: " + " ".join(questions)) if questions else \
                "Budget firm at 1.5M, wants handover in 2027, mortgage pre-approved."
            text = st.text_area("What the client said", placeholder=hint, height=120,
                                help="Paste a transcript or write a summary. Names are removed before the LLM sees it.")
            if st.form_submit_button("Log note → Agent 1", disabled=not pixxi_ok) and text.strip():
                try:
                    mock.human_note(lead_id, human_note_text(kind, text))
                    st.toast(f"Note logged on lead {lead_id}. Agent 1 (qualification), then Agent 2 "
                             "(re-score), will update this page in a few seconds.")
                except Exception as exc:
                    st.error(f"Could not log the note: {exc}")


def my_day_main(fresh: set[int]) -> None:
    if not pixxi_ok:
        st.error("Pixxi (mock) is not reachable, so there is nothing to show yet.")
        return
    try:
        leads, _ = fetch_leads(tools, size=MY_DAY_LEADS["mock" if is_mock else "real"])
        notes = {l.id: lead_notes(tools, l.id) for l in leads}
    except PixxiError as exc:
        st.error(f"Could not read leads: {exc}")
        return
    try:
        reminders = tools.list_reminders(size=50).items
    except PixxiError:
        reminders = []
    by_id = {l.id: l for l in leads}
    day = build_my_day(leads, notes, reminders)
    counts = day.counts()
    open_questions = {q.lead_id for q in day.to_confirm}

    st.markdown(f"#### Good {_greeting()}. Here is what the AI has prepared for you.")
    c = st.columns(4)
    c[0].metric("🔴 Urgent leads", counts["urgent"])
    c[0].markdown("[Call these first ↓](#call-these-first)")
    c[1].metric("✉️ Drafts waiting", counts["drafts"])
    c[1].markdown("[Drafts ↓](#drafts-ready-for-you-to-send)")
    c[2].metric("🏢 Listing matches", counts["matches"])
    c[2].markdown("[Matches ↓](#new-listing-matches)")
    c[3].metric("📝 To confirm", counts["to_confirm"])
    c[3].markdown("[Questions ↓](#please-confirm-with-the-client)")

    st.subheader("Call these first", anchor="call-these-first")
    st.caption("Ordered by M2 priority, then by time left. Score and reasons from Agent 2.")
    if not day.call_first:
        st.info("No urgent or standard leads scored yet.")
    for item in day.call_first[:10]:
        with st.container(border=True):
            icon = "🔴" if item.tier == "urgent" else "🟡"
            when = countdown(item.hours_left)
            late = item.hours_left is not None and item.hours_left < 0
            st.markdown(f"{icon} {_lead_label(item.lead_id, by_id, fresh)}  \n"
                        f"**{item.tier}** · contact within {item.hours} h · "
                        + (f":red[**{when}**]" if late else f"**{when}**")
                        + (f" · score **{item.score}**" if item.score is not None else ""))
            if item.why:
                st.markdown("Why: " + " · ".join(item.why))
            if item.reassignment:
                st.caption("⚠️ Agent 2 suggests a reassignment. A human decides; the system never reassigns.")
            if item.lead_id in open_questions:  # one box per lead: the one next to the questions
                st.markdown("📞 Open questions for this lead: [log the call there ↓](#please-confirm-with-the-client)")
            else:
                log_call_box(item.lead_id, "call")

    st.subheader("Drafts ready for you to send", anchor="drafts-ready-for-you-to-send")
    st.caption("Agent 3 drafts for dormant leads. Copy, edit and send it yourself: the system never contacts the client.")
    if not day.drafts:
        st.info("No drafts waiting.")
    for d in day.drafts[:10]:
        with st.container(border=True):
            st.markdown(f"✉️ {_lead_label(d.lead_id, by_id, fresh)} · via **{d.channel or '—'}**  \n{d.summary}")
            st.code(d.draft, language=None, wrap_lines=True)

    st.subheader("New listing matches", anchor="new-listing-matches")
    st.caption("Agent 4: listings within the lead's budget tolerance (checked by code, explained by the LLM).")
    if not day.matches:
        st.info("No listing matches yet. Try **🏢 New listing published** in the Demo controls.")
    for m in day.matches[:10]:
        with st.container(border=True):
            st.markdown(f"🏢 {_lead_label(m.lead_id, by_id, fresh)}  \n**{m.summary}**")
            st.markdown("\n".join(f"- {line}" for line in m.items))

    st.subheader("Please confirm with the client", anchor="please-confirm-with-the-client")
    st.caption("Open questions from Agent 1 (or M1 for a new lead). Ask them on the call, then log the call "
               "summary or transcript below: Agent 1 qualifies the lead from it. The questions drop off once "
               "a note is logged.")
    if not day.to_confirm:
        st.info("Nothing to confirm.")
    for q in day.to_confirm[:10]:
        with st.container(border=True):
            st.markdown(f"📝 {_lead_label(q.lead_id, by_id, fresh)}  \n{q.summary}")
            st.markdown("\n".join(f"- {line}" for line in q.items))
            log_call_box(q.lead_id, "confirm", q.items)

    st.subheader("The AI was not sure: your call")
    st.caption("Runs where an agent asked the LLM and then chose to abstain instead of guessing. "
               "Abstaining is a designed outcome, not a failure.")
    abstentions = recent_abstentions(settings.state_db, limit=5)
    if not abstentions:
        st.info("No abstentions recently.")
    for a in abstentions:
        st.markdown(f"⏸️ `{(a['ts'] or '')[11:16]} UTC` · {a['who']}"
                    + (f" · {_lead_label(a['lead_id'], by_id, fresh)}" if a.get("lead_id") is not None else "")
                    + f"  \n_{a['reason']}_")

    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("New leads today")
        if not day.new_today:
            st.info("No new leads in the last 24 h.")
        for n in day.new_today[:10]:
            st.markdown(f"🆕 {_lead_label(n.lead_id, by_id, fresh)}  \n{n.summary}")
    with right:
        st.subheader("Reminders due today")
        if not day.reminders:
            st.info("No reminders due today.")
        for r in day.reminders[:10]:
            st.markdown(f"⏰ `{r.reminder_start_time:%H:%M}` · {r.title or 'Reminder'}"
                        + (f" · lead {r.object_id}" if r.object_id else ""))

    st.divider()
    st.caption("🔒 The AI never contacts clients · never reassigns leads · every AI note is tagged and audited "
               "(one C9 trace per run).")


REPLAY_SECONDS = 0.9  # pause between replay frames


def render_loops(loops: list, wide: bool) -> None:
    """Agent loop cards: one per agent, one row per lap (read → reason → check → act/abstain)."""
    if not loops:
        st.caption("No agent loop in this run (only modules or the orchestrator ran, or code stopped early).")
        return
    icon = {"acted": "✅", "abstained": "⏸️", "error": "⚠️", "running": "🔄"}
    for loop in loops:
        llm_laps = sum(1 for lap in loop.laps if lap.llm)
        st.markdown(f"**{loop.who}** · {llm_laps} lap(s) of max {MAX_STEPS}  \n"
                    f"{icon.get(loop.outcome, '')} {loop.outcome_text}")
        if wide:
            st.dataframe([{"Lap": lap.step or "pre", "🤖 LLM decided": lap.decided, "LLM's reason": lap.reason,
                           "🛡️ Code check": lap.check, "Result": lap.result} for lap in loop.laps],
                         hide_index=True, width="stretch")
            continue
        for lap in loop.laps:
            st.markdown(f"**{lap.step or 'pre'}** · {lap.decided}  \n&nbsp;&nbsp;{lap.check} · {lap.result}")
            if lap.reason or lap.problems:
                with st.expander(f"Lap {lap.step or 'pre'} details"):
                    st.markdown(f"🤖 LLM's reason: _{lap.reason}_" if lap.llm else f"Code: _{lap.reason}_")
                    for problem in lap.problems:
                        st.markdown(f"- ❌ {problem}")


def _rerun_panel() -> None:
    """Rerun only the right panel. Streamlit allows that only while the panel is running on its own
    (a click in it, or its timer); during a full page run, the panel's timer picks the replay up."""
    try:
        st.rerun(scope="fragment")
    except StreamlitAPIException:
        pass


@st.fragment(run_every=refresh)
def behind_the_scenes() -> None:
    usage = llm_today(settings.state_db, datetime.now(timezone.utc).date().isoformat())
    st.markdown(f"**Behind the scenes**  \n🤖 Today: **{usage['calls']}** LLM calls · "
                f"**${usage['cost_usd']:.4f}** ({settings.llm_model})")
    leads_seen = list(dict.fromkeys(r["lead_id"] for r in read_runs(settings.state_db, limit=200)
                                    if r["lead_id"] is not None))
    pick = st.selectbox("Show", ["All leads", *leads_seen], key="bts_lead",
                        format_func=lambda x: x if x == "All leads" else f"Lead {x}")
    lead_id = None if pick == "All leads" else pick
    runs = read_runs(settings.state_db, lead_id=lead_id, limit=20)
    with st.container(height=900, border=True):  # fixed height = scrolls on its own
        if not runs:
            st.caption("Nothing has happened yet. Use the Demo controls in the left sidebar.")
            return
        replay = st.session_state.get("replay")
        trace_id = replay["trace"] if replay else runs[0]["trace_id"]
        events = read_trace(settings.state_db, trace_id)
        label = next((run_label(r) for r in runs if r["trace_id"] == trace_id), trace_id)
        st.markdown(f"**{'Replaying' if replay else 'Newest run'}{'' if lead_id is None else f' for lead {lead_id}'}**"
                    f"  \n{label}")
        if replay:
            frames = replay_frames(events)
            i = min(replay["i"], len(frames) - 1)
            if st.button("■ Stop replay", key="replay_stop"):
                st.session_state.pop("replay", None)
                _rerun_panel()
                return
            shown = events[:frames[i]]
            st.progress((i + 1) / len(frames), text=f"Step {i + 1} of {len(frames)}")
            now = build_story(shown)[-1]
            st.info(f"{now.icon} {now.text}" + (" · 🤖 LLM" if now.llm else ""))
        else:
            shown = events
            if st.button("▶ Replay this run", key="replay_start",
                         help="Steps through the run about once a second, so you can watch each agent's loop."):
                st.session_state["replay"] = {"trace": trace_id, "i": 0}
                _rerun_panel()
        summary = run_summary(shown)
        st.markdown(flow_html_vertical(build_flow(shown)), unsafe_allow_html=True)
        if not replay:
            st.caption(f"Outcome: {summary['outcome'] or 'running…'} · {summary['llm_calls']} LLM call(s) · "
                       f"${summary['cost_usd']:.4f}")
        st.divider()
        st.markdown("**Agent loops** (read → reason → check → act/abstain, max 4 laps)")
        render_loops(agent_loops(shown), wide=False)
        if replay:  # next frame, then this fragment runs again; at the end the replay switches off
            if i + 1 < len(frames):
                st.session_state["replay"] = {**replay, "i": i + 1}
            else:
                st.session_state.pop("replay", None)
            time.sleep(REPLAY_SECONDS)
            _rerun_panel()
        st.divider()
        st.markdown("**Live log** (newest run first)")
        for entry in log_entries(settings.state_db, runs=6, lead_id=lead_id):
            st.markdown(f"**{entry['label']}**")
            for step in entry["steps"]:
                extra = ""
                if step.loop_step:
                    extra += f" · lap {step.loop_step} of {MAX_STEPS}"
                if step.llm:
                    extra += " · 🤖 **LLM**"
                color = STATUS_COLOR.get(step.status, "")
                text = f"{color}[{step.text}]" if color else step.text
                st.markdown(f"`{step.time}` {step.icon} {text}{extra}")
            if entry["rules_held"]:
                st.caption(RULE_BADGE)
            st.divider()


@st.fragment(run_every=refresh)
def my_day_column() -> None:
    fresh = recent_lead_ids(read_runs(settings.state_db, limit=20), datetime.now(timezone.utc).isoformat())
    my_day_main(fresh)


def my_day() -> None:
    """The main column and the right panel refresh on their own, so a replay in the panel does not
    re-read every lead's notes from Pixxi on each frame."""
    presenter = st.toggle("Presenter mode: show what the AI is doing", value=False, key="presenter",
                          help="On: the 'Behind the scenes' panel on the right (for the demo). "
                               "Off: the page as a real estate agent would see it.")
    if not presenter:
        st.session_state.pop("replay", None)
        my_day_column()
        return
    main, side = st.columns([3, 1.4], gap="large")
    with main:
        my_day_column()
    with side:
        behind_the_scenes()


# -- what's happening: the story of one run (auto-refreshing) ----------------------------------
@st.fragment(run_every=refresh)
def whats_happening() -> None:
    st.caption("Every Pixxi webhook (a new lead, a note logged by a real estate agent) or scheduled check starts "
               "an orchestrator **run**. Select a run to see, step by step, which component did what, and why. "
               f"🤖 **LLM** marks steps that called the LLM ({settings.llm_model}); all other steps are deterministic code.")
    with st.expander("ⓘ Components"):
        st.markdown(
            "- **Pixxi CRM**: the system of record. Sends a **webhook** for each event.\n"
            "- **C1 Scheduler**: starts scheduled runs (dormancy checks) when there is no Pixxi event.\n"
            "- **C3 Webhook receiver**: accepts Pixxi webhooks and ignores duplicates and the system's own writes "
            "(loop guard).\n"
            "- **C4 Orchestrator**: decides which agent runs. Policy rules first; the **supervisor** (LLM) chooses "
            "only when more than one option is eligible. Its **commit check** validates every write.\n"
            "- **M1 Profile bootstrap**: Layer 1 profile and first note for a new lead (from portal data).\n"
            "- **Agent 1 Qualification**: Layer 2 (confirmed) profile from a real estate agent's notes.\n"
            "- **Agent 2 Scoring**: lead score 0-100; calls **M2 Response prioritisation** for the contact window.\n"
            "- **Agent 3 Re-engagement**: drafts a message for dormant leads; a human reviews and sends it.\n"
            "- **C8 Write client**: the only path into Pixxi: AI-tagged notes and reminders. "
            "The system never contacts a client and never reassigns a lead.")

    runs = read_runs(settings.state_db, limit=80)
    if not runs:
        st.info("Nothing has happened yet. Click **➕ New lead arrives** in the sidebar, "
                "then come back here.")
        return
    left, right = st.columns([1, 3], gap="large")
    with left:
        leads_seen = list(dict.fromkeys(r["lead_id"] for r in runs if r["lead_id"] is not None))
        lead_filter = st.selectbox("Lead", ["All leads", *leads_seen],
                                   format_func=lambda x: x if x == "All leads" else f"Lead {x}")
        shown = runs if lead_filter == "All leads" else [r for r in runs if r["lead_id"] == lead_filter]
        follow = st.toggle("Follow the newest run", value=True,
                           help="On: always show the newest run. Off: pick one below.")
        ids = [r["trace_id"] for r in shown][:25]
        labels = {r["trace_id"]: run_label(r) for r in shown}
        picked = st.radio("Runs (newest first)", ids, format_func=lambda t: labels.get(t, t),
                          key="story_run", disabled=follow)
        trace_id = ids[0] if follow or picked not in ids else picked

    with right:
        events = read_trace(settings.state_db, trace_id)
        summary = run_summary(events)
        lead_id = next((e["lead_id"] for e in events if e.get("lead_id") is not None), None)
        title = EVENTS.get(summary["event"], summary["event"] or "Run")
        st.subheader(title + (f" · lead {lead_id}" if lead_id is not None else ""))
        st.markdown(flow_html(build_flow(events)), unsafe_allow_html=True)
        m = st.columns(4)
        m[0].metric("Outcome", summary["outcome"] or "running…")
        m[1].metric("Writes (C8)", f"{summary['notes']} notes · {summary['reminders']} rem.")
        m[2].metric("LLM calls", summary["llm_calls"])
        m[3].metric("Cost (est.)", f"${summary['cost_usd']:.4f}")
        loops = agent_loops(events)
        if loops:
            with st.expander(f"🔁 Agent loops: {len(loops)} agent(s), lap by lap", expanded=True):
                st.caption("Each lap: the LLM decides (read more, propose or abstain), code checks the proposal, "
                           "and a failed check goes back to the LLM to re-plan. At most 4 laps.")
                render_loops(loops, wide=True)
        details = st.toggle("Show the details of each step", value=False)
        for k, step in enumerate(build_story(events), 1):
            color = STATUS_COLOR.get(step.status, "")
            text = f"{color}[{step.text}]" if color else step.text
            st.markdown(f"**{k}.** `{step.time}` {step.icon} {text}" + (" · 🤖 **LLM**" if step.llm else ""))
            if details and step.detail:
                st.json(step.detail, expanded=False)
        st.caption(f"C9 trace id `{trace_id}` · times in UTC · export: "
                   f"`uv run python -m src.observability.export --run {trace_id}`")



# -- metrics + leads + detail (auto-refreshing) -------------------------------------------
@st.fragment(run_every=refresh)
def live_leads() -> None:
    if not pixxi_ok:
        st.error("Pixxi (mock) is not reachable. Start it with "
                 "`$env:MOCK_FIXTURES_DIR=\"data/synthetic/seed\"; uv run uvicorn mock_pixxi.app:app --port 8001`.")
        return
    try:
        leads, total = fetch_leads(tools)
    except PixxiError as exc:
        st.error(f"Could not read leads: {exc}")
        return

    notes_cache: dict[int, list] = {}
    status: dict[int, bool | None] = {}
    priorities: dict[int, dict | None] = {}
    for i, lead in enumerate(leads):
        if is_mock and i < STATUS_LEADS:  # the mock is local; on the real API this would cost reads
            notes_cache[lead.id] = lead_notes(tools, lead.id)
            status[lead.id] = has_layer1_note(notes_cache[lead.id])
            priorities[lead.id] = latest_priority(notes_cache[lead.id])
        else:
            status[lead.id] = None
            priorities[lead.id] = None

    usage = llm_usage(runs_dir / "llm_calls.jsonl")
    c = st.columns(5)
    c[0].metric("Leads in Pixxi", total if total is not None else len(leads))
    c[1].metric("New in last 24 h", new_in_last(leads))
    c[2].metric("AI notes written", count_ai_notes_written(settings.state_db), help="All time, from the write ledger")
    c[3].metric("LLM calls", usage["calls"], help=f"{usage['input_tokens']} in / {usage['output_tokens']} out tokens"
                                                  f"{', ' + str(usage['errors']) + ' failed' if usage['errors'] else ''}")
    c[4].metric("LLM spend (est.)", f"${usage['cost_usd']:.4f}",
                help=f"{usage['last_model'] or settings.llm_model} · {usage['last_prompt'] or '—'}")

    left, right = st.columns([3, 2], gap="large")
    with left:
        st.subheader("Leads")
        urgent_first = st.toggle("Urgent first", value=True,
                                 help="Sort by the M2 priority in Agent 2's newest score note, then newest first")
        rows = [lead_row(l, status[l.id], priorities[l.id]) for l in leads]
        if urgent_first:
            rows = sort_urgent_first(rows, priorities)
        st.dataframe(rows, hide_index=True, width="stretch", height=min(38 * (len(leads) + 1), 560))
        st.caption("✅ M1 wrote a Layer 1 note · ⏳ not yet · Priority from M2 (via Agent 2): "
                   "🔴 urgent · 🟡 standard · 🟢 low · — not scored yet"
                   + (f" · shown for the newest {STATUS_LEADS}" if is_mock else ""))

    with right:
        st.subheader("Lead detail")
        ids = [l.id for l in leads]
        if not ids:
            st.info("No leads yet. Click **New lead arrives** in the sidebar.")
            return
        wanted = st.session_state.get("selected_lead")
        index = ids.index(wanted) if wanted in ids else 0
        lead_id = st.selectbox("Lead", ids, index=index,
                               format_func=lambda i: f"{i} · {next(l for l in leads if l.id == i).clientSource}")
        st.session_state["selected_lead"] = lead_id
        lead = next(l for l in leads if l.id == lead_id)
        row = lead_row(lead, status.get(lead_id), priorities.get(lead_id))
        st.markdown(f"**{row['type']} · {row['source']}** · budget AED {row['budget (AED)']} · "
                    f"{row['bedrooms']} BR · {row['region'] or '—'}  \n"
                    f"Enquiry: {(lead.interested_property or {}).get('title') or '—'}  \n"
                    f"_{lead.notes or ''}_")

        notes = notes_cache.get(lead_id) or lead_notes(tools, lead_id)
        if not notes:
            st.info("No notes yet. If this lead just arrived, M1 is working on it…")
        for n in notes:
            when = n.created.strftime("%Y-%m-%d %H:%M") if n.created else ""
            if n.ai is not None:
                with st.container(border=True):
                    st.markdown(f"🤖 **{n.ai.agent_id}** · {when}")
                    st.markdown(f"**{n.ai.summary}**")
                    badge = priority_badge(n.ai.decision)
                    if badge:
                        st.markdown(badge)
                    st.write(n.ai.rationale)
                    if n.ai.decision.get("factors"):
                        st.markdown("**Factors:** " + " · ".join(
                            f"{'▲' if f.get('effect') == 'raises' else '▼'} {f.get('factor')}"
                            for f in n.ai.decision["factors"]))
                    if n.ai.decision.get("draft"):  # Agent 3: a message for the human to send
                        st.markdown(f"✉️ **Draft for you to send** ({n.ai.decision.get('channel')}) · "
                                    "the system never contacts the client")
                        st.info(n.ai.decision["draft"])
                    elif n.ai.action_items:
                        heading = (n.ai.action_heading or "Please confirm with the client:").rstrip(":")
                        st.markdown(f"**{heading}:**\n" + "\n".join(f"- {q}" for q in n.ai.action_items))
                    shown = {"layer", "priority_tier", "contact_within_hours", "priority_source",
                             "reassignment_suggested", "factors", "draft", "channel", "recommendations",
                             "budget_used", "relevance_rating"}
                    chips = [f"`{k}: {v}`" for k, v in n.ai.decision.items() if k not in shown]
                    check = (n.ai.input_signals or {}).get("listing_check", {}).get("result")
                    if check:
                        chips.append(f"`listing_check: {check}`")
                    st.markdown(" ".join(chips))
                    with st.expander("Audit record (JSON stored in Pixxi)"):
                        st.json(n.ai.model_dump(mode="json", by_alias=True))
            else:
                with st.container(border=True):
                    st.markdown(f"👤 **Human note** (user {n.created_by}) · {when}")
                    st.write(n.human_text)


# -- activity feed (auto-refreshing) ----------------------------------------------------------
@st.fragment(run_every=refresh)
def activity_feed() -> None:
    st.subheader("What the middleware did")
    hooks_col, runs_col = st.columns(2, gap="large")
    with hooks_col:
        st.markdown("**Webhooks received** (newest first)")
        hooks = read_sqlite_rows(settings.state_db, "webhook_log", limit=40)
        if not hooks:
            st.caption("Nothing yet. Is the receiver running and subscribed?")
        else:
            st.dataframe([{"time": h["received_at"][11:19], "event": h["event"], "object": h["object_id"],
                           "decision": ("✅ " if h["decision"] == "accepted" else "🚫 ") + h["decision"],
                           "reason": h["reason"]} for h in hooks],
                         hide_index=True, width="stretch", height=360)
            st.caption("🚫 ignored = the system's own writes (loop guard) or duplicates.")
    with runs_col:
        st.markdown("**Orchestrator runs** (newest first)")
        runs = read_jsonl_tail(runs_dir / "orchestrator_runs.jsonl", limit=40)
        if not runs:
            st.caption("No runs yet.")
        else:
            st.dataframe([{"time": (r.get("timestamp") or "")[11:19], "event": r.get("event"), "lead": r.get("lead_id"),
                           "route": " → ".join(r.get("route") or []) or "—", "outcome": r.get("outcome"),
                           "notes": r.get("notes_posted"), "detail": r.get("detail")} for r in runs],
                         hide_index=True, width="stretch", height=360)
            st.caption("Times in UTC. A new lead: M1 first by rule, then the supervisor may run Agent 2 (score + M2 priority). "
                       "A human note: Agent 1, then Agent 2. Events no built agent handles show no_route.")


tab_day, tab_story, tab_leads, tab_log = st.tabs(
    ["🏠 My day", "🧭 What's happening", "📋 Leads & notes", "🔧 Technical log"])
with tab_day:
    my_day()
with tab_story:
    whats_happening()
with tab_leads:
    live_leads()
with tab_log:
    activity_feed()

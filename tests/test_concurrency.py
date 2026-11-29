"""Parallel runs: one run per lead at a time (others in parallel), and shared Pixxi read spacing.
Real threads; fake agents or the fake LLM; no real model calls."""

import threading
import time

import httpx

from src.agents.base import AgentResult
from src.agents.qualification import AGENT_ID as A1, QualificationAgent
from src.audit.note import parse_message
from src.ingest.webhook_receiver import WebhookEvent
from src.llm.service import LLMService
from src.modules.profile_bootstrap import AGENT_ID as M1
from src.orchestrator.graph import Orchestrator
from src.pixxi.http import PixxiHttp
from tests.fakes import FakeChatModel
from ui.story import build_story


class SlowAgent:
    """Stands in for M1: sleeps, and records how many runs are active per lead and in total."""

    agent_id = M1

    def __init__(self, delay=0.2):
        self.delay = delay
        self.guard = threading.Lock()
        self.active: dict[int, int] = {}
        self.max_same_lead = 0
        self.total = 0
        self.max_total = 0

    def run(self, state, tools, **_):
        lead = state["lead_id"]
        with self.guard:
            self.active[lead] = self.active.get(lead, 0) + 1
            self.total += 1
            self.max_same_lead = max(self.max_same_lead, self.active[lead])
            self.max_total = max(self.max_total, self.total)
        time.sleep(self.delay)
        with self.guard:
            self.active[lead] -= 1
            self.total -= 1
        return AgentResult(state_updates={"m1": "skipped: test"})


def run_in_threads(orch, leads, event="ADD_LEADS"):
    threads = [threading.Thread(target=orch.handle, args=(WebhookEvent(event=event, payload={}, lead_id=l),))
               for l in leads]
    start = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    return time.perf_counter() - start


def test_two_runs_for_the_same_lead_take_turns(read_tools, write_client, store):
    agent = SlowAgent()
    orch = Orchestrator(read_tools, write_client, {M1: agent}, store=store)
    elapsed = run_in_threads(orch, [900001, 900001])
    assert agent.max_same_lead == 1 and len(orch.runs) == 2
    assert elapsed >= 2 * agent.delay * 0.9  # one after the other
    waits = [e for r in orch.runs for e in store.trace_events(r["run_id"], kind="decision") if e["name"] == "lead_lock"]
    assert len(waits) == 1 and waits[0]["payload"]["waited_s"] > 0
    story = build_story(store.trace_events(waits[0]["trace_id"]))
    assert any("this run waited" in s.text for s in story)


def test_runs_for_different_leads_stay_parallel(read_tools, write_client, store):
    agent = SlowAgent()
    orch = Orchestrator(read_tools, write_client, {M1: agent}, store=store)
    elapsed = run_in_threads(orch, [900001, 900002, 900003])
    assert agent.max_total >= 2 and elapsed < 3 * agent.delay  # overlapped
    assert not [e for r in orch.runs for e in store.trace_events(r["run_id"], kind="decision") if e["name"] == "lead_lock"]


class NestedAgent:
    """Starts a second run for the same lead from inside its own run, in the same thread
    (what happens in-process when a write's webhook is delivered back synchronously)."""

    agent_id = M1

    def __init__(self):
        self.orch = None
        self.depth = 0

    def run(self, state, tools, **_):
        self.depth += 1
        if self.depth == 1:
            self.orch.handle(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=state["lead_id"]))
        return AgentResult(state_updates={"m1": "skipped: nested"})


def test_same_thread_nested_run_does_not_deadlock(read_tools, write_client, store):
    agent = NestedAgent()
    orch = Orchestrator(read_tools, write_client, {M1: agent}, store=store)
    agent.orch = orch
    t = threading.Thread(target=orch.handle, args=(WebhookEvent(event="ADD_LEADS", payload={}, lead_id=900001),))
    t.start()
    t.join(5)
    assert not t.is_alive() and len(orch.runs) == 2


def test_two_notes_at_once_give_one_layer2_profile(read_tools, write_client, store, settings):
    """Without the lead lock, both runs would see 'no profile yet' and write two profiles."""
    profile = {"action": "propose", "reason": "confirmed", "proposal": {
        "purpose": "end_user", "budget_max_aed": 4_500_000, "budget_flexibility": "unknown", "timeline": "unknown",
        "financing": "cash", "intent_level": "high", "headline": "End user, cash, up to AED 4.5M",
        "evidence": [{"field": "purpose", "quote": "wants to move"}, {"field": "budget", "quote": "budget up to 4.5M"},
                     {"field": "financing", "quote": "cash buyer"}]}}

    def answer(schema, messages):
        if schema.__name__ == "SupervisorChoice":
            allowed = messages[-1][1].split("Not allowed now")[0]
            return {"next": A1 if f'"{A1}"' in allowed else "finish"}
        time.sleep(0.1)  # widen the window in which the two runs would overlap
        return profile

    llm = LLMService(settings, chat_model=FakeChatModel(answer), log_path=None)
    orch = Orchestrator(read_tools, write_client, {A1: QualificationAgent(llm, settings)}, store=store,
                        supervisor_llm=llm)
    run_in_threads(orch, [900002, 900002], event="ADD_LEAD_NOTE")  # 900002 has a human note
    profiles = [n for n in (parse_message(l.message) for l in read_tools.iter_activity_logs(900002))
                if n is not None and n.agent_id == A1]
    assert len(profiles) == 1
    assert sorted(r["outcome"] for r in orch.runs) == ["completed", "skipped"]


class RecordingClient:
    """A stand-in httpx client that records when each request was sent."""

    def __init__(self):
        self.headers = {}
        self.times: list[float] = []
        self.guard = threading.Lock()

    def request(self, method, path, json=None, params=None):
        with self.guard:
            self.times.append(time.monotonic())
        return httpx.Response(200, json={"statusCode": 200, "message": "success", "data": {}})


def test_read_spacing_holds_across_threads(settings):
    client = RecordingClient()
    http = PixxiHttp(settings.model_copy(update={"pixxi_min_read_interval": 0.1}), client=client)
    threads = [threading.Thread(target=http.request, args=("POST", "/pixxiapi/v1/lead/list"), kwargs={"kind": "read"})
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    times = sorted(client.times)
    assert len(times) == 4
    assert min(b - a for a, b in zip(times, times[1:])) >= 0.09  # every read at least ~0.1 s apart


def test_writes_are_not_spaced(settings):
    client = RecordingClient()
    http = PixxiHttp(settings.model_copy(update={"pixxi_min_read_interval": 0.5}), client=client)
    start = time.monotonic()
    for _ in range(3):
        http.request("POST", "/pixxiapi/v1/reminder", kind="write")
    assert time.monotonic() - start < 0.3  # Pixxi exempts create/update requests from the spacing

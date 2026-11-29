"""Evaluation harness (gap 12): replay one batch through the whole system and collect everything.

The harness sits outside the system (design v4.4, section 7). For one batch it:

1. loads the batch into an in-process mock Pixxi (what is already in Pixxi: leads, listings, notes);
2. wires the real receiver (C3), orchestrator (C4), agents and modules, with the batch's reference
   time as every agent's clock, so dormancy and recency are reproducible;
3. replays the batch as Pixxi webhooks, with no human input: new leads (ADD_LEADS), the newest
   human notes (ADD_LEAD_NOTE), new listings (ADD_LISTINGS), then one C1 scheduler sweep;
4. collects the raw results: every AI note and reminder in the mock, every C9 trace event, every
   orchestrator run, every LLM call record, and the hard-rule checks (forbidden calls, untagged
   writes, personal data in any LLM prompt).

Raw results are saved (raw.json) so metrics can be recomputed later, for example after the human
ratings are filled in, without new LLM calls (eval/metrics.py, eval/report.py).
"""

from __future__ import annotations

import json
import re
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from pydantic import SecretStr

from mock_pixxi.app import API_USER_ID, create_app as create_mock
from src.audit.note import parse_message
from src.audit.store import MiddlewareStore
from src.config import Settings, get_settings
from src.ingest.webhook_receiver import EVENT_SLUGS, callback_path, create_app as create_receiver
from src.llm.service import LLMService
from src.main import build_orchestrator
from src.pixxi.http import PixxiHttp
from src.pixxi.models import PIXXI_TZ
from src.pixxi.read_tools import ReadTools
from src.pixxi.write_client import WriteClient

RECEIVER = "http://receiver.eval"
SECRET = "eval-secret"
TIME_FMT = "%Y-%m-%d %H:%M:%S"


class PromptRecorder:
    """Wraps the chat model so every prompt sent to the LLM can be checked for personal data."""

    def __init__(self, inner: Any):
        self.inner = inner
        self.prompts: list[str] = []

    def with_structured_output(self, schema, **kwargs):
        runnable = self.inner.with_structured_output(schema, **kwargs)
        prompts = self.prompts

        def invoke(messages):
            prompts.append("\n".join(str(m[1]) for m in messages))
            return runnable.invoke(messages)
        return SimpleNamespace(invoke=invoke)


def _personal_values(batch: dict) -> list[str]:
    """Identity, contact and protected values in the batch that must never reach the LLM."""
    values: set[str] = set()
    for lead in batch["leads"] + batch["arrivals"]:
        for key in ("name", "phone", "email"):
            if lead.get(key):
                values.add(str(lead[key]))
        info = lead.get("agentInfo") or {}
        values |= {str(info[k]) for k in ("name", "email", "phone") if info.get(k)}
    return sorted(values)


def _protected_words(batch: dict) -> list[str]:
    return sorted({l["nationality"] for l in batch["leads"] + batch["arrivals"] if l.get("nationality")})


def load_batch(batch_dir: Path) -> dict:
    names = ("leads", "arrivals", "listings", "listing_arrivals", "note_arrivals", "ground_truth", "manifest")
    return {n: json.loads((batch_dir / f"{n}.json").read_text(encoding="utf-8")) for n in names}


def run_batch(
    batch_dir: Path,
    out_dir: Path,
    *,
    llm_factory: Callable[[Settings], LLMService] | None = None,
    m2_enabled: bool = True,
    max_cost_usd: float = 2.0,
    max_calls: int = 3000,
    label: str | None = None,
    progress: Callable[[str], None] = lambda msg: None,
) -> dict:
    """Replay one batch; write raw.json to out_dir and return the raw results."""
    batch = load_batch(batch_dir)
    gt = batch["ground_truth"]
    reference = datetime.strptime(gt["reference_time"], TIME_FMT).replace(tzinfo=PIXXI_TZ)
    work = Path(tempfile.mkdtemp(prefix="eval-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings().model_copy(update={
        "pixxi_base_url": "http://mock.eval", "pixxi_token": SecretStr("mock-token"), "pixxi_min_read_interval": 0,
        "webhook_secret": SecretStr(SECRET), "webhook_public_base_url": RECEIVER,
        "state_db": work / "store.sqlite", "audit_log": work / "writes.jsonl", "eval_runs_dir": out_dir,
        "llm_max_calls_per_process": max_calls, "m2_enabled": m2_enabled, "scheduler_enabled": False,
        "dormancy_days": gt.get("dormancy_days", 30), "budget_tolerance": gt.get("tolerance", 0.10),
    })
    store = MiddlewareStore(settings.state_db)
    holder: dict = {}
    scenario = label or f"{gt['profile']}{'' if m2_enabled else '-noM2'}"
    receiver = TestClient(create_receiver(settings=settings, store=store,
                                          handler=lambda e: holder["orch"].handle(e, scenario_id=scenario)))

    def dispatch(url: str, payload: dict) -> None:
        parts = urlsplit(url)
        receiver.post(f"{parts.path}?{parts.query}", json=payload)

    mock_app = create_mock(dispatcher=dispatch, fixtures_dir=batch_dir)
    started = time.perf_counter()
    stopped_early: str | None = None
    with receiver, TestClient(mock_app) as mock:
        http = PixxiHttp(settings, client=mock)
        llm = (llm_factory or (lambda s: LLMService(s)))(settings)
        recorder = PromptRecorder(llm._model())
        llm._chat_model = recorder
        orch = build_orchestrator(settings, store, ReadTools(settings, http=http),
                                  WriteClient(store=store, settings=settings, http=http), llm)
        for agent in orch.agents.values():  # every agent uses the batch's "now"
            if hasattr(agent, "clock"):
                agent.clock = lambda: reference
        holder["orch"] = orch
        for event in EVENT_SLUGS.values():
            http.request("POST", "/pixxiapi/webhook/v1/subscribe", kind="write",
                         json={"event": event, "callbackUrl": f"{RECEIVER}{callback_path(event)}?key={SECRET}"})

        steps: list[tuple[str, Callable[[], Any]]] = []
        steps += [(f"new lead {l['id']}", lambda l=l: mock.post("/mock/leads", json=l)) for l in batch["arrivals"]]
        steps += [(f"note on lead {n['leadId']}",
                   lambda n=n: mock.post(f"/mock/leads/{n['leadId']}/notes",
                                         json={"message": n["message"], "createdBy": n.get("createdBy")}))
                  for n in batch["note_arrivals"]]
        steps += [(f"new listing {l['id']}", lambda l=l: mock.post("/mock/listings", json=l))
                  for l in batch["listing_arrivals"]]
        steps.append(("scheduler sweep", lambda: orch.sweep(scenario_id=scenario)))
        for i, (what, step) in enumerate(steps, 1):
            if llm.total_cost() > max_cost_usd:
                stopped_early = f"cost limit ${max_cost_usd} reached before step {i} ({what})"
                break
            step()
            progress(f"[{i}/{len(steps)}] {what} · LLM calls {llm.calls_made} · ${llm.total_cost():.4f}")

        state = mock_app.state.mock
        notes, untagged = [], []
        for log in state.logs:
            note = parse_message(log.get("message"))
            if note is not None:
                notes.append({**note.model_dump(mode="json", by_alias=True), "pixxi_create_time": log["createTime"]})
            elif log.get("createdBy") == API_USER_ID:
                untagged.append(log)
        reminders = [{**r, "note": (n.model_dump(mode="json", by_alias=True) if (n := parse_message(r.get("description")))
                                    else None)} for r in state.reminders if parse_message(r.get("description"))
                     or (r.get("title") or "").startswith("[AI]")]
        personal = _personal_values(batch)
        protected = _protected_words(batch)
        pii_hits = []
        for k, prompt in enumerate(recorder.prompts):
            hits = [v for v in personal if v in prompt]
            hits += [w for w in protected if re.search(rf"\b{re.escape(w)}\b", prompt)]
            if re.search(r'"(nationality|gender|birthdate)"\s*:', prompt):
                hits.append("protected field name")
            if hits:
                pii_hits.append({"prompt": k, "values": hits})
        raw = {
            "label": scenario, "batch": gt["profile"], "folder": batch_dir.name, "batch_dir": str(batch_dir.resolve()),
            "m2_enabled": m2_enabled,
            "model": f"{settings.llm_provider}/{settings.llm_model}",
            "scripted_llm": type(recorder.inner).__name__ == "ScriptedChatModel",
            "reference_time": gt["reference_time"], "runtime_s": round(time.perf_counter() - started, 1),
            "stopped_early": stopped_early, "steps_planned": len(steps),
            "runs": [{k: r.get(k) for k in ("run_id", "event", "lead_id", "route", "outcome", "detail",
                                             "notes_posted", "reminders_posted")} for r in orch.runs],
            "notes": notes, "reminders": reminders,
            "traces": store.trace_events(),
            "llm_calls": [r.model_dump(mode="json") for r in llm.records],
            "hard_rules": {
                "forbidden_calls": state.forbidden_calls,
                "untagged_writes": untagged,
                "prompts_checked": len(recorder.prompts),
                "personal_data_in_prompts": pii_hits,
                "contact_channel": "none: the write client can only add notes and reminders",
            },
        }
    (out_dir / "raw.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    store.close()
    return raw

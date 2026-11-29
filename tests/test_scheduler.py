"""C1 Scheduler (gap 10): plain timer + "run now"; one sweep at a time; HTTP controls on the app."""

import threading
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from src.ingest.scheduler import Scheduler


class FakeOrchestrator:
    """Records sweeps; can be made slow to test the one-at-a-time guard."""

    def __init__(self, delay: float = 0.0, fail: bool = False):
        self.calls = 0
        self.delay = delay
        self.fail = fail
        self.started = threading.Event()

    def sweep(self, scenario_id=None):
        self.calls += 1
        self.started.set()
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("Pixxi down")
        return [{"lead_id": 1, "notes_posted": 1, "outcome": "completed"},
                {"lead_id": 2, "notes_posted": 0, "outcome": "skipped"}]


def test_run_now_sweeps_once_and_summarises():
    orch = FakeOrchestrator()
    s = Scheduler(orch, interval_seconds=3600)
    result = s.run_now()
    assert orch.calls == 1 and result["status"] == "completed"
    assert (result["lead_runs"], result["drafts"], result["errors"]) == (2, 1, 0)
    assert s.status()["sweeps"] == 1 and s.status()["last"] == result


def test_only_one_sweep_at_a_time():
    orch = FakeOrchestrator(delay=0.3)
    s = Scheduler(orch, interval_seconds=3600)
    assert s.run_now_in_background()["status"] == "started"
    orch.started.wait(2)
    assert s.busy and s.run_now()["status"] == "busy" and s.run_now_in_background()["status"] == "busy"
    for _ in range(50):
        if not s.busy:
            break
        time.sleep(0.02)
    assert orch.calls == 1 and s.last["status"] == "completed"


def test_timer_sweeps_every_interval_and_stops():
    orch = FakeOrchestrator()
    s = Scheduler(orch, interval_seconds=0.05)
    s.start()
    assert s.running
    time.sleep(0.3)
    s.stop()
    assert not s.running and orch.calls >= 2
    calls = orch.calls
    time.sleep(0.15)
    assert orch.calls == calls  # nothing after stop
    assert s.last["trigger"] == "timer"


def test_a_failing_sweep_does_not_kill_the_timer():
    orch = FakeOrchestrator(fail=True)
    s = Scheduler(orch, interval_seconds=0.05)
    s.start()
    time.sleep(0.25)
    s.stop()
    assert orch.calls >= 2 and s.last["status"] == "error" and "Pixxi down" in s.last["error"]


def test_interval_must_be_positive():
    with pytest.raises(ValueError):
        Scheduler(FakeOrchestrator(), interval_seconds=0)


# -- on the app (src/main.py) -----------------------------------------------------------------

@pytest.fixture
def app_settings(settings):
    return settings.model_copy(update={"webhook_secret": SecretStr("s3cret")})


def test_run_now_endpoint_needs_the_key_and_starts_a_sweep(app_settings, monkeypatch):
    from src.main import create_app

    app = create_app(app_settings)
    calls = []
    monkeypatch.setattr(app.state.orchestrator, "sweep", lambda scenario_id=None: calls.append(1) or [])
    with TestClient(app) as client:
        assert client.post("/scheduler/run-now").status_code == 403
        assert client.post("/scheduler/run-now", params={"key": "wrong"}).status_code == 403
        r = client.post("/scheduler/run-now", params={"key": "s3cret"})
        assert r.status_code == 200 and r.json()["status"] in ("started", "busy")
        for _ in range(50):
            if calls:
                break
            time.sleep(0.02)
        assert calls == [1]
        status = client.get("/scheduler/status").json()
        assert status["enabled"] is False and status["running"] is False  # timer off by default


def test_timer_starts_with_the_app_only_when_enabled(app_settings):
    from src.main import create_app

    with TestClient(create_app(app_settings)) as client:
        assert client.get("/scheduler/status").json()["running"] is False
    on = app_settings.model_copy(update={"scheduler_enabled": True, "scheduler_interval_minutes": 600})
    app = create_app(on)
    with TestClient(app) as client:
        status = client.get("/scheduler/status").json()
        assert status["enabled"] is True and status["running"] is True and status["interval_seconds"] == 36000
    assert not app.state.scheduler.running  # stopped on shutdown


def test_scheduler_settings_defaults():
    from src.config import Settings

    s = Settings(_env_file=None)
    assert s.scheduler_enabled is False and s.scheduler_interval_minutes == 1440


def test_dashboard_scheduler_caption():
    from ui.data import scheduler_caption

    assert "not reachable" in scheduler_caption(None)
    off = scheduler_caption({"running": False, "busy": False, "interval_seconds": 86400, "last": None})
    assert "timer off" in off
    on = scheduler_caption({"running": True, "busy": False, "interval_seconds": 3600,
                            "last": {"finished": "2026-11-29T18:05:00+00:00", "lead_runs": 11, "drafts": 4}})
    assert "every 1 h" in on and "11 leads, 4 draft(s)" in on

"""C1 Scheduler (gap 10; design v4.4, D4: a plain timer that only wakes the orchestrator).

Work that has no Pixxi event, such as finding dormant leads, starts here. Every
`SCHEDULER_INTERVAL_MINUTES` the timer calls `Orchestrator.sweep()`, which starts one traced
SCHEDULER run per ACTIVE lead; Agent 3 then decides (code first) whether the lead is dormant.
The scheduler does no reasoning itself.

- Off by default (`SCHEDULER_ENABLED=false`): every sweep can make LLM calls (Agent 3 and M2 for each
  dormant lead without a recent draft).
- `run_now()` starts a sweep immediately, for tests, the demo and the dashboard's "run now" button
  (through `POST /scheduler/run-now?key=...` on the receiver app, see src/main.py).
- Only one sweep at a time: a timer tick or "run now" while a sweep is running is skipped and
  reported as busy.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any

log = logging.getLogger("pixxi.scheduler")


class Scheduler:
    def __init__(self, orchestrator: Any, interval_seconds: float, scenario_id: str | None = None):
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self.orchestrator = orchestrator
        self.interval_seconds = interval_seconds
        self.scenario_id = scenario_id
        self._lock = threading.Lock()  # one sweep at a time
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sweeps = 0
        self.last: dict[str, Any] | None = None  # summary of the last finished sweep

    # -- one sweep ------------------------------------------------------------------------------
    def run_now(self, trigger: str = "manual") -> dict[str, Any]:
        """Run one sweep in this thread. Returns its summary, or {"status": "busy"} if one is running."""
        if not self._lock.acquire(blocking=False):
            log.info("scheduler: sweep skipped (%s), another sweep is running", trigger)
            return {"status": "busy", "trigger": trigger}
        started = datetime.now(timezone.utc)
        try:
            runs = self.orchestrator.sweep(scenario_id=self.scenario_id)
            summary = {
                "status": "completed", "trigger": trigger, "started": started.isoformat(),
                "finished": datetime.now(timezone.utc).isoformat(),
                "lead_runs": len(runs),
                "drafts": sum(1 for r in runs if r.get("notes_posted")),
                "errors": sum(1 for r in runs if r.get("outcome") == "error"),
            }
        except Exception as exc:  # never let the timer thread die
            log.exception("scheduler: sweep failed")
            summary = {"status": "error", "trigger": trigger, "started": started.isoformat(),
                       "error": f"{type(exc).__name__}: {exc}"}
        finally:
            self._lock.release()
        self.sweeps += 1
        self.last = summary
        log.info("scheduler: %s", summary)
        return summary

    def run_now_in_background(self, trigger: str = "manual") -> dict[str, Any]:
        """Start a sweep in a new thread and return at once (for the HTTP endpoint)."""
        if self.busy:
            return {"status": "busy", "trigger": trigger}
        threading.Thread(target=self.run_now, args=(trigger,), name="scheduler-run-now", daemon=True).start()
        return {"status": "started", "trigger": trigger}

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    # -- the timer ----------------------------------------------------------------------------------
    def start(self) -> None:
        """Start the timer thread. The first sweep runs after one interval, not at start-up."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
        self._thread.start()
        log.info("scheduler: started, one sweep every %.0f s", self.interval_seconds)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            self.run_now(trigger="timer")

    def status(self) -> dict[str, Any]:
        return {"running": self.running, "busy": self.busy, "interval_seconds": self.interval_seconds,
                "sweeps": self.sweeps, "last": self.last}

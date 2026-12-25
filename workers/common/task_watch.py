"""Whether the Conductor task a worker is running is still its to finish.

A step can be ended without its worker hearing of it: failed from the Conductor UI, cancelled with its run, or
retried after the server stopped waiting. Nothing told the worker, so it went on: run ee27aa05's measurement was failed
from the UI after 25 minutes, its retry started, and both replayed the same 15,331 traces side by side, each slowing
the other, the first for a result nobody would read. ``Watch`` asks the server for the task's status every
``EVERY_SECONDS`` while the work runs (a status poll, never a limit on how long the work may take) and says why the
work should stop once the task has ended. Long harness steps pass ``Watch.reason`` to what they run
(``check_execution.execute(stop_if=...)``, ``conformance.run(should_stop=...)``).
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger("coding-harness.workers.task-watch")

EVERY_SECONDS = 15.0
# A task in one of these is over: whatever its worker does next is thrown away by the server.
ENDED = frozenset({"COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "FAILED_WITH_TERMINAL_ERROR", "CANCELED",
                   "TIMED_OUT", "SKIPPED"})


def ended_reason(task: dict | None) -> str:
    """Why work for this task (as ``GET /tasks/{id}`` returns it) should stop, or "" while it is the worker's."""
    status = str((task or {}).get("status") or "")
    if status not in ENDED:
        return ""
    by = str((task or {}).get("workerId") or "")
    return f"the step was ended as {status}" + (f" by {by}" if by and status != "COMPLETED" else "") + \
        " while this worker was still on it"


class Watch:
    """Polls one task's status in a daemon thread. ``reason()`` is "" until the task has ended."""

    def __init__(self, task_id: str, *, every_s: float | None = None, fetch=None):
        self.task_id, self.every_s = str(task_id or ""), EVERY_SECONDS if every_s is None else every_s
        self._fetch, self._why, self._stop = fetch, "", threading.Event()

    def _get(self) -> dict:
        if self._fetch is not None:
            return self._fetch(self.task_id)
        from common import conductor_config
        return conductor_config.api("GET", f"/tasks/{self.task_id}") or {}

    def _run(self) -> None:
        while not self._stop.wait(self.every_s):
            try:
                why = ended_reason(self._get())
            except Exception:  # noqa: BLE001 - a status the server cannot give now is asked for again next time
                continue
            if why:
                self._why = why
                log.warning("task %s: %s", self.task_id, why)
                return

    def start(self) -> "Watch":
        if self.task_id:
            threading.Thread(target=self._run, name=f"task-watch-{self.task_id[:8]}", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def reason(self) -> str:
        return self._why

"""Mid-execution progress reporting for long-running Conductor tasks.

A coding_agent task can run for minutes across many turns. Conductor only sees the
final TaskResult when the worker function returns, so without this the UI shows a
task stuck "IN_PROGRESS" with no detail. ``ProgressReporter`` pushes interim
IN_PROGRESS updates (status + current output_data) so users can watch turns arrive:

  * after every turn (the agent's ``on_turn`` callback → ``update``), and
  * at least every ``heartbeat_s`` seconds regardless — the background thread pushes
    the latest snapshot even when a single turn runs longer than that, so the task
    never looks frozen.

ALL HTTP pushes happen on the reporter's background thread: ``update()`` only
records the snapshot and wakes the thread. That keeps the per-turn path free of
blocking I/O, which matters because the async coding_agent worker calls it from
the AsyncTaskRunner's shared event loop — a blocking push there would stall every
concurrently running task.

Interim updates use ``TaskResourceApi.update_task`` with status IN_PROGRESS. When the
worker function later returns its terminal TaskResult, the poller's own update
overwrites this with COMPLETED/FAILED. Push failures are swallowed — a progress
update must never break the actual task.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from typing import Any

from conductor.client.http.api.task_resource_api import TaskResourceApi
from conductor.client.http.api_client import ApiClient
from conductor.client.http.models.task_result_status import TaskResultStatus
from common.conductor_config import configuration_from_env

log = logging.getLogger("coding_agent.progress")

# One shared API client for interim updates (thread-safe for our use: independent
# update_task calls). Built lazily from the same env Configuration the worker uses.
_API: TaskResourceApi | None = None

# How long a running task stays invisible to other pollers after each heartbeat: ten heartbeats.
LEASE_SECONDS = 300


def _api() -> TaskResourceApi:
    global _API
    if _API is None:
        _API = TaskResourceApi(ApiClient(configuration=configuration_from_env()))
    return _API


class ProgressReporter:
    """Pushes IN_PROGRESS snapshots for one running task."""

    def __init__(self, task: Any, heartbeat_s: float = 30.0) -> None:
        self._task = task
        prior = getattr(task, "output_data", None) or {}
        checkpoint = prior.get("agentCheckpoint") if prior.get("running") else None
        self._checkpoint = dict(checkpoint) if isinstance(checkpoint, dict) else {}
        self._legacy = prior.get("sessionId") if prior.get("running") and not checkpoint else None
        self._heartbeat_s = heartbeat_s
        self._lock = threading.Lock()          # guards _latest / _seq
        self._push_lock = threading.Lock()     # serializes HTTP pushes, orders them
        self._latest: dict[str, Any] = {"status": "IN_PROGRESS", "turns": [], "numTurns": 0}
        self._seq = 0                           # bumped on every update(); monotonic
        self._pending_reads: list[str] = []
        self._read_cursor: tuple[str, int] | None = None
        self._pushed_seq = -1                   # highest seq actually sent
        self._started = time.monotonic()
        self._last_push = 0.0
        self._stop = threading.Event()
        self._wake = threading.Event()         # set by update() → immediate push
        self._thread: threading.Thread | None = None

    # --- public API ----------------------------------------------------------
    def start(self) -> "ProgressReporter":
        """Begin the heartbeat thread. Safe to call once."""
        self._thread = threading.Thread(target=self._heartbeat_loop, daemon=True,
                                        name="coding_agent-progress")
        self._thread.start()
        return self

    def bind_session(self, worktree: str, tier: dict, role: str) -> str:
        """Resume only a redelivery of this agent task, on its original backend and tree."""
        scope = [self._task.workflow_instance_id, self._task.task_id, os.path.realpath(worktree), role,
                 *(tier.get(k) for k in ("agent", "model", "endpoint", "host"))]
        key = hashlib.sha256(json.dumps(scope, default=str).encode()).hexdigest()
        # Before scoped checkpoints, a Claude heartbeat carried only the provider
        # ID. Recover it only when that transcript belongs to this exact checkout.
        if self._legacy and tier.get("agent") == "claude":
            try:
                from claude_agent_sdk import get_session_info
                info = get_session_info(self._legacy, directory=worktree)
                if info and info.cwd and os.path.realpath(info.cwd) == os.path.realpath(worktree):
                    self._checkpoint = {"scope": key, "sessionId": self._legacy}
            except (ImportError, OSError, ValueError):
                log.warning("Cannot verify the legacy session for task %s", self._task.task_id)
            self._legacy = None
        with self._lock:
            if self._checkpoint.get("scope") != key:
                self._checkpoint = {"scope": key}
            return self._checkpoint.get("sessionId", "")

    def session_turn(self, output: dict[str, Any]) -> None:
        """Stateless completions also have request IDs. Only an agent session can resume."""
        if output.get("sessionId"):
            with self._lock:
                self._checkpoint["sessionId"] = output["sessionId"]
        self.update(output)

    def update(self, output: dict[str, Any]) -> None:
        """Record the latest partial output and wake the pusher thread (per-turn
        path). No I/O here — safe to call from an event loop or any thread."""
        with self._lock:
            self._seq += 1
            self._latest = output
            # Every turn's tools and commands go to the task's log, so the Conductor UI shows what the session did,
            # not just that it is running (chore R087 ran 257 steps with an empty log, 2026-12-13). Queued here,
            # once per turn, so a burst between heartbeats survives even when a driver's rolling window (the native
            # driver keeps the last 20 turns) drops older turns before the next push.
            turns = output.get("turns")
            if turns and isinstance(turns[-1], dict):
                turn = turns[-1]
                cursor = (output.get("sessionId", ""), turn.get("turn", 0))
                if cursor != self._read_cursor and (turn.get("tools") or turn.get("commands")):
                    tools = ",".join(str(t) for t in turn.get("tools") or [])
                    commands = " | ".join(str(c)[:300] for c in turn.get("commands") or [])
                    self._pending_reads.append(f"turn={cursor[1]} tool={tools} {commands}".rstrip())
                    self._read_cursor = cursor
        self._wake.set()

    def ended(self) -> bool:
        """True once the server has ended this task under the worker: its run was stopped or terminated, so
        the task is CANCELED and nothing will read its result. A worker that waits on something outside
        itself (an approver's decision) asks this each time round, or it waits for as long as the process
        lives: a permission wait outlived its stopped run by 26 hours, kept the Mac awake and kept its worker
        generation from ever exiting (task R123, run R282). A server that cannot be asked is not an
        answer; the wait goes on."""
        try:
            status = _api().get_task(self._task.task_id).status
        except Exception:  # noqa: BLE001
            return False
        return str(status) not in ("IN_PROGRESS", "SCHEDULED")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()  # unblock the wait so the thread exits promptly
        if self._thread is not None:
            self._thread.join()

    def __enter__(self) -> "ProgressReporter":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # --- internals -----------------------------------------------------------
    def _heartbeat_loop(self) -> None:
        # Two triggers, one thread: a per-turn update() sets _wake for an immediate
        # push; otherwise wake every 2s and push when >heartbeat_s has elapsed since
        # the last one, so a turn longer than the interval still emits liveness.
        while not self._stop.is_set():
            woken = self._wake.wait(2.0)
            if self._stop.is_set():
                break
            if woken:
                self._wake.clear()
                self._push()
            elif time.monotonic() - self._last_push >= self._heartbeat_s:
                self._push()

    def _push(self) -> None:
        # Serialize pushes and drop any that would move the snapshot backwards: the
        # per-turn (asyncio) and heartbeat (thread) paths can race, and an older
        # snapshot arriving last would make progress appear to jump back.
        with self._push_lock:
            with self._lock:
                seq = self._seq
                out = dict(self._latest)
                if self._checkpoint.get("sessionId"):
                    out["agentCheckpoint"] = dict(self._checkpoint)
                reads = self._pending_reads.copy()
            if seq < self._pushed_seq:
                return
            self._pushed_seq = seq
            self._last_push = time.monotonic()
            try:
                tr = self._task.to_task_result(TaskResultStatus.IN_PROGRESS)
                out.setdefault("status", "IN_PROGRESS")
                out["running"] = True
                out["elapsedSeconds"] = round(time.monotonic() - self._started, 1)
                tr.output_data = out
                # An IN_PROGRESS update re-queues the task after callbackAfterSeconds (the server's
                # updateTask postpones it). At 0, every heartbeat made the RUNNING task pollable at
                # once: a backend session was delivered 9 times and three sessions of run R066 ran
                # twice. Each heartbeat (every turn, at least every heartbeat_s) pushes it out again,
                # so it never resurfaces while this worker lives; if the worker dies, the task is
                # pollable again LEASE_SECONDS later and another worker takes it over.
                tr.callback_after_seconds = LEASE_SECONDS
                for line in reads:
                    tr.log(line)
                _api().update_task(tr)
                with self._lock:
                    del self._pending_reads[:len(reads)]
            except Exception as e:  # noqa: BLE001 — progress must never break the task
                log.debug("progress update failed (continuing): %s", e)

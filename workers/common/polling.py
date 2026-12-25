"""Harness-level polling defaults for the Conductor Python SDK.

The pinned SDK currently sends ``timeout=100`` for every batch poll regardless
of the worker's ``poll_timeout`` setting.  Override that transport argument in
one place so a task type still has one poller, while idle queues use long polls.

The same patch bounds how long the poller waits for the poll *response*. The
server answers a batch poll within its ``timeout`` (a task arrived, or the long
poll expired), so a response that has not arrived well after that is a lost
one, not a slow one. conductor-python 1.3.11 passes ``timeout=None`` to httpx
for every request, which disables the client's 120 s default rather than
applying it; the ``coding_agent`` poller (pid 60595, 2026-11-07) sat in
``recv`` on a never-answered poll for over an hour with its queue holding a
SCHEDULED task, and nothing in the fleet noticed. A poll is a queue-polling
interval, not an execution deadline: when the bound trips the SDK logs the
failure, backs off and polls again; no running task is touched.
"""

from __future__ import annotations

import time
from functools import partial, update_wrapper
from urllib.parse import urlsplit
import os


def _execute_with_sleep_inhibition(function, task_name: str, task):
    from common import check_execution

    with check_execution.prevent_idle_system_sleep(f"Conductor task {task_name}"):
        return function(task)


def _sleep_inhibited(function, task_name: str):
    if getattr(function, "_conductor_harness_sleep_inhibited", False):
        return function
    wrapped = partial(_execute_with_sleep_inhibition, function, task_name)
    update_wrapper(wrapped, function)
    wrapped._conductor_harness_sleep_inhibited = True
    return wrapped


def _local_server() -> bool:
    host = urlsplit(os.environ.get("CONDUCTOR_SERVER_URL") or "http://localhost:8080/api").hostname
    return host in {"localhost", "127.0.0.1", "::1"}


def poll_timeout_ms() -> int:
    # Idle polls occupied 194 of 200 local Tomcat threads and delayed the JVM dashboard by 37 s.
    default = 200 if _local_server() else 5_000
    try:
        return max(100, min(30_000, int(os.environ.get("CONDUCTOR_POLL_TIMEOUT_MS", default))))
    except ValueError:
        return default


def poll_interval_ms() -> int:
    default = 1_000 if _local_server() else 500
    try:
        return max(100, min(5_000, int(os.environ.get("CONDUCTOR_POLL_INTERVAL_MS", default))))
    except ValueError:
        return default


POLL_RESPONSE_GRACE_S = 30.0
POLL_CONNECT_BOUND_S = 10.0


def poll_response_bound() -> tuple[float, float]:
    """``(connect, read)`` seconds the poller waits for one batch-poll response.

    The read bound is the server's own long-poll timeout plus a grace period,
    so a healthy long poll can never trip it; only a response that is not
    coming does. The value is a ``_request_timeout`` for the poll call alone.
    """
    return (POLL_CONNECT_BOUND_S, poll_timeout_ms() / 1000.0 + POLL_RESPONSE_GRACE_S)


# No task type runs single-file: a program's ranks fork several teams whose board steps (standups,
# integrations, commits, folds) arrive together, and one thread per type queued them behind each other.
MIN_WORKER_THREADS = 4
def host_sessions() -> int:
    """How many agent sessions this host runs at once: one per GB of its memory, three quarters of it (a session uses
    ~0.3-0.9 GB and mostly waits on its model), at least 32. A fixed 32 capped every swarm on a 128 GB host at 32
    sessions while it had room for three times that (2026-12-03)."""
    try:
        gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except (ValueError, OSError, AttributeError):
        return 32
    return max(32, int(gb * 0.75))


def item_step_threads() -> int:
    """Threads for the short steps around each session (an item's model policy, prep, review start, release): a
    quarter of the host's sessions, at least 16. At the default 4, a wave of 96 items would queue 24 deep for a
    one-second step before any session started (measured: 1.9 s of queue for 12 at once, QA run 17c8e2dc)."""
    return max(16, host_sessions() // 4)


# The most threads one task type may run (agent sessions per host for coding_agent).
MAX_WORKER_THREADS = host_sessions()


def worker_thread_count(task_name: str, current: int) -> int:
    """Resolve an operator concurrency floor for one task type.

    A concurrency bound is not an execution deadline: it decides how many tasks
    may run at once, never how long a running task may take. It only ever
    *raises* the value a worker declared (never below ``MIN_WORKER_THREADS``), so an
    explicit decorator setting made for a heavy task can never be silently lowered by a
    broad env var.
    """
    current = max(int(current or 1), MIN_WORKER_THREADS)
    specific = os.environ.get(f"CONDUCTOR_WORKER_THREADS_{task_name.upper()}")
    general = os.environ.get("CONDUCTOR_WORKER_THREADS")
    for value in (specific, general):
        if not value:
            continue
        try:
            requested = max(1, min(MAX_WORKER_THREADS, int(value)))
        except ValueError:
            continue
        return max(current, requested)
    return current


def _draining() -> bool:
    from common import source_watch
    return source_watch.draining()


def configure_sdk_polling() -> None:
    """Patch the SDK request boundary before worker processes are spawned."""
    from conductor.client.http.api.async_task_resource_api import AsyncTaskResourceApi
    from conductor.client.http.api.task_resource_api import TaskResourceApi

    if not getattr(TaskResourceApi, "_conductor_harness_poll_patch", False):
        original_sync = TaskResourceApi.batch_poll

        def batch_poll(self, tasktype, **kwargs):
            if _draining():
                # A reload is pending: claim nothing, let in-flight work finish (common.source_watch).
                time.sleep(poll_interval_ms() / 1000.0)
                return []
            kwargs["timeout"] = poll_timeout_ms()
            kwargs["_request_timeout"] = poll_response_bound()
            return original_sync(self, tasktype, **kwargs)

        TaskResourceApi.batch_poll = batch_poll
        TaskResourceApi._conductor_harness_poll_patch = True

    if not getattr(AsyncTaskResourceApi, "_conductor_harness_poll_patch", False):
        original_async = AsyncTaskResourceApi.batch_poll

        async def batch_poll(self, tasktype, **kwargs):
            if _draining():
                import asyncio
                await asyncio.sleep(poll_interval_ms() / 1000.0)
                return []
            kwargs["timeout"] = poll_timeout_ms()
            kwargs["_request_timeout"] = poll_response_bound()
            return await original_async(self, tasktype, **kwargs)

        AsyncTaskResourceApi.batch_poll = batch_poll
        AsyncTaskResourceApi._conductor_harness_poll_patch = True


def configure_registered_workers() -> None:
    """Set non-aborting poll behavior and mandatory in-flight lease renewal."""
    from conductor.client.automator.task_handler import _decorated_functions

    for (task_name, _domain), record in _decorated_functions.items():
        if record.get("poll_timeout", 100) == 100:
            record["poll_timeout"] = poll_timeout_ms()
        if record.get("poll_interval", 100) == 100:
            record["poll_interval"] = poll_interval_ms()
        # OSS Conductor normalizes responseTimeoutSeconds=0 to its server
        # default. Continuous lease renewal prevents that internal lease from
        # becoming a wall-clock deadline for healthy running work.
        record["lease_extend_enabled"] = True
        record["thread_count"] = worker_thread_count(task_name, int(record.get("thread_count") or 1))
        # Lease renewal cannot run while a laptop worker is suspended. Hold a
        # host power assertion only while this worker function is active.
        record["func"] = _sleep_inhibited(record["func"], task_name)



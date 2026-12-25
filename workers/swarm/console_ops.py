"""The console's requests to this worker: what needs this machine's disk (docs/workers.md).

A run's repository and worktrees live on the worker that ran it. A console on another machine sends each request that
needs them (the Files tab, a diff, a merge, a pull request, a follow-up's checkout, a launch's checks) as a
``console_op`` task in the run's worker domain; this worker runs the console's own function for it, from
``console/app.py`` (``OPS``), and returns the answer. Only the operations in that table are accepted, and each takes a
run id or a folder, never a command.
"""
from __future__ import annotations

import os
import sys

from conductor.client.worker.worker_task import worker_task

from common.results import fail, ok

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _console():
    for path in (_REPO, os.path.join(_REPO, "console")):  # the console imports some of its own files by name
        if path not in sys.path:
            sys.path.insert(0, path)
    from console import app
    return app


@worker_task(task_definition_name="console_op")
def console_op(task):
    """Run one of the console's operations here. Input ``{op, args}``; output ``{result}``."""
    i = task.input_data or {}
    op = str(i.get("op") or "")
    try:
        result = _console().run_op(op, dict(i.get("args") or {}))
        return ok(task, {"result": result}, [f"[console_op] {op}"])
    except Exception as e:  # noqa: BLE001 - the console shows why
        return fail(task, "console_op", e, terminal=True)

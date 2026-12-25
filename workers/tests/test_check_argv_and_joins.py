"""How a check command becomes an argv, and why every JOIN is synchronous."""
import json
import os

import common  # noqa: F401 -- sys.path shim
from common import check_execution


def test_check_argv_refuses_shell_operators():
    assert check_execution.check_argv("python -m pytest tests/x.py -k 'set or get'") == [
        "python", "-m", "pytest", "tests/x.py", "-k", "set or get"]
    for bad in ("a | b", "a && b", "a > out", ""):
        try:
            check_execution.check_argv(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def _walk(tasks):
    for t in tasks:
        yield t
        for k in ("loopOver", "defaultCase"):
            yield from _walk(t.get(k) or [])
        for b in (t.get("decisionCases") or {}).values():
            yield from _walk(b)
        for b in t.get("forkTasks") or []:
            yield from _walk(b)


def test_every_join_is_synchronous_so_a_finished_branch_is_seen_at_once():
    """Conductor evaluates an asynchronous JOIN with exponential backoff once it has been polled
    more than systemTaskPostponeThreshold (200) times: a JOIN that waited on a 7-minute build was
    re-evaluated every 30 s (the systemTaskWorkerCallbackDuration cap), so each join noticed its finished
    branch up to 30 s late — 73 s of a 10-minute run spent in no task (run b00146a9). joinMode SYNC
    evaluates the JOIN on every system-task poll (50 ms) instead."""
    root = os.path.join(os.path.dirname(__file__), "..", "workflows")
    joins = {}
    for name in sorted(os.listdir(root)):
        if not name.endswith(".json"):
            continue
        wf = json.load(open(os.path.join(root, name)))
        for t in _walk(wf.get("tasks") or []):
            if t.get("type") == "JOIN":
                joins[f"{name}:{t['taskReferenceName']}"] = t.get("joinMode")
    assert joins and {"swarm.json:work_join", "swarm.json:designs_join"} <= set(joins)
    assert [k for k, mode in joins.items() if mode != "SYNC"] == []

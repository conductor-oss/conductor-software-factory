"""A duplicate delivery of a coding_agent task in another worker process answers with the primary's own result
(coding_agent/tasks.py ``_host_result_put``, ``_host_result_get``, ``_prune_host_results``).

It answered FAILED ("its result stands"), and when its update reached Conductor first, Conductor failed the task and
retried it: run 9ba7a2cf's repair-docker-network-preflight lost a finished 37-minute session and started over
(2026-12-03). No session runs here: the agent itself is a fake."""
from __future__ import annotations

import os
import time
import uuid

from conductor.client.http.models.task import Task
from conductor.client.http.models.task_result_status import TaskResultStatus

from coding_agent import tasks as ca
from common.results import fail, ok, wait


def _task(task_id: str, **inputs) -> Task:
    """A Conductor task with an id of its own: the in-process flight cache answers a second delivery of one id."""
    return Task(input_data=dict(inputs), task_id=task_id, workflow_instance_id="wf-host-results",
                worker_id="test-worker", task_def_name="coding_agent")


def _own_flight_dir(monkeypatch, tmp_path):
    flights = tmp_path / "flights"
    flights.mkdir()
    monkeypatch.setattr(ca, "_HOST_FLIGHT_DIR", str(flights))
    return flights


def test_a_kept_result_is_answered_as_the_duplicate_deliverys_own_with_its_status_output_and_reason(
        tmp_path, monkeypatch):
    _own_flight_dir(monkeypatch, tmp_path)
    tid = f"kept-{uuid.uuid4().hex}"
    primary = _task(tid)
    ca._host_result_put(tid, fail(primary, "coding_agent", "the build broke"))
    got = ca._host_result_get(_task(tid))
    assert got.task_id == tid and got.status == TaskResultStatus.FAILED
    assert got.output_data == {"error": "the build broke", "context": "coding_agent"}
    assert got.reason_for_incompletion == "coding_agent: the build broke"
    ca._host_result_put(tid, ok(primary, {"summary": "built", "files": ["a.go"]}))   # the latest result wins
    got = ca._host_result_get(_task(tid))
    assert got.status == TaskResultStatus.COMPLETED and got.output_data == {"summary": "built", "files": ["a.go"]}
    # Nothing kept: no answer, and the duplicate runs the task itself.
    assert ca._host_result_get(_task(f"none-{uuid.uuid4().hex}")) is None
    ca._host_result_put(tid + "-nothing", None)
    assert ca._host_result_get(_task(tid + "-nothing")) is None


def test_only_kept_results_older_than_the_housekeeping_age_are_removed_and_lock_files_stay(tmp_path, monkeypatch):
    """A lock file a delivery is about to lock must never go (a duplicate session could start); a result is one file
    per session, as large as its output, and would otherwise stay for good."""
    flights = _own_flight_dir(monkeypatch, tmp_path)
    now = time.time()
    old = now - ca.HOST_RESULT_KEPT_S - 60
    for name, mtime in (("old.result.json", old), ("new.result.json", now - 60), ("old.lock", old),
                        ("old.result.json.tmp", old)):
        (flights / name).write_text("{}")
        os.utime(flights / name, (mtime, mtime))
    assert ca._prune_host_results(now) == 1
    assert sorted(os.listdir(flights)) == ["new.result.json", "old.lock", "old.result.json.tmp"]
    monkeypatch.setattr(ca, "_HOST_FLIGHT_DIR", str(tmp_path / "never-made"))
    assert ca._prune_host_results(now) == 0


def _duplicate(monkeypatch, tmp_path, agent):
    """This delivery as the duplicate: another process held the task's host lock (here released at once), and the
    agent session it would run is ``agent``."""
    lock = open(tmp_path / "held.lock", "a+")
    monkeypatch.setattr(ca, "_host_flight_lock", lambda task_id: (lock, False))
    monkeypatch.setattr(ca, "_coding_agent", agent)


def test_a_duplicate_delivery_answers_with_the_primarys_result_its_usage_limit_wait_included_and_runs_no_session(
        tmp_path, monkeypatch):
    """The primary answered "deliver again" (a usage limit); a duplicate answering FAILED beside it would end the task."""
    _own_flight_dir(monkeypatch, tmp_path)
    tid = f"dup-wait-{uuid.uuid4().hex}"
    ca._host_result_put(tid, wait(_task(tid), 30, {"status": "WAITING", "waiting": "usage limit"}))
    sessions = []

    async def agent(task):
        sessions.append(task.task_id)
        return ok(task, {"summary": "a second session"})
    _duplicate(monkeypatch, tmp_path, agent)
    out = ca.coding_agent(_task(tid, worktreePath=str(tmp_path)))
    assert sessions == []
    assert out.status == TaskResultStatus.IN_PROGRESS and out.output_data["waiting"] == "usage limit"


def test_a_duplicate_delivery_whose_primary_left_no_result_runs_the_task_itself_and_keeps_its_result(
        tmp_path, monkeypatch):
    """The primary's process died before it had a result (its lock went with it): this delivery holds the lock now."""
    _own_flight_dir(monkeypatch, tmp_path)
    tid = f"dup-none-{uuid.uuid4().hex}"
    sessions = []

    async def agent(task):
        sessions.append(task.task_id)
        return ok(task, {"summary": "built by the duplicate"})
    _duplicate(monkeypatch, tmp_path, agent)
    out = ca.coding_agent(_task(tid, worktreePath=str(tmp_path)))
    assert sessions == [tid] and out.status == TaskResultStatus.COMPLETED
    kept = ca._host_result_get(_task(tid))   # what a third delivery would answer with
    assert kept.status == TaskResultStatus.COMPLETED and kept.output_data == {"summary": "built by the duplicate"}


def test_the_primary_keeps_its_usage_limit_wait_for_a_duplicate_before_it_releases_the_lock(tmp_path, monkeypatch):
    """The wait is worked out before the lock goes, so a duplicate waiting on the lock reads the wait, not the FAILED
    session result it came from."""
    _own_flight_dir(monkeypatch, tmp_path)
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))   # the wait is noted on the run's board
    tid = f"primary-wait-{uuid.uuid4().hex}"

    async def agent(task):
        return fail(task, "coding_agent", "You've hit your usage limit. Try again in 3 hours 20 minutes.")
    monkeypatch.setattr(ca, "_coding_agent", agent)
    out = ca.coding_agent(_task(tid, worktreePath=str(tmp_path)))
    assert out.status == TaskResultStatus.IN_PROGRESS and out.output_data["waiting"] == "usage limit"
    kept = ca._host_result_get(_task(tid))
    assert kept.status == TaskResultStatus.IN_PROGRESS and kept.output_data["waiting"] == "usage limit"

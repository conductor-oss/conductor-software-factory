"""A restart must not strand a task the previous worker generation was running (run 373cac75)."""
import logging
import pathlib
from urllib.error import HTTPError, URLError

from common import orphans

HOST, BEFORE = "worker-1", 1000
ME = orphans.generation_identity(HOST, BEFORE, 4242)
assert ME == "worker-1/1000/4242" and orphans.generation_identity(HOST, BEFORE) == "worker-1/1000"
LEFT = {"taskId": "t1", "taskDefName": "test_plan_resolve", "status": "IN_PROGRESS", "workerId": "worker-1/400",
        "startTime": 500, "referenceTaskName": "initial_plan"}


def test_only_a_task_an_earlier_generation_of_this_host_claimed_is_orphaned():
    pick = lambda task: orphans.orphaned({"tasks": [task]}, ["test_plan_resolve"], identity=ME, before_ms=BEFORE,  # noqa: E731
                                         alive=lambda pid: pid == 4242)
    assert pick(LEFT) == [LEFT]                                       # an identity without a pid: by start time
    assert pick({**LEFT, "startTime": 1500}) == []
    assert pick({**LEFT, "workerId": "worker-1/400/9"}) == [{**LEFT, "workerId": "worker-1/400/9"}]  # its leader is gone
    assert pick({**LEFT, "workerId": "worker-1/400/4242", "startTime": 1500}) == []  # its leader still runs
    assert pick({**LEFT, "workerId": ME}) == []                       # claimed by this generation
    assert pick({**LEFT, "workerId": ME, "startTime": 1}) == []       # ...whatever the clocks say
    assert pick({**LEFT, "workerId": "worker-2/400"}) == []           # another host may still be running it
    assert pick({**LEFT, "workerId": "worker-10/400"}) == []          # a prefix is not this host
    assert pick({**LEFT, "taskDefName": "verify"}) == []              # polled by another fleet
    assert pick({**LEFT, "status": "COMPLETED"}) == []
    # A session between its progress reports is SCHEDULED on this server: claimed by a gone generation, it is left too
    # (ten sessions waited out their five-minute callback after the restart of 2026-12-19); never claimed, it is not.
    gone = {**LEFT, "status": "SCHEDULED", "workerId": "worker-1/400/9"}
    assert pick(gone) == [gone] and pick({**gone, "workerId": ""}) == []
    # A worker older than generation identities: judged by its start time.
    legacy = {**LEFT, "workerId": HOST}
    assert pick(legacy) == [legacy]
    assert pick({**legacy, "startTime": 1500}) == [] and pick({**legacy, "startTime": 0}) == []


def test_reclaim_requeues_without_spending_a_retry_and_survives_a_bad_workflow(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=orphans.log.name)
    calls = []

    def fake(method, path, body=None, session=None):
        calls.append((method, path, body))
        if "search" in path:
            return {"results": [{"workflowId": "bad"}, {"workflowId": "w1"}]}
        if path.startswith("/workflow/bad"):
            raise ValueError("unreadable")
        if path.startswith("/workflow/w1"):
            return {"tasks": [LEFT, {**LEFT, "taskId": "t2", "workerId": ME}]}
        return "t1"

    monkeypatch.setattr(orphans, "_call", fake)
    monkeypatch.setattr(orphans, "_session", lambda: ("http://c/api", {}))
    assert orphans.reclaim(["test_plan_resolve"], identity=ME, before_ms=BEFORE) == ["t1"]
    assert calls[-1] == ("POST", "/tasks", {"workflowInstanceId": "w1", "taskId": "t1", "status": "IN_PROGRESS",
                                            "callbackAfterSeconds": 0, "workerId": ME})
    assert [(r.levelname, r.exc_info[0]) for r in caplog.records if r.exc_info] == [("DEBUG", ValueError)]


def test_a_missing_execution_is_skipped_but_other_read_and_requeue_errors_are_reported(monkeypatch, caplog):
    workflows = ["gone", "forbidden", "unavailable", "failed-update", "live"]
    monkeypatch.setattr(orphans, "_session", lambda: ("http://c/api", {}))
    monkeypatch.setattr(orphans, "_running_workflow_ids", lambda session: workflows)
    updates = []

    def call(method, path, body=None, session=None):
        if method == "GET":
            wid = path.split("/")[2].split("?")[0]
            status = {"gone": 404, "forbidden": 403, "unavailable": 503}.get(wid)
            if status:
                raise HTTPError(path, status, "", {}, None)
            return {"tasks": [LEFT]}
        updates.append(body["workflowInstanceId"])
        if body["workflowInstanceId"] == "failed-update":
            raise HTTPError(path, 404, "", {}, None)

    monkeypatch.setattr(orphans, "_call", call)
    assert orphans.reclaim(["test_plan_resolve"], identity=ME, before_ms=BEFORE) == ["t1"]
    assert updates == ["failed-update", "live"]
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == [
        "Could not check workflow forbidden for tasks left behind (HTTP 403)",
        "Could not check workflow unavailable for tasks left behind (HTTP 503)",
        "Could not requeue task t1 in workflow failed-update (HTTP 404)"]
    assert all(r.exc_info is None for r in caplog.records)


def test_a_connection_failure_during_search_logs_one_line(monkeypatch, caplog):
    def offline(*args, **kwargs):
        raise URLError("Connection refused\nby peer")

    monkeypatch.setattr(orphans, "_session", lambda: ("http://c/api", {}))
    monkeypatch.setattr(orphans, "_call", offline)
    orphans.reclaim_in_background([], identity=ME, before_ms=BEFORE, every_s=0).join()
    assert caplog.messages == ["Could not scan Conductor for tasks left behind (Connection refused by peer)"]
    assert caplog.records[0].exc_info is None


def test_search_is_paged(monkeypatch):
    pages = [[{"workflowId": str(i)} for i in range(orphans._PAGE)], [{"workflowId": "last"}]]
    seen = []

    def fake(method, path, body=None, session=None):
        seen.append(path)
        return {"results": pages.pop(0) if pages else []}
    monkeypatch.setattr(orphans, "_call", fake)
    monkeypatch.setattr(orphans, "_session", lambda: ("http://c/api", {}))
    assert len(orphans._running_workflow_ids()) == orphans._PAGE + 1
    assert any("PAUSED" in p for p in seen)  # a paused run's tasks were claimed too


def test_every_generation_polls_under_its_identity_and_reclaims_after_its_pollers_start():
    source = (pathlib.Path(__file__).parent.parent / "main.py").read_text()
    ident, tag, start, sweep = (source.index("identity = orphans.generation_identity("),
                                source.index('record["worker_id"] = identity'),
                                source.index("handler.start_processes()"), source.index("orphans.reclaim_in_background"))
    assert ident < tag < start < sweep

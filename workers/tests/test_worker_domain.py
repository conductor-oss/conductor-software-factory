"""Worker domains (common/worker_domain.py, docs/workers.md): one Conductor, several worker machines, each run pinned to
one machine; shared mode for the system offered as a service."""
from __future__ import annotations

import os

import pytest

from common import worker_domain as wd


def test_a_worker_is_named_by_its_owner_else_by_its_machine(monkeypatch):
    monkeypatch.setenv("WORKER_DOMAIN", "Alex's Laptop")
    assert wd.name() == "alex-s-laptop"
    monkeypatch.delenv("WORKER_DOMAIN")
    import common.retrospective as retro
    monkeypatch.setattr(retro, "host", lambda: "workstation")
    assert wd.name() == "workstation"
    assert wd.normalise("  CI box #2 ") == "ci-box-2"


def test_domains_are_on_unless_switched_off_for_the_service_setup(monkeypatch):
    assert wd.enabled() and not wd.drain_shared() and wd.local() == "test-worker"
    assert wd.task_to_domain("alpha") == {"*": "alpha"}
    assert wd.start_body({"name": "swarm"}, "alpha") == {"name": "swarm_coder", "taskToDomain": {"*": "alpha"}}
    assert wd.start_body({"name": "swarm"}, "") == {"name": "swarm_coder"}
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    assert not wd.enabled() and wd.local() == "" and wd.task_to_domain("alpha") is None
    assert wd.start_body({"name": "swarm"}, "alpha") == {"name": "swarm_coder"}


def test_each_task_is_polled_in_the_machines_domain_and_in_the_shared_queue_while_draining():
    records = {("coding_agent", None): {"domain": None, "thread_count": 4}, ("pinned", "gpu"): {"domain": "gpu"}}
    both = wd.domain_records(records, "alpha", drain=True)
    assert set(both) == {("coding_agent", "alpha"), ("coding_agent", None), ("pinned", "gpu")}
    assert both[("coding_agent", "alpha")]["domain"] == "alpha" and both[("coding_agent", None)]["domain"] is None
    assert both[("coding_agent", "alpha")]["thread_count"] == 4
    only = wd.domain_records(records, "alpha", drain=False)
    assert set(only) == {("coding_agent", "alpha"), ("pinned", "gpu")}
    assert wd.domain_records(records, "", drain=True) == records  # shared mode: as registered


def test_the_workers_online_are_the_domains_that_polled_in_the_last_half_minute():
    now = 1_000_000_000
    rows = [{"domain": "alpha", "lastPollTime": now - 2_000}, {"domain": "beta", "lastPollTime": now - 120_000},
            {"lastPollTime": now}, {"domain": "Alpha", "lastPollTime": now - 1_000}]
    assert wd.online(rows, now_ms=now) == ["alpha"]


def test_a_worker_acts_only_on_its_own_domains_runs_and_on_unpinned_runs_while_draining(monkeypatch):
    mine, theirs, unpinned = {"taskToDomain": {"*": "test-worker"}}, {"taskToDomain": {"*": "beta"}}, {"taskToDomain": {}}
    assert wd.owns(mine) and not wd.owns(theirs) and not wd.owns(unpinned)
    monkeypatch.setenv("WORKER_DRAIN_SHARED", "on")
    assert wd.owns(unpinned)
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    assert not wd.owns(theirs) and wd.owns(unpinned)


def test_recovery_leaves_another_machines_failed_run_to_that_machine(monkeypatch):
    from common import run_recovery
    now = 1_000_000.0
    rows = [{"workflowId": "mine", "workflowType": "swarm", "endTime": int((now - 60) * 1000), "taskToDomain": {"*": "test-worker"}},
            {"workflowId": "theirs", "workflowType": "swarm", "endTime": int((now - 60) * 1000), "taskToDomain": {"*": "beta"}}]
    monkeypatch.setattr(run_recovery, "_api", lambda m, p, b=None: {"results": rows})
    assert [r["id"] for r in run_recovery.failed_runs(now)] == ["mine"]


def test_a_continuation_starts_on_the_failed_runs_own_domain(tmp_path, monkeypatch):
    from common import budget_gate, git, permissions, run_recovery
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    calls = []

    def api(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET":
            return {"workflowName": "swarm", "output": {}, "taskToDomain": {"*": "test-worker"},
                    "input": {"repoPath": "/repo", "ceilingUsd": "10"},
                    "tasks": [{"referenceTaskName": "setup", "outputData": {"branch": "swarm/x"}}]}
        return "new-run"
    monkeypatch.setattr(run_recovery, "_api", api)
    monkeypatch.setattr(git, "live_checkout", lambda p: p)
    monkeypatch.setattr(git, "continuation_checkout", lambda r, b: "/repo/.cc-worktrees/continue")
    monkeypatch.setattr(permissions, "ceiling", lambda run, given: 10.0)
    monkeypatch.setattr(budget_gate, "read_spend", lambda run: {"usd": 1.0})
    assert run_recovery.continue_as_new("old") == "new-run"
    start = next(c[2] for c in calls if c[0] == "POST")
    assert start["taskToDomain"] == {"*": "test-worker"}


def test_a_standing_grant_made_on_one_machine_reaches_the_workers_on_another(tmp_path, monkeypatch):
    """Grants were files on the console's machine, read by workers from their own: with the console elsewhere a grant
    never reached a worker. They are on the board now, which every machine shares."""
    from common import permissions
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "shared-board"))
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "console-home"))
    permissions._remember("github.com/acme/app", {"id": "g1", "kind": "network", "target": "pypi.org", "by": "human:a"})
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "worker-home"))  # another machine, the same board
    assert [g["target"] for g in permissions.standing("github.com/acme/app")] == ["pypi.org"]
    assert permissions.standing("github.com/acme/other") == []


class _FakePg:
    def __init__(self):
        self.rows = {}

    def list(self, prefix):
        return sorted(k for k in self.rows if k.startswith(prefix))

    def put(self, key, data):
        self.rows[key] = data

    def get(self, key):
        return self.rows.get(key)


def test_the_whole_board_moves_to_postgres_byte_for_byte_and_can_be_moved_again(tmp_path, monkeypatch):
    from common import blackboard as bb
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    bb.post_fact("run-a", "lead", "item", {"id": "x"})
    bb.post_fact("_swarm_learnings", "retro", "learning", {"text": "y"})
    bb.bump_budget("run-a", "agent", requests=1)
    fake = _FakePg()
    monkeypatch.setattr(bb, "postgres", lambda dsn: fake)
    first = bb.to_postgres("postgresql://scratch")
    src = bb.file_backend()
    assert first["copied"] == first["keys"] >= 2 and first["runs"] == 2
    for key in fake.rows:
        assert fake.rows[key] == src.get(key)
    again = bb.to_postgres("postgresql://scratch")
    assert again["copied"] == 0 and again["keys"] == first["keys"]


@pytest.mark.skipif(not os.environ.get("SWARM_TEST_PG_DSN"), reason="needs SWARM_TEST_PG_DSN (make test-pg)")
def test_the_board_moved_to_a_real_postgres_reads_the_same_facts(tmp_path, monkeypatch):
    from common import blackboard as bb
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    bb.post_fact("run-pg", "lead", "item", {"id": "moved"})
    bb.to_postgres(os.environ["SWARM_TEST_PG_DSN"])
    monkeypatch.setenv("SWARM_BLACKBOARD_PG_DSN", os.environ["SWARM_TEST_PG_DSN"])
    assert [f["data"]["id"] for f in bb.read_facts("run-pg", kind="item")] == ["moved"]


def test_the_shared_queue_has_work_while_a_run_with_no_domain_is_in_flight_or_a_task_waits_there():
    """Polling the shared queue doubles a fleet's pollers (four fleets on one host held 286 long-polls and the
    server's /health took 1.5 s, 2026-12-02), so a domain fleet polls it only while it has work."""
    pinned, unpinned = {"taskToDomain": {"*": "alpha"}}, {"taskToDomain": {}}
    assert wd.shared_work([unpinned], {"coding_agent": 0})
    assert wd.shared_work([pinned], {"coding_agent": 2})
    assert not wd.shared_work([pinned], {"coding_agent": 0, "swarm_setup": 0})
    assert not wd.shared_work([], {})


def test_what_conductor_cannot_answer_is_unknown_never_no_work():
    def down(method, path, body=None):
        raise OSError("connection refused")
    assert wd.shared_work_now(["coding_agent"], api=down) is None
    calls = []

    def api(method, path, body=None):
        calls.append(path)
        return {"results": [{"taskToDomain": {"*": "alpha"}}]} if "/search" in path else {"coding_agent": 0}
    assert wd.shared_work_now(["coding_agent"], api=api) is False
    assert "workflowType%20IN%20%28" in calls[0] and "swarm_item" in calls[0] and "RUNNING%2CPAUSED" in calls[0]
    assert calls[1] == "/tasks/queue/sizes?taskType=coding_agent"


def test_a_generation_is_replaced_when_what_it_should_poll_changes_with_no_change_of_source(tmp_path):
    """source_watch.watch's wants_reload: a reason starts the same handover as an edit, without waiting for the
    source to be quiet or compiling it."""
    import threading
    from common import source_watch
    (tmp_path / "m.py").write_text("x = 1\n")
    asked, handed = [], threading.Event()
    reasons = iter(["", "runs with no domain need the shared queue"])

    def wants():
        asked.append(1)
        return next(reasons, "")
    source_watch.watch(interval=0.01, reload_on_change=True, root=tmp_path, wants_reload=wants,
                       on_handover=lambda: handed.set() or True, on_reload=lambda: None)
    assert handed.wait(5) and len(asked) >= 2
    assert source_watch.draining(tmp_path, leader=os.getpid())
    source_watch.end_drain(tmp_path, leader=os.getpid())

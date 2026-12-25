"""Rule one: a run never fails. A harness step that throws (a bug, a passing environment problem) is retried until
a fix is in and the workers have reloaded; a run that still ends FAILED is retried by the workers themselves.
Run 717aa225 failed for good two seconds after a dispatch hit a half-edited module: one retry, one second apart."""
from __future__ import annotations

import glob
import json
import os

TASKDEFS = os.path.join(os.path.dirname(__file__), "..", "workflows", "taskdefs")


def test_every_harness_step_waits_out_a_fix_instead_of_failing_the_run():
    for p in glob.glob(os.path.join(TASKDEFS, "*.json")):
        d = json.load(open(p))
        name = os.path.basename(p)[:-5]
        if name in ("coding_agent", "pr_submit_review"):
            continue
        if name == "console_op":
            # Not a step of a run: a console waiting on a person's click (docs/workers.md). A failed op answers at
            # once with its reason; retried with backoff it would keep the person waiting for minutes.
            assert d["retryCount"] == 0 and d.get("timeoutSeconds", 0) == 0
            continue
        assert d["retryCount"] >= 40 and d["retryLogic"] == "EXPONENTIAL_BACKOFF", name
        assert d["maxRetryDelaySeconds"] <= 300, name           # a fix is picked up within five minutes
        assert d.get("timeoutSeconds", 0) == 0, name             # retries are delays, never deadlines


def test_a_failed_run_is_resumed_by_the_workers_first_under_newer_code(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    from common import blackboard as bb, run_recovery
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    now = 1_000_000.0
    run = {"id": "run-a", "type": "swarm", "ended": now - 60, "reason": "swarm_dispatch: name 'unstartable' is not defined"}
    # Newer code than it failed under: resumed at once. Same code: after the spacing. Never past the cap.
    assert "newer code" in run_recovery.due(run, [], generation_started=now - 30, now=now)
    assert run_recovery.due(run, [], generation_started=now - 3600, now=now) == ""
    assert "minutes" in run_recovery.due(run, [], generation_started=now - 3600, now=now + run_recovery.SPACING_S)
    full = [{"ts": now - 10_000}] * run_recovery.MAX_RECOVERIES
    assert run_recovery.due(run, full, generation_started=now - 30, now=now) == ""
    calls = []

    def api(method, path, body=None):
        calls.append((method, path))
        if method == "GET":
            return {"results": [{"workflowId": "run-a", "workflowType": "swarm", "endTime": int((now - 60) * 1000),
                                 "reasonForIncompletion": run["reason"]}]}
        return None
    monkeypatch.setattr(run_recovery, "_api", api)
    assert run_recovery.recover_once(generation_started=now - 30, now=now) == ["run-a"]
    assert ("POST", "/workflow/run-a/retry?resumeSubworkflowTasks=true") in calls
    fact = bb.read_facts("run-a", kind=run_recovery.KIND)[0]["data"]
    assert fact["attempt"] == 1 and "newer code" in fact["why"]
    assert any("resumed it from the step that failed" in f["data"]["text"] for f in bb.read_facts("run-a", kind="lesson"))
    assert run_recovery.recover_once(generation_started=now - 30, now=now + 5) == []    # once per code, then spaced
    assert "STATUS IN (FAILED)" in calls[0][1].upper().replace("%20", " ") or "FAILED" in calls[0][1]


def test_a_resumed_run_gets_the_retrospective_of_how_it_really_ended(tmp_path, monkeypatch):
    """The failure's retrospective ran first; after the run was resumed and finished, its own was skipped."""
    import time
    from common import blackboard as bb, retrospective, run_recovery
    from swarm import retro
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    assert retro._first_claim("run-b", "retro-1") is True
    bb.post_fact("run-b", "retrospective", retrospective.RETRO_KIND, {"summary": "it failed"})
    assert retro._first_claim("run-b", "retro-2") is False                              # same life: one retrospective
    time.sleep(0.01)
    bb.post_fact("run-b", "harness", run_recovery.KIND, {"ts": time.time(), "attempt": 1})
    time.sleep(0.01)
    assert retro._first_claim("run-b", "retro-3") is True                               # resumed: it gets its own


def test_a_model_the_backend_refuses_hands_the_session_to_the_next_model(monkeypatch, tmp_path, fake_task_input):
    """Run 78886f5d's round review asked for a model its login cannot use, four times, and the run failed."""
    import coding_agent.tasks as worker
    from common import git
    repo = tmp_path / "repo"
    repo.mkdir()
    git.ensure_ready(str(repo))
    used = []

    async def fake_run(prompt, **kw):
        used.append(kw.get("model"))
        if kw.get("model") == "gpt-6.1-sol":
            return {"ok": False, "status": "codex_error", "result": "", "structured": None, "session_id": "s", "num_turns": 0,
                    "turns": [], "tokens": 0, "cost_usd": 0.0, "denials": [], "denied_writes": [], "turn_log": [], "model": "",
                    "error": '{"code":"model_not_found","message":"The gpt-6.1-sol model is not supported when using Codex with a ChatGPT account."}'}
        return {"ok": True, "status": "success", "result": "done", "structured": None, "session_id": "s", "num_turns": 1,
                "turns": [], "tokens": 1, "cost_usd": 0.01, "denials": [], "denied_writes": [], "turn_log": [],
                "error": None, "model": kw.get("model")}
    monkeypatch.setattr(worker, "run_coding_agent", fake_run)
    resolution = {"roles": {"review": {"tiers": [{"agent": "codex", "model": "gpt-6.1-sol"}, {"agent": "codex", "model": "gpt-5.6-sol"}]},
                            "code": {"tiers": [{"agent": "codex", "model": "gpt-5.6-terra"}]}}}
    task = fake_task_input(worktreePath=str(repo), prompt="review", modelRole="review", modelResolution=resolution, sharedTree=True)
    task.task_id = "test-task-model-refused"
    result = worker.coding_agent(task)
    assert str(result.status).endswith("COMPLETED"), result.output_data
    assert used == ["gpt-6.1-sol", "gpt-5.6-sol"] and result.output_data["refusedModels"] == ["gpt-6.1-sol"]
    assert worker._other_models(resolution, "review", {"model": "gpt-6.1-sol"})[1]["model"] == "gpt-5.6-terra"


def test_a_run_that_outgrew_the_payload_limit_is_continued_as_a_new_run_not_resumed(tmp_path, monkeypatch):
    """Resuming it fails again after one round: run 3bf9ae76 failed at 11.0 MB, was resumed, ran a round, failed at 11.2."""
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    from common import blackboard as bb, budget_gate, git, permissions, run_recovery
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    now = 1_000_000.0
    reason = ("Task t failed with status: FAILED and reason: 'The payload size: 11036163 of task: t in workflow: run-b "
              "is greater than the permissible limit: 10485760 bytes'")
    calls = []

    def api(method, path, body=None):
        calls.append((method, path, body))
        if path.startswith("/workflow/search"):
            return {"results": [{"workflowId": "run-b", "workflowType": "swarm", "endTime": int((now - 60) * 1000),
                                 "reasonForIncompletion": reason}]}
        if method == "GET":
            return {"workflowName": "swarm", "output": {},
                    "input": {"repoPath": "/repo", "ceilingUsd": "100", "description": "build it", "continueFrom": "older"},
                    "tasks": [{"referenceTaskName": "setup", "outputData": {"branch": "swarm/x-run-b",
                                                                           "workdir": str(tmp_path)}}]}
        return "run-c"
    monkeypatch.setattr(run_recovery, "_api", api)
    fetched = []
    monkeypatch.setattr(git, "git", lambda repo, *args: fetched.append((repo, args)))
    monkeypatch.setattr(git, "live_checkout", lambda p: p)
    monkeypatch.setattr(git, "continuation_checkout", lambda repo, branch: f"{repo}/.cc-worktrees/continue-{branch}")
    monkeypatch.setattr(permissions, "ceiling", lambda run, given: 420.0)
    monkeypatch.setattr(budget_gate, "read_spend", lambda run: {"usd": 374.85})
    assert run_recovery.recover_once(generation_started=now - 30, now=now) == ["run-c"]
    assert not [c for c in calls if c[1].endswith("/retry?resumeSubworkflowTasks=true")]  # never resumed
    start = next(c for c in calls if c[0] == "POST" and c[1] == "/workflow")[2]
    assert start["correlationId"] == "continue:run-b" and start["name"] == "swarm"
    assert start["input"]["continueFrom"] == "run-b"
    assert start["input"]["repoPath"] == "/repo/.cc-worktrees/continue-swarm/x-run-b"
    # the failed run never handed its branch back: it is fetched from the run's own clone first, as finish does
    assert fetched == [("/repo", ("fetch", "--quiet", str(tmp_path), "+swarm/x-run-b:swarm/x-run-b"))]
    assert start["input"]["ceilingUsd"] == "45.15"  # what is left of the money approved for the failed run
    assert bb.read_facts("run-b", kind=run_recovery.KIND)[0]["data"]["continued"] == "run-c"
    assert run_recovery.recover_once(generation_started=now - 30, now=now + 5) == []  # continued once
    assert run_recovery.continue_as_new("run-b") == "run-c"  # the console's Retry finds the same continuation
    assert len([c for c in calls if c[0] == "POST" and c[1] == "/workflow"]) == 1


def test_a_failed_runs_retrospective_is_caught_up_by_the_workers_once_recovery_is_done_with_it(tmp_path, monkeypatch):
    """A run over Conductor's payload limit fails and its failure workflow cannot start: its retrospective waited for a
    next run on the repository. The workers' recovery loop catches it up, once the run is over for good."""
    from common import blackboard as bb, run_recovery
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    assert run_recovery.settled({"workflowId": "a", "status": "COMPLETED"})
    assert not run_recovery.settled({"workflowId": "b", "status": "FAILED"})          # the workers may resume it
    bb.post_fact("b", "harness", run_recovery.KIND, {"continued": "b2"})
    assert run_recovery.settled({"workflowId": "b", "status": "FAILED"})              # continued as a new run
    for n in range(run_recovery.MAX_RECOVERIES):
        bb.post_fact("c", "harness", run_recovery.KIND, {"attempt": n + 1})
    assert run_recovery.settled({"workflowId": "c", "status": "FAILED"})              # out of resumptions
    calls = []
    monkeypatch.setattr(run_recovery, "recover_once", lambda g: None)
    monkeypatch.setattr(run_recovery, "PERIOD_S", 3600)
    import threading
    done = threading.Event()
    run_recovery.start(0, periodic=lambda: calls.append(1) or done.set())
    assert done.wait(5) and calls == [1]


def test_the_catch_up_leaves_runs_that_ended_recently_or_are_not_over(monkeypatch):
    monkeypatch.setenv("WORKER_DOMAINS", "off")
    import time
    from swarm import retro
    now = time.time()
    rows = [{"workflowId": "old", "status": "COMPLETED", "startTime": int((now - 7200) * 1000), "endTime": int((now - 3600) * 1000)},
            {"workflowId": "new", "status": "COMPLETED", "startTime": int((now - 600) * 1000), "endTime": int((now - 60) * 1000)},
            {"workflowId": "failing", "status": "FAILED", "startTime": int((now - 7200) * 1000), "endTime": int((now - 3600) * 1000)}]
    monkeypatch.setattr(retro.conductor_config, "api", lambda m, p, b=None: {"results": rows})
    seen = []
    monkeypatch.setattr(retro.retrospective, "needing_retrospective", lambda rs, claimed: seen.extend(r["workflowId"] for r in rs) or [])
    retro.catch_up(min_age_s=1800, settled=lambda r: r["status"] != "FAILED")
    assert seen == ["old"]

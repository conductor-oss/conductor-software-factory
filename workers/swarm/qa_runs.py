"""Each harness run of a QA test as a Conductor task of its own (docs/QA.md, docs/MEASUREMENT.md).

``qa_measure`` ran every test of a round in a thread pool inside one task, and ``qa_prepare`` ran the kept tests the
same way: Conductor showed one step for minutes, and nobody could see which test ran, retry one, or tell how long the
rest would take. The build's ``swarm_measure`` was the same until it became the ``measure`` sub-workflow (2026-12-02),
and a rule fixed in one workflow is fixed in all of them. Now a planning step decides the runs and returns a dynamic
fork of ``qa_test_run`` tasks, one per run:

* runs that may go side by side (a test against the run's shared instance, or any test of an app that runs many
  instances) are branches of the fork, each one task;
* runs that must go one at a time (an app that runs one instance, a deployed target, the load tests, a kept test run
  again alone) are ONE branch: an inline ``qa_test_chain`` sub-workflow whose tasks run in order, as the swarm's round
  graph is (swarm/tasks.py ``round_workflow``).

A run's result is kept in the measurement's folder the moment it finishes, so a retried task answers as it did and runs
nothing again (measure.py's checkpointing), and a fold step reads every result from there: a chain's results never
pass through a JOIN.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import time

from conductor.client.worker.worker_task import worker_task

from common.qa_live import RUNS_AT_ONCE, evidence_dir
from common.execution import digest
from common.results import fail, ok

STATE_DIR = "measurements"
STATE_KEEP_S = 24 * 3600   # kept a day: a retried step reads it, nothing later does (measure.py STATE_KEEP_S)
TASK, CHAIN = "qa_test_run", "qa_test_chain"
INPUT_KEYS = ("workdir", "measurement", "job", "test")


def _mapping(v) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")[:48] or "test"


def _read(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


# ─────────────────────────────── what a measurement keeps ───────────────────────────────
def state_path(work: str, key: str) -> str:
    return os.path.join(evidence_dir(work), STATE_DIR, digest(key) + ".json")


def read_state(work: str, key: str) -> dict:
    return _mapping(_read(state_path(work, key))) if key else {}


def write_state(work: str, key: str, state: dict) -> None:
    _write(state_path(work, key), state)


def result_path(work: str, key: str, job_key: str) -> str:
    return os.path.join(evidence_dir(work), STATE_DIR, digest(key), digest(job_key) + ".json")


def read_result(work: str, key: str, job_key: str) -> dict | None:
    found = _read(result_path(work, key, job_key))
    return found if isinstance(found, dict) else None


def prune(work: str, now: float | None = None) -> None:
    """A measurement's plan and results older than a day go: only a retry of its own steps reads them."""
    from common import fs
    now = time.time() if now is None else now
    folder = os.path.join(evidence_dir(work), STATE_DIR)
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) <= STATE_KEEP_S:
                continue
            if os.path.isdir(path):
                fs.remove_tree(path, must=False)
            else:
                os.remove(path)
        except OSError:
            continue


def not_run(why: str) -> dict:
    """What the fold counts for a run whose task never finished (its branch was optional and failed every retry)."""
    from common import qa
    return {"exitCode": qa.NOT_RUN_CODES[0], "stalled": False, "seconds": 0.0, "out": "", "signals": [], "perf": {},
            "output": f"NOT RUN: {why}"}


# ─────────────────────────────── the graph ───────────────────────────────
def _ref(prefix: str, job: dict) -> str:
    return f"{prefix}_{job['key']}_{_slug(job.get('label') or job.get('id') or '')}"


def _entry(work: str, key: str, job: dict) -> dict:
    # ``test`` is what the Conductor UI shows for the task without opening it.
    return {"workdir": work, "measurement": key, "job": job, "test": str(job.get("id") or job.get("label") or "")}


def chain_workflow(jobs: list[dict], prefix: str) -> dict:
    """Runs that go one at a time, as one workflow (pure): its tasks in order, each reading its input from the workflow's
    input (``e<n>``) so the definition holds no test text. Each task is optional: a run whose task fails every retry is
    counted not run by the fold, and the runs after it still run."""
    tasks = [{"name": TASK, "taskReferenceName": _ref(prefix, j), "type": "SIMPLE", "optional": True,
              "inputParameters": {k: f"${{workflow.input.e{n}.{k}}}" for k in INPUT_KEYS}}
             for n, j in enumerate(jobs)]
    return {"name": CHAIN, "description": f"{len(jobs)} QA test run(s), one at a time, in order", "version": 1,
            "schemaVersion": 2, "tasks": tasks,
            "outputParameters": {t["taskReferenceName"]: f"${{{t['taskReferenceName']}.output.exitCode}}" for t in tasks}}


def fork(work: str, key: str, side: list[dict], chained: list[dict], *, prefix: str) -> tuple[list[dict], dict]:
    """``dynamicTasks`` and ``dynamicTasksInput`` for a FORK_JOIN_DYNAMIC: each run of ``side`` a branch of its own, and
    ``chained`` ONE branch whose runs go one after another (a single task when there is one)."""
    tasks, inputs = [], {}
    for job in side + (chained if len(chained) == 1 else []):
        ref = _ref(prefix, job)
        tasks.append({"name": TASK, "taskReferenceName": ref, "type": "SIMPLE", "optional": True})
        inputs[ref] = _entry(work, key, job)
    if len(chained) > 1:
        ref = f"{prefix}_chain"
        tasks.append({"name": CHAIN, "taskReferenceName": ref, "type": "SUB_WORKFLOW", "optional": True,
                      "subWorkflowParam": {"name": CHAIN, "workflowDefinition": chain_workflow(chained, prefix)}})
        inputs[ref] = {f"e{n}": _entry(work, key, j) for n, j in enumerate(chained)}
    return tasks, inputs


def split(jobs: list[dict], *, one_at_a_time: bool) -> tuple[list[dict], list[dict]]:
    """``(side by side, one chain)``: a run against the shared instance waits for no turn whatever the app; any other run
    takes its turn when the app runs one instance at a time or the target is deployed (QA run R253)."""
    side = [j for j in jobs if j.get("shared") or not one_at_a_time]
    return side, [j for j in jobs if not (j.get("shared") or not one_at_a_time)]


# ─────────────────────────────── one run ───────────────────────────────
def run_job(work: str, key: str, job: dict, *, stop_if=None) -> dict:
    """One harness run of one test (swarm/qa.py ``run_test``), its result kept the moment it finishes. A retried task
    finds it and answers with it: nothing runs twice. A run whose task was ended (stopped, failed from the UI, retried)
    keeps nothing."""
    found = read_result(work, key, str(job["key"]))
    if found is not None:
        return {**found, "answeredFromKept": True}
    from swarm import qa as qa_tasks
    env = qa_tasks._env(work)
    if job.get("again"):
        env["QA_SAMPLE"] = "confirm-prior-pass"
    elif job.get("perf"):
        env["QA_SAMPLE"] = "performance-" + job["key"]
    if job.get("baselinesUpdate"):
        env["QA_BASELINES"] = "update"   # the kit records the current look instead of comparing
    command, label = str(job.get("command") or ""), str(job.get("label") or job["key"])
    if job.get("perf"):
        # A load or soak run, alone on this machine: another run's load test on the same cores would be measured
        # instead of the code. The lock is across QA runs; within one, the load runs are one chain after every other run.
        os.makedirs(os.path.dirname(qa_tasks.LOAD_LOCK), exist_ok=True)
        with open(qa_tasks.LOAD_LOCK, "a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            r = qa_tasks.run_test(work, command, label=label, env=env, seconds=int(job.get("seconds") or 0), stop_if=stop_if)
            r["load"] = round(os.getloadavg()[0], 2)
    else:
        r = qa_tasks.run_test(work, command, label=label, env=env, shared=bool(job.get("shared")), stop_if=stop_if)
    if r.get("stoppedBy") or (stop_if and stop_if()):
        return {**r, "stoppedBy": r.get("stoppedBy") or stop_if()}
    _write(result_path(work, key, str(job["key"])), r)
    return r


@worker_task(task_definition_name="qa_test_run", thread_count=RUNS_AT_ONCE)   # = TASK
def qa_test_run(task):
    """Run one QA test once, through the runner a tester uses, and keep its result (a retry answers from it)."""
    from common import task_watch
    i = task.input_data or {}
    watch = task_watch.Watch(getattr(task, "task_id", "") or "").start()
    try:
        job = _mapping(i.get("job"))
        r = run_job(str(i["workdir"]), str(i["measurement"]), job, stop_if=watch.reason)
        said = "stalled" if r.get("stalled") else f"exit {r.get('exitCode')}"
        return ok(task, r, [f"[qa_test_run] {job.get('id') or job.get('label')}: {said} in {float(r.get('seconds') or 0):.0f} s"
                            + (" (its kept result: not run again)" if r.get("answeredFromKept") else "")])
    except Exception as e:  # noqa: BLE001
        return fail(task, TASK, e)
    finally:
        watch.stop()


@worker_task(task_definition_name="qa_live_check", thread_count=RUNS_AT_ONCE)
def qa_live_check(task):
    """One finding's live check (common/qa_live.py ``check``): the harness's runs of a test its tester lists as
    failing, its verdict written beside the test list and told to the tester."""
    from common import qa_live
    i = task.input_data or {}
    try:
        verdict = qa_live.check(str(i["work"]), str(i["charter"]), dict(i.get("test") or {}), bool(i.get("shared")),
                                str(i.get("sha") or ""), str(i.get("run") or ""))
        return ok(task, {"verdict": verdict, "status": verdict.get("status") or ""},
                  [f"[qa_live_check] {i.get('charter')}/{(i.get('test') or {}).get('id')}: {verdict.get('status') or 'changed while it ran'}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "qa_live_check", e)

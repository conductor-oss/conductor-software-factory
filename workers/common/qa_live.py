"""The harness's check of a QA finding, made the moment the finding exists.

A tester lists a test as failing in its charter's `tests.json` (common/qa.py). A test its tester ran through the
runner (recorded in the ledger) is decided by those runs: the harness running it again was QA on QA (2026-12-04).
Only a finding listed WITHOUT such a run is checked: within seconds, and while the tester goes on working, the harness
runs it on fresh copies of the code (or against the run's shared instance), outside any agent's sandbox. The verdict is written next to the test list (`checks.json`), posted on the
board, and told to the tester at its next step:

* **confirmed**: it failed every time. It is recorded and kept.
* **denied**: it passed every time for the harness. What the tester saw came from its session; the finding is
  thrown away unless the tester changes the test.
* **fails sometimes**: a defect until someone shows the test is wrong; the tester is asked to make it reliable.

Why here and not at the end of the round: the checks used to be one step after every tester had finished, one
test after another. A round of twelve charters waited eleven minutes there while nothing else happened, and a
tester learned that its finding did not hold only through the lead, a round later (QA run R112). The round's
own step (`swarm/qa.py`, `qa_measure`) now only adds what no check has covered.

`tick` is called from every agent session's board poll (common/feedback.py). It never blocks: each check starts as
a Conductor workflow of its own (`qa_check`), on this machine's worker domain. The pool below only starts the run's
shared app instance in the background.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from common import qa, qa_run

log = logging.getLogger("coding-harness.workers.qa-live")

RUNNER_REL = os.path.join(".cc-cache", "bin", "qa-run")
OUT_REL = os.path.join(".cc-cache", "qa-out")
CHECKS = "checks.json"   # in a charter's folder, beside tests.json: the harness's verdict on each test
CHECK_KIND = "qa_check"  # the same verdict, as a fact on the run's board
STALL_AFTER_S = 300
TAIL = 800
# How many of the harness's test runs go at once (each in its own copy, or against the shared instance): half
# the cores, at most six, so that a timing-sensitive test still has a core to itself.
RUNS_AT_ONCE = max(1, min((os.cpu_count() or 2) // 2, 6))
# Runs a finding needs before it is called confirmed or denied on the spot, counting the tester's own.
LIVE_RUNS = 2  # the tester's failing run and one of the harness's: a failure is confirmed once, not re-run

_POOL = ThreadPoolExecutor(max_workers=RUNS_AT_ONCE, thread_name_prefix="qa-live")
_SEEN: set[tuple] = set()
_LOCK = threading.Lock()


def env(work: str) -> dict:
    """The environment a QA command runs in under the harness: the runtime and tool caches every check gets, the
    QA kit, and the mark that tells the runner's ledger this run was the harness's own."""
    from common import check_execution, qa_tools, test_budget
    from common.coding_agent import _tool_cache_env
    return {**check_execution.inherited_environment({**_tool_cache_env(work), **qa_tools.env()}),
            **test_budget.HARNESS_ENV, "QA_RUN_BY": "harness"}


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def run_test(work: str, command: str, *, label: str, env: dict, seconds: int = 0, shared: bool = False,
             stop_if=None) -> dict:
    """One harness run of one test, through the same runner a tester uses. ``stop_if``: the Conductor task that runs
    it has ended (task_watch.Watch.reason), and the run stops instead of finishing for a result nobody reads."""
    from common import check_execution
    result_path = os.path.join(work, OUT_REL, f"{label}.result.json")
    os.makedirs(os.path.dirname(result_path), exist_ok=True)
    argv = [sys.executable, os.path.join(work, RUNNER_REL), *(["--shared"] if shared else []), "--label", label,
            "--result", result_path, *(["--seconds", str(int(seconds))] if seconds else []), "--",
            *check_execution.check_argv(command)]
    # A shared run may leave the run's ONE shared instance up for the next test (the run's end stops it): reaping
    # what escaped killed it the moment the harness's start-up probe ended, so every tester started it again inside
    # its sandbox, where the CRM's API died (QA runs R241, R307).
    from common import docker_relay  # its failing docker calls, shown under it as under a build check
    docker_errors = docker_relay.errors_file(work)
    r = check_execution.execute(argv, cwd=work, env={**env, docker_relay.ERRORS_ENV: docker_errors},
                                stall_after_s=STALL_AFTER_S, reap_escaped=not shared, stop_if=stop_if)
    failed_calls = docker_relay.take_errors(docker_errors)
    found = _read_json(result_path, {})
    out = str((found if isinstance(found, dict) else {}).get("out") or os.path.join(work, OUT_REL, label))
    signals = []
    try:
        with open(os.path.join(out, "signals.jsonl"), encoding="utf-8") as fh:
            for line in fh:
                try:
                    signals.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    perf = _read_json(os.path.join(out, "perf.json"), {})
    from common import check_outcomes as verification
    return verification.annotate({"command": command, "exitCode": r.exit_code, "stalled": bool(r.stalled), "seconds": round(r.duration_seconds or 0, 1),
            "output": check_execution.failure_output(docker_relay.with_errors((r.stdout or "") + (r.stderr or ""),
                                                                              failed_calls if r.exit_code else ""),
                                                     r.exit_code != 0, TAIL),
            "out": out, "signals": signals,
            "perf": perf if isinstance(perf, dict) else {}, **({"stoppedBy": r.limited} if r.limited else {})})


def read_ledger(work: str) -> list[dict]:
    """Every run of a test through the runner so far (qa_run.record)."""
    out = []
    try:
        with open(os.path.join(work, qa_run.LEDGER_REL), encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def earlier_runs(ledger: list[dict], work: str, charter: str, command: str, shared: bool) -> list[dict]:
    """The runs of this test already made through the runner: the same command, the same way (shared or an
    instance of its own), on the charter's scripts as they are now. A run of an older version of the scripts, or
    one that tested nothing, does not count. ``own`` marks the harness's."""
    from common import check_execution
    try:
        want = " ".join(check_execution.check_argv(command))
    except ValueError:
        return []
    sha = test_hash(work, charter, want)
    from common import check_outcomes as verification
    rows = []
    for e in ledger:
        if (e.get("charter") != charter or e.get("sha") != sha or e.get("command") != want
                or bool(e.get("shared")) != bool(shared) or e.get("exitCode") in qa.NOT_RUN_CODES
                or str(e.get("label") or "").startswith(("probe-", "kept-"))):
            continue
        folder = str(e.get("out") or "")
        row = {"exitCode": e.get("exitCode"), "stalled": False, "seconds": e.get("seconds") or 0.0,
               "own": e.get("by") == "harness", "out": folder}
        if row["exitCode"] != 0:
            try:
                with open(os.path.join(folder, "output.txt"), "rb") as fh:
                    fh.seek(max(0, os.fstat(fh.fileno()).st_size - TAIL))
                    row["output"] = fh.read().decode(errors="replace")
            except OSError:
                pass
        rows.append(verification.annotate(row))
    return rows


def test_hash(work: str, charter: str, command: str) -> str:
    """What the test a command runs is, as the runner's ledger names it (qa_run.tests_hash)."""
    import shlex
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = command.split()
    return qa_run.tests_hash(work, charter, qa_run.script_of(argv))


def read_checks(work: str, charter: str) -> dict:
    found = _read_json(os.path.join(work, qa.TESTS, qa._slug(charter), CHECKS), {})
    return found if isinstance(found, dict) else {}


def current(check: dict, work: str, charter: str, command: str, shared: bool) -> bool:
    """Whether a check still speaks for a test: the same command, the same way, the scripts unchanged."""
    return (bool(check) and check.get("sha") == test_hash(work, charter, command) and check.get("command") == command
            and bool(check.get("shared")) == bool(shared))


def _is_load(test: dict) -> bool:
    return str(test.get("suite")) == "performance" or str(test.get("technique")) in ("load", "soak")


_SERVING: set[str] = set()


def serve_shared(work: str) -> bool:
    """Start the run's shared instance when a tester asked for it (``qa_run.SHARED_REQUEST``), here, outside the
    tester's sandbox, on the pool. Called from an agent session's poll, so it only reads a file. True when started."""
    request = os.path.join(work, qa_run.SHARED_REQUEST)
    if not os.path.isfile(request):
        return False
    key = os.path.realpath(work)
    with _LOCK:
        if key in _SERVING:
            return False
        _SERVING.add(key)

    def start() -> None:
        try:
            from common import check_execution
            r = check_execution.execute([sys.executable, os.path.join(work, RUNNER_REL), "--start-shared"], cwd=work,
                                        env=env(work), stall_after_s=STALL_AFTER_S, reap_escaped=False)
            if r.exit_code != 0:
                with open(request + ".problem", "w", encoding="utf-8") as fh:
                    fh.write(((r.stdout or "") + (r.stderr or "")).strip()[-800:] or "the shared instance did not start")
            elif os.path.isfile(request + ".problem"):
                os.remove(request + ".problem")
        finally:
            try:
                os.remove(request)
            except OSError:
                pass
            with _LOCK:
                _SERVING.discard(key)
    _POOL.submit(start)
    return True


def _answered_on_code(work: str, command: str) -> bool:
    """This very test already passed or failed on this very code in a QA run on this host (swarm/qa.py records both):
    it answers the same, and checking it again is a run for nothing. QA run R173 checked 16 findings that earlier
    runs on the same code had settled (2026-12-04)."""
    try:
        from swarm import qa as qa_tasks
        script = (qa_tasks._TEST_SCRIPT.findall(str(command or "")) or [""])[0]
        return bool(script) and (script in qa_tasks._passed_on_tree(work) or script in qa_tasks._failed_on_code(work))
    except Exception:  # noqa: BLE001 - when in doubt, the check runs
        return False


def tick(work: str, charter: str, run: str) -> int:
    """Start the harness's check of every finding of this charter that has none yet; how many were started. Called
    from an agent session's poll, so it only reads a file and hands work to the pool."""
    if not (work and charter and os.path.isfile(os.path.join(work, qa.APP_FILE))
            and os.path.isfile(os.path.join(work, RUNNER_REL))):
        return 0
    serve_shared(work)
    app = _read_json(os.path.join(work, qa.APP_FILE), {})
    if str(app.get("targetUrl") or "").strip():
        return 0  # a deployed target is read by the round's own step, a few runs, never hammered
    started = 0
    for raw in qa.read_manifest(work, charter):
        if str(raw.get("result")) != "fail" or _is_load(raw) or not qa.in_scope(raw, app.get('requestedSuites')):
            continue  # a finding is a test its tester says fails; a load test is measured alone, at the round's end
        shared = qa.is_shared(raw, app)
        test = {**raw, "command": qa.inner_command(raw.get("command"))}
        sha = test_hash(work, charter, test["command"])
        key = (os.path.realpath(work), charter, str(test.get("id")), sha, test["command"], shared)
        with _LOCK:
            if key in _SEEN:
                continue
            _SEEN.add(key)
        if qa.script_problem(test, charter, work):
            continue
        if earlier_runs(read_ledger(work), work, charter, test["command"], shared) or _answered_on_code(work, test["command"]):
            # Its tester ran this very version of the test through the runner: that run is the finding's result. The
            # harness checking it again is QA on QA (the person, 2026-12-04).
            continue
        if start_check(work, charter, test, shared, sha, run):
            started += 1
        else:
            with _LOCK:   # not started: the next poll tries again
                _SEEN.discard(key)
    return started


CHECK_WORKFLOW = "qa_check"


def start_check(work: str, charter: str, test: dict, shared: bool, sha: str, run: str) -> bool:
    """Start the check of one finding as a Conductor workflow of its own (``qa_check``, one ``qa_live_check`` task),
    on this machine's worker domain, where the run's tree is: its runs, time and verdict are Conductor's. It ran on a
    thread pool of the worker process, out of Conductor's sight (2026-12-03, Graph Policy)."""
    from common import conductor_config, worker_domain
    body = {"name": CHECK_WORKFLOW,
            "input": {"work": work, "charter": charter, "test": test, "shared": shared, "sha": sha, "run": run}}
    t2d = worker_domain.task_to_domain(worker_domain.name())
    if t2d:
        body["taskToDomain"] = t2d
    try:
        wid = conductor_config.api("POST", "/workflow", body)
        return bool(wid)
    except Exception as e:  # noqa: BLE001 - the next poll tries again; the round's own step covers what none checked
        log.warning("could not start the live check of %s/%s: %s", charter, test.get("id"), e)
        return False


def check(work: str, charter: str, test: dict, shared: bool, sha: str, run: str) -> dict:
    """Run one finding until it has ``LIVE_RUNS`` runs (the tester's count), judge it, write the verdict down and
    tell its tester."""
    app = _read_json(os.path.join(work, qa.APP_FILE), {})
    before = [r for r in earlier_runs(read_ledger(work), work, charter, test["command"], shared) if not r["own"]]
    want = LIVE_RUNS if shared or not app.get("exclusive") else qa.EXCLUSIVE_RUNS
    label = qa._slug(f"live-{charter}-{test.get('id')}", 60)
    environment = env(work)
    mine = [run_test(work, test["command"], label=f"{label}-{k}", env=environment, shared=shared)
            for k in range(max(want - len(before), 1))]
    if test_hash(work, charter, test["command"]) != sha:
        with _LOCK:  # the tester changed the test while it ran: the next poll checks what it is now
            _SEEN.discard((os.path.realpath(work), charter, str(test.get("id")), sha, test["command"], shared))
        return {}
    runs = before + mine
    status = qa.classify(test, runs)
    verdict = {"sha": sha, "command": test["command"], "shared": shared, "status": status,
               "runsText": qa.runs_text(runs), "before": len(before), "runs": mine}
    folder = os.path.join(work, qa.TESTS, qa._slug(charter))
    with _LOCK:
        checks = read_checks(work, charter)
        checks[str(test.get("id"))] = verdict
        tmp = os.path.join(folder, f".{CHECKS}.{threading.get_ident()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(checks, fh, indent=1)
        os.replace(tmp, os.path.join(folder, CHECKS))
    from common import check_execution as _ce
    said = ([x for x in mine[-1]["output"].strip().splitlines() if x.startswith(("FAILED:", "NOT RUN:", "qa-run:"))]
            or _ce.cause_lines(mine[-1]["output"]) or mine[-1]["output"].strip().splitlines() or [""])[-1][:300]
    if run:
        from common import blackboard as bb, team_board
        bb.post_fact(run, "harness", CHECK_KIND, {"item": charter, "test": str(test.get("id")), "status": status,
                                                  "runsText": verdict["runsText"], "said": said})
        team_board.post_directive(run, "harness", charter, told(str(test.get("id")), status, verdict["runsText"], said),
                                  sticky=False)
    return verdict


def told(test: str, status: str, runs: str, said: str) -> str:
    """What the tester hears about its finding, at its next step."""
    head = f"HARNESS CHECK of your test `{test}` (run on fresh copies, outside your session):"
    if status == "confirmed":
        return f"{head} CONFIRMED, it failed {runs}. It is recorded and kept. Go on to the next thing."
    if status == "not_reproduced":
        return (f"{head} DENIED, it passed every run. What you saw came from your session or from timing, not from "
                "the code. The finding is thrown away as it stands: fix the test so that it fails for the harness too, "
                "or remove its entry.")
    if status == "intermittent":
        return (f"{head} it FAILS SOMETIMES ({runs}). A requirement that must always hold and sometimes does not is a "
                "defect: make the test fail every time (more iterations, a tighter race), or say why it cannot.")
    return f"{head} it COULD NOT RUN ({said or 'no output'}). Fix its command or its script."

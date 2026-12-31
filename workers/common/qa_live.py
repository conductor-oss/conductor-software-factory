"""Serve shared apps and read immutable QA runner evidence. Existing qa_check tasks may
still attach to a primary attempt. New manifests are scheduled by the round graph."""
from __future__ import annotations

import json
import logging
import shlex
import tempfile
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
LIVE_RUNS = 1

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


def evidence_dir(work):
    """An agent's checkout and trial ledger are never the authoritative QA store."""
    from common import csf_home, execution
    path = csf_home.state() / "qa-evidence" / execution.digest(os.path.realpath(work))
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def runner():
    return [sys.executable, "-E", os.path.abspath(qa_run.__file__)]


def run_test(work: str, command: str, *, label: str, env: dict, seconds: int = 0, shared: bool = False,
             stop_if=None) -> dict:
    """One harness run of one test, through the same runner a tester uses. ``stop_if``: the Conductor task that runs
    it has ended (task_watch.Watch.reason), and the run stops instead of finishing for a result nobody reads."""
    from common import check_execution
    from common import docker_relay
    docker_errors = docker_relay.errors_file(work)
    root = evidence_dir(work)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        result_path = os.path.join(tmp, "result.json")
        argv = [*runner(), *(["--shared"] if shared else []), "--label", label,
                "--result", result_path, *(["--seconds", str(int(seconds))] if seconds else []), "--",
                *check_execution.check_argv(command)]
        # Only the worker launches the installed adapter and consumes its result.
        # Never execute the editable reproduction helper as the worker.
        environment = {**env, docker_relay.ERRORS_ENV: docker_errors, "QA_ROOT": os.path.abspath(work),
                       "CSF_QA_RECEIPTS": str(root / "attempts"), "QA_RUN_BY": "harness"}
        r = check_execution.execute(argv, cwd=work, env=environment,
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
    return observation({"command": command, "exitCode": r.exit_code, "stalled": bool(r.stalled), "seconds": round(r.duration_seconds or 0, 1),
            "output": check_execution.failure_output(docker_relay.with_errors((r.stdout or "") + (r.stderr or ""),
                                                                              failed_calls if r.exit_code else ""),
                                                     r.exit_code != 0, TAIL),
            "out": out, "signals": signals,
            "perf": perf if isinstance(perf, dict) else {}, **({"stoppedBy": r.limited} if r.limited else {})}, found, required=bool(qa_run.charter_of(argv[argv.index("--") + 1:])))


def observation(row, receipt, *, required=True):
    """Logs are diagnostics. Only the matching adapter and exit status establish a test outcome."""
    from common import check_outcomes
    if not required:
        return check_outcomes.annotate(row)
    receipt = receipt if isinstance(receipt, dict) else {}
    code, kind = row.get("exitCode"), receipt.get("kind")
    outcome = check_outcomes.classify(row)
    if outcome in ("PASS", "ASSERTION_FAILED"):
        outcome = "UNRESOLVED"
    if (receipt.get("attempt") and receipt.get("exitCode") == code
            and not row.get("stalled") and not row.get("stoppedBy")):
        if (kind, code) == ("pass", 0):
            outcome = "PASS"
        elif (kind, code) == ("assertion", 1):
            outcome = "ASSERTION_FAILED"
    owner, recovery = check_outcomes.ROUTES[outcome]
    return {**row, "outcome": outcome, "owner": owner, "recovery": recovery,
            **{k: receipt.get(k) for k in ("attempt", "kind", "sha", "purpose")}}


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
    """Only a matching worker receipt can spare the scheduled run. The trial ledger is diagnostic."""
    from common import check_execution
    try:
        argv = check_execution.check_argv(command)
        if qa_run.charter_of(argv) != charter:
            return []
    except ValueError:
        return []
    key, sha = qa_run.execution_key(work, argv, bool(shared))
    e = _read_json(evidence_dir(work) / "attempts" / key, None)
    if e is None:
        return []
    if (not isinstance(e, dict) or e.get("attempt") != key or e.get("sha") != sha
            or e.get("purpose") != "primary" or not isinstance(e.get("exitCode"), int)):
        return [observation({"exitCode": 69, "stalled": False, "own": True, "seconds": 0,
                             "output": "Missing or conflicting QA receipt"}, {})]
    folder = str(e.get("out") or "")
    row = {"exitCode": e["exitCode"], "stalled": False, "seconds": e.get("seconds") or 0.0,
           "own": True, "out": folder}
    if row["exitCode"] != 0:
        try:
            with open(os.path.join(folder, "output.txt"), "rb") as fh:
                fh.seek(max(0, os.fstat(fh.fileno()).st_size - TAIL))
                row["output"] = fh.read().decode(errors="replace")
        except OSError:
            pass
    try:
        with open(os.path.join(folder, "signals.jsonl"), encoding="utf-8") as fh:
            row["signals"] = [json.loads(line) for line in fh]
    except (OSError, ValueError):
        row["signals"] = []
    row.update(perf=_read_json(os.path.join(folder, "perf.json"), {}))
    return [observation(row, e)]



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
            r = check_execution.execute([*runner(), "--start-shared"], cwd=work,
                                        env={**env(work), "QA_ROOT": os.path.abspath(work)}, stall_after_s=STALL_AFTER_S, reap_escaped=False)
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


def tick(work: str, charter: str, run: str) -> int:
    """A tester may still be writing or running a declared test. Only service startup belongs here."""
    if work and charter and os.path.isfile(os.path.join(work, qa.APP_FILE)):
        serve_shared(work)
    return 0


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
    before = earlier_runs(read_ledger(work), work, charter, test["command"], shared)
    if before:
        return {"status": qa.classify(test, before), "runs": before, "sha": sha}
    want = LIVE_RUNS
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
    return (f"QA evidence for `{test}`: {status}, {runs}. {said} "
            "The lead reviews recorded evidence. Resolve missing prerequisites before requesting another attempt.")

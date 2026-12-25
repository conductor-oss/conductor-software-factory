from __future__ import annotations

import json
import os
import errno
import multiprocessing
import time
from pathlib import Path

import pytest

from common import check_execution, verification
from common.exec import RunError, run
from common.polling import configure_registered_workers, configure_sdk_polling
from common.worker_lock import singleton_worker


def test_checks_do_not_share_a_vite_cache_or_leave_it_behind(tmp_path):
    caches = []
    for _ in range(2):
        result = check_execution.execute(["sh", "-ec", 'mkdir -p "$FACTORY_VITE_CACHE_ROOT"; echo "$FACTORY_VITE_CACHE_ROOT"'],
                                         cwd=str(tmp_path), env=check_execution.inherited_environment())
        assert result.exit_code == 0 and result.stdout.strip()
        cache = Path(result.stdout.strip())
        assert cache.name == "vite" and not cache.exists()
        caches.append(cache)
    assert caches[0] != caches[1]


def _fake_jdk(root: Path) -> Path:
    home = root / "jdk"
    java = home / "bin" / "java"
    java.parent.mkdir(parents=True)
    java.write_text("#!/bin/sh\necho 'openjdk version 21-test' >&2\n")
    java.chmod(0o755)
    return home


def test_worker_runtime_installation_covers_all_child_processes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = _fake_jdk(tmp_path)
    target = {"PATH": "/usr/bin:/bin"}
    monkeypatch.setattr(check_execution, "candidate_jdk_homes", lambda _version="": [str(home)])

    resolved = check_execution.install_runtime_environment(target)

    assert resolved == str(home)
    assert target["JAVA_HOME"] == str(home)
    assert target["PATH"].split(os.pathsep)[0] == str(home / "bin")


def test_worker_runtime_installation_does_not_depend_on_java(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(check_execution, "resolve_java_home", lambda _version=None: None)
    monkeypatch.setattr(check_execution, "runtime_bin_directories", lambda: ["/runtime/bin"])
    target = {"PATH": "/usr/bin:/bin"}

    assert check_execution.install_runtime_environment(target) is None
    assert target["PATH"].split(os.pathsep)[0] == "/runtime/bin"


def test_every_production_subprocess_uses_a_shared_runtime_environment():
    """Architectural gate for every current and future command-launch surface."""
    root = Path(__file__).resolve().parents[1]
    allowed = {
        root / "common" / "check_execution.py",
        root / "common" / "codex.py",
        # The zero-stall handover starts the next worker generation (run_workers.sh) detached from
        # this one; it must outlive this process, so it is a Popen with the inherited runtime
        # environment, not a tracked repository command.
        root / "common" / "source_watch.py",
        # The conformance adapter answers one JSON line per step of every trace for a whole replay: a
        # long-running interactive process, started with the inherited runtime environment.
        root / "common" / "conformance.py",
        # The test-runner wrapper agents run inside their own sandbox (its script text launches the agent's
        # own test command, in the agent's environment); the harness itself launches nothing from it.
        root / "common" / "test_budget.py",
        # The `docker` shim in a tree's tool bin (its script text runs the real docker in the environment of the
        # check that called it); what an agent asks for, the harness runs through check_execution.execute.
        root / "common" / "docker_relay.py",
        # The QA test runner (installed in a QA run's tree as .cc-cache/bin/qa-run): it copies the snapshot of the
        # code under test and runs one test's command there, in the environment of whoever started it. An agent
        # runs it inside its own sandbox; the harness starts it through check_execution.execute (swarm/qa.py).
        root / "common" / "qa_run.py",
        # The host's device service starts the emulator for one job as a Popen with the inherited runtime
        # environment (it is stopped when the job ends); its short host commands go through exec.run.
        root / "common" / "device_service.py",
        # Standalone scaffold smoke, invoked from a generated project to verify the template.
        root / "defaults" / "checks" / "app_starts.py",
    }
    direct_launchers = []
    for source in root.rglob("*.py"):
        if "tests" in source.parts or ".venv" in source.parts:
            continue
        text = source.read_text(encoding="utf-8")
        if any(call in text for call in ("subprocess.run(", "subprocess.Popen(",
                                         "subprocess.check_call(", "subprocess.check_output(")):
            direct_launchers.append(source)

    assert set(direct_launchers) == allowed
    for source in (root / "common" / "codex.py",):
        assert "env=check_execution.inherited_environment(" in source.read_text(encoding="utf-8")
    assert "check_execution.inherited_environment()" in (root / "common" / "source_watch.py").read_text(encoding="utf-8")
    # The long-lived helpers (browser server, device service, deploy proxy) start through the one detached launcher.
    for source in (root / "common" / "browser_service.py", root / "common" / "cloud_run.py", root / "common" / "device_service.py"):
        assert "check_execution.start_detached(" in source.read_text(encoding="utf-8")
    assert "check_execution.inherited_environment(env)" in (root / "common" / "conformance.py").read_text(encoding="utf-8")


def test_registered_workers_hold_sleep_inhibition_for_the_entire_call(monkeypatch: pytest.MonkeyPatch):
    from conductor.client.automator.task_handler import _decorated_functions

    observed = []

    def worker(_task):
        observed.append(check_execution.idle_sleep_inhibition_active())
        return "done"

    record = {"func": worker, "poll_timeout": 100, "poll_interval": 100}
    monkeypatch.setitem(_decorated_functions, ("sleep_inhibition_probe", ""), record)
    monkeypatch.setattr(check_execution.sys, "platform", "linux")

    configure_registered_workers()
    assert record["func"](object()) == "done"
    assert observed == [True]
    assert check_execution.idle_sleep_inhibition_active() is False
    assert record["lease_extend_enabled"] is True


def test_common_exec_preserves_nonzero_exit_details_after_shared_executor_migration(tmp_path: Path):
    with pytest.raises(RunError) as caught:
        run(["sh", "-c", "echo broken >&2; exit 7"], cwd=str(tmp_path))

    assert caught.value.code == 7
    assert "broken" in caught.value.stderr


def test_sdk_batch_poll_uses_the_configured_long_poll_timeout(monkeypatch: pytest.MonkeyPatch):
    from conductor.client.http.api.task_resource_api import TaskResourceApi

    observed: dict[str, object] = {}

    def original(_self, tasktype, **kwargs):
        observed["tasktype"] = tasktype
        observed.update(kwargs)
        return []

    monkeypatch.setenv("CONDUCTOR_POLL_TIMEOUT_MS", "5000")
    monkeypatch.setattr(TaskResourceApi, "batch_poll", original)
    monkeypatch.setattr(TaskResourceApi, "_conductor_harness_poll_patch", False, raising=False)
    # The live fleet on this host may be draining for a reload (a marker in the workers directory)
    # while the suite runs; this test is about the poll's timeouts, not the drain.
    from common import polling as _polling
    monkeypatch.setattr(_polling, "_draining", lambda: False)
    configure_sdk_polling()

    TaskResourceApi.batch_poll(object(), "coding_agent", count=8, timeout=100)

    assert observed == {"tasktype": "coding_agent", "count": 8, "timeout": 5000,
                        "_request_timeout": (10.0, 35.0)}


def test_local_idle_pollers_leave_capacity_for_console_reads(monkeypatch):
    from common.polling import poll_interval_ms, poll_timeout_ms

    for key in ("CONDUCTOR_POLL_TIMEOUT_MS", "CONDUCTOR_POLL_INTERVAL_MS"):
        monkeypatch.delenv(key, raising=False)
    for host in ("localhost", "127.0.0.1", "[::1]"):
        monkeypatch.setenv("CONDUCTOR_SERVER_URL", f"http://{host}:8080/api")
        assert (poll_timeout_ms(), poll_interval_ms()) == (200, 1000)
    monkeypatch.setenv("CONDUCTOR_SERVER_URL", "https://factory.example/api")
    assert (poll_timeout_ms(), poll_interval_ms()) == (5000, 500)


def test_a_lost_poll_response_is_bounded_but_a_healthy_long_poll_is_not(monkeypatch: pytest.MonkeyPatch):
    """The coding_agent poller (pid 60595, 2026-11-07) blocked in recv for over an hour on a batch
    poll the server never answered, because the SDK sends ``timeout=None`` to httpx (no timeout at
    all). The poll call carries its own bound: the server's long-poll timeout plus a grace period,
    so a poll that returns when the server says it will never trips, and one that never returns
    does. The SDK treats the resulting error as a poll failure (backoff, poll again) — not a task
    failure, since no task is held during a poll."""
    from common.polling import POLL_RESPONSE_GRACE_S, poll_response_bound, poll_timeout_ms

    monkeypatch.setenv("CONDUCTOR_POLL_TIMEOUT_MS", "30000")
    connect, read = poll_response_bound()
    assert read == 30.0 + POLL_RESPONSE_GRACE_S
    assert read > poll_timeout_ms() / 1000.0 and connect > 0
    # The SDK's REST layer turns a (connect, read) pair into httpx.Timeout(read, connect=connect);
    # anything else would silently fall back to "no timeout" again.
    from conductor.client.http.rest import RESTClientObject
    import httpx
    captured: dict[str, object] = {}

    class Client:
        is_closed = False

        def request(self, method, url, **kw):
            captured["timeout"] = kw.get("timeout")
            return httpx.Response(200, json=[], request=httpx.Request(method, url))

    RESTClientObject(connection=Client()).request("GET", "http://conductor/api/tasks/poll/batch/x",
                                                   _request_timeout=poll_response_bound())
    assert captured["timeout"] == httpx.Timeout(read, connect=connect)


def test_identical_worker_deployments_cannot_take_two_locks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CONDUCTOR_WORKER_LOCK_DIR", str(tmp_path))
    with singleton_worker("http://localhost:8080/api", ["campaign", "gitops"]):
        with pytest.raises(RuntimeError, match="duplicate worker deployment refused"):
            with singleton_worker("http://localhost:8080/api", ["gitops", "campaign"]):
                pass


def test_overlapping_worker_deployments_cannot_duplicate_a_task_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CONDUCTOR_WORKER_LOCK_DIR", str(tmp_path))
    with singleton_worker("http://localhost:8080/api", ["campaign", "gitops"]):
        with pytest.raises(RuntimeError, match="module=campaign"):
            with singleton_worker("http://localhost:8080/api", ["campaign"]):
                pass


def test_forked_poller_child_does_not_keep_the_supervisor_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    if not hasattr(os, "register_at_fork"):
        pytest.skip("requires POSIX fork hooks")
    monkeypatch.setenv("CONDUCTOR_WORKER_LOCK_DIR", str(tmp_path))

    context = multiprocessing.get_context("fork")
    parent, child = context.Pipe()

    def forked_poller(signal) -> None:
        signal.send("ready")
        signal.recv()
        try:
            with singleton_worker("http://localhost:8080/api", ["campaign"]):
                signal.send("acquired")
        except RuntimeError:
            signal.send("blocked")

    with singleton_worker("http://localhost:8080/api", ["campaign"]):
        process = context.Process(target=forked_poller, args=(child,))
        process.start()
        assert parent.recv() == "ready"
    # Parent release must be sufficient while the forked child remains alive.
    # This would be ``blocked`` if that child retained the inherited lock FD.
    parent.send("try")
    assert parent.recv() == "acquired"
    process.join()
    assert process.exitcode == 0


def test_execute_stops_what_a_command_leaves_running(tmp_path):
    """A check that starts a server and never stops it leaves nothing behind: the next check must test
    the head under test, not a listener from the day before (run 5456297e)."""
    import os, signal, subprocess, time
    from common import check_execution
    marker = tmp_path / "pid"
    res = check_execution.execute(["sh", "-c", f"sleep 300 & echo $! > {marker}; echo started"], cwd=str(tmp_path),
                                  env=check_execution.inherited_environment())
    assert res.exit_code == 0 and "started" in res.stdout
    pid = int(marker.read_text().strip())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.1)
    else:
        os.kill(pid, signal.SIGKILL)
        raise AssertionError("the background sleep the command left behind is still running")


def test_shared_memory_a_killed_process_left_is_released_and_one_in_use_is_kept(monkeypatch):
    """A Postgres stopped with SIGKILL keeps its shared-memory segment; with 31 of the machine's 32 leaked, no
    check could start a database (run 77137b72). Only segments nothing uses, whose creator is gone, are removed."""
    import subprocess
    from common import check_execution as ce
    listing = ("IPC status\nT     ID     KEY        MODE       OWNER    GROUP NATTCH  CPID  LPID\nShared Memory:\n"
               "m 101 0x1 --rw------- me staff 0 999991 0\n"      # leaked: nothing attached, creator gone
               "m 102 0x2 --rw------- me staff 17 41563 41563\n"   # the operator's Postgres: attached
               "m 103 0x3 --rw------- me staff 0 41000 0\n"        # unattached, creator still running
               "m 104 0x4 --rw------- other staff 0 999992 0\n")   # another user's
    removed = []

    def fake_run(argv, **kw):
        if argv[0] == "ipcs":
            return subprocess.CompletedProcess(argv, 0, stdout=listing, stderr="")
        removed.append(argv[-1])
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
    monkeypatch.setattr(ce.subprocess, "run", fake_run)
    monkeypatch.setattr(ce.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(ce.sys, "platform", "darwin")
    monkeypatch.setenv("USER", "me")
    monkeypatch.setattr(ce, "_alive", lambda pid: pid == 41000)
    assert ce.release_leaked_shm() == 1 and removed == ["101"]


def test_every_check_command_first_releases_leaked_shared_memory(monkeypatch, tmp_path):
    """Released only after a kill, it found the killed database still holding its segment; 21 leaked in one run."""
    from common import check_execution as ce
    calls = []
    monkeypatch.setattr(ce, "release_leaked_shm", lambda: calls.append(1) or 0)
    r = ce.execute(["true"], cwd=str(tmp_path), env=ce.inherited_environment())
    assert r.exit_code == 0 and calls


def test_the_android_sdk_named_in_the_environment_puts_adb_and_the_emulator_on_every_command_s_path(tmp_path, monkeypatch):
    from common import check_execution
    sdk = tmp_path / "sdk"
    (sdk / "platform-tools").mkdir(parents=True)
    (sdk / "emulator").mkdir()
    env = check_execution.inherited_environment({"ANDROID_SDK_ROOT": str(sdk)})
    path = env["PATH"].split(os.pathsep)
    assert str(sdk / "platform-tools") in path and str(sdk / "emulator") in path
    assert env["ANDROID_HOME"] == str(sdk)


@pytest.mark.skipif(os.name != "posix", reason="process sessions and lineage are POSIX")
def test_a_server_a_check_left_in_its_own_session_without_the_marker_is_stopped(tmp_path):
    """A check started its app detached, and the app renamed itself, which hides its environment (and the launch
    marker) from `ps`: 62 Next.js servers outlived run 3bf9ae76's measurements. Lineage stops it anyway."""
    import sys
    import time as _time
    from common import check_execution
    pidfile = tmp_path / "server.pid"
    starter = (
        "import os, subprocess, sys, time\n"
        "env = {k: v for k, v in os.environ.items() if k != 'CONDUCTOR_LAUNCH_ID'}\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'], env=env,\n"
        "                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,\n"
        "                     stderr=subprocess.DEVNULL)\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(1.5)\n"  # long enough for the lineage poller to see it, as a server outlives its check
    )
    result = check_execution.execute([sys.executable, "-c", starter], cwd=str(tmp_path),
                                     env=check_execution.inherited_environment())
    assert result.exit_code == 0, result.stderr
    pid = int(pidfile.read_text())
    gone = False
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            gone = True
            break
        _time.sleep(0.1)
    if not gone:
        os.kill(pid, 9)
    assert gone, "the server the check left in its own session is still running"

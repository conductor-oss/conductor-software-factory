"""Docker for agents through the harness (common/docker_relay.py): a sandboxed session's `docker` / `with-docker`
runs outside the sandbox in the agent's tree; a harness check's failing docker call keeps its error; an agent's
request about Docker is answered by checking the host. A fake `docker` stands in for the real one: no daemon here."""
import os
import signal
import stat
import subprocess
import threading
import time

import pytest

from common import check_execution, docker_relay, git, permissions


@pytest.fixture
def tree(tmp_path):
    work = str(tmp_path / "tree")
    git.ensure_ready(work)
    docker_relay.install(work)
    fake = tmp_path / "hostbin"
    fake.mkdir()
    (fake / "docker").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = fail ]; then echo "Cannot connect to the Docker daemon" >&2; exit 1; fi\n'
        'echo "real docker $* flag=${MY_FLAG:-} ask=${DOCKER_BY_HARNESS:-unset} cwd=$(basename "$PWD")"\n')
    (fake / "docker").chmod(0o755)
    bin_dir = os.path.join(work, ".cc-cache", "bin")
    env = {**os.environ, "PATH": os.pathsep.join([bin_dir, str(fake), os.environ.get("PATH", "")])}
    return work, env


@pytest.fixture
def serving(tree, monkeypatch):
    work, env = tree
    # The harness side builds its PATH with the runtime directories first; here the fake docker is the host's.
    monkeypatch.setattr(check_execution, "runtime_bin_directories", lambda: [])
    monkeypatch.setenv("PATH", env["PATH"])
    stop = threading.Event()

    def poll():
        while not stop.is_set():
            docker_relay.serve(work)
            time.sleep(0.05)
    threading.Thread(target=poll, daemon=True).start()
    yield
    stop.set()


def test_an_agents_docker_command_runs_outside_its_sandbox_in_its_tree_and_answers_with_its_output(tree, serving):
    work, env = tree
    os.makedirs(os.path.join(work, "server"))
    ask = {**env, docker_relay.ASK_ENV: "1", "MY_FLAG": "agent"}
    r = subprocess.run([os.path.join(work, ".cc-cache", "bin", "docker"), "info"], env=ask,
                       cwd=os.path.join(work, "server"), capture_output=True, text=True)
    # Run by the harness: the agent's own variable is carried, the ask is not (it would ask again), in its folder.
    assert r.returncode == 0 and r.stdout.strip() == "real docker info flag=agent ask=unset cwd=server"
    r = subprocess.run([os.path.join(work, ".cc-cache", "bin", "with-docker"), "sh", "-c", "echo hi; exit 7"],
                       env=ask, cwd=work, capture_output=True, text=True)
    assert (r.returncode, r.stdout.strip()) == (7, "hi")
    assert os.listdir(os.path.join(work, docker_relay.DIR_REL)) == []  # nothing left behind


def test_a_request_is_run_once_however_many_teammates_poll_the_tree(tree, monkeypatch):
    work, env = tree
    monkeypatch.setattr(docker_relay._POOL, "submit", lambda *a: ran.append(a))
    ran = []
    folder = os.path.join(work, docker_relay.DIR_REL)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "abc.json"), "w") as fh:
        fh.write('{"argv": ["docker", "ps"], "cwd": ".", "env": {}}')
    assert docker_relay.serve(work) + docker_relay.serve(work) == 1 and len(ran) == 1


def test_an_interrupted_command_is_stopped_by_the_harness(tree, serving):
    work, env = tree
    marker = os.path.join(work, "started")
    shim = subprocess.Popen([os.path.join(work, ".cc-cache", "bin", "with-docker"), "sh", "-c",
                             f"touch {marker}; exec sleep 600"], env={**env, docker_relay.ASK_ENV: "1"}, cwd=work)
    while not os.path.exists(marker):
        time.sleep(0.05)
    shim.send_signal(signal.SIGTERM)
    assert shim.wait() == 128 + signal.SIGTERM
    folder = os.path.join(work, docker_relay.DIR_REL)
    while not any(n.endswith(".exit") for n in os.listdir(folder)):
        time.sleep(0.05)
    exit_file = next(n for n in os.listdir(folder) if n.endswith(".exit"))
    assert open(os.path.join(folder, exit_file)).read() == "130"


def test_outside_a_sandbox_docker_is_the_real_one_and_a_failing_call_keeps_its_error_for_the_check(tree):
    work, env = tree
    errors = docker_relay.errors_file(work)
    r = check_execution.execute(["sh", "-c", "docker fail >/dev/null 2>&1; docker info"], cwd=work,
                                env={**env, docker_relay.ERRORS_ENV: errors})
    assert r.exit_code == 0 and "real docker info" in r.stdout
    kept = docker_relay.take_errors(errors)
    assert kept == "`docker fail` exited 1: Cannot connect to the Docker daemon" and not os.path.exists(errors)
    assert "docker calls that failed during this check:\n`docker fail`" in docker_relay.with_errors("FAIL", kept)


def test_a_docker_request_is_answered_from_the_host_and_anything_else_is_still_only_noted(tmp_path, monkeypatch):
    """Run 41986e33's request was only noted, and the same red went to an agent who could not run it three rounds."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    monkeypatch.setenv("CONDUCTOR_HARNESS_HOME", str(tmp_path / "home"))
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    monkeypatch.setattr(docker_relay, "host_status", lambda: (True, "server 29.5.2"))
    asked = [{"kind": "harness", "target": "Docker daemon for testcontainers", "why": "the integration test"},
             {"kind": "harness", "target": "device service: no emulator", "why": "Android jobs fail"}]
    out = permissions.submit("r-docker", 3, asked, workdir=repo, repo_key=repo)
    by_target = {d["target"]: d for d in out["decided"]}
    assert by_target["Docker daemon for testcontainers"]["decision"] == "answered"
    assert "with-docker <command>" in by_target["Docker daemon for testcontainers"]["note"]
    assert by_target["device service: no emulator"]["decision"] == "noted"
    assert "ANSWERED harness `Docker daemon for testcontainers`" in permissions.grants("r-docker")["text"]
    # Docker down on the host: the people watching are told the error `docker info` gave.
    monkeypatch.setattr(docker_relay, "host_status", lambda: (False, "`docker info` exited 1: daemon not running"))
    out = permissions.submit("r-down", 1, asked[:1], workdir=repo, repo_key=repo)
    from common import team_board
    assert out["decided"][0]["decision"] == "noted"
    assert "daemon not running" in team_board.fold_board("r-down")["exceptions"][0]["detail"]


def test_every_sandboxed_session_has_its_trees_bin_first_and_asks_the_harness(tmp_path):
    """Run 78b02b16's verifiers had no board watcher, so they were not given the ask and were refused the socket."""
    from common.coding_agent import _session_tool_env
    work = str(tmp_path / "tree")
    git.ensure_ready(work)
    env = _session_tool_env(work, None)
    assert env["PATH"].split(os.pathsep)[0] == os.path.join(work, ".cc-cache", "bin")
    assert env[docker_relay.ASK_ENV] == "1"
    assert os.access(os.path.join(work, ".cc-cache", "bin", "docker"), os.X_OK)


def test_a_session_serves_its_own_trees_docker_requests_with_or_without_a_board_watcher(tmp_path, monkeypatch):
    import asyncio
    from common import coding_agent
    served = []
    monkeypatch.setattr(coding_agent, "SERVE_INTERVAL_S", 0.01)
    monkeypatch.setattr(docker_relay, "serve", lambda tree: served.append(tree) or 0)

    async def session(*args, **kwargs):
        await asyncio.sleep(0.1)
        return {"ok": True}
    monkeypatch.setattr(coding_agent, "_run_session", session)
    assert asyncio.run(coding_agent.run_coding_agent("p", worktree=str(tmp_path))) == {"ok": True}
    assert served and set(served) == {os.path.realpath(str(tmp_path))}


def test_the_shims_are_executable_python(tree):
    work, _ = tree
    for name in docker_relay.NAMES:
        path = os.path.join(work, ".cc-cache", "bin", name)
        assert os.stat(path).st_mode & stat.S_IXUSR and open(path).read().startswith("#!/usr/bin/env python3")

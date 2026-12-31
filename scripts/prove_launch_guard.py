"""Crash disposable parents of actual commands and adapters. Never start a fleet."""
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))

CHILD = r"""
from pathlib import Path
import os, signal, subprocess, sys, time
marker = os.environ['CONDUCTOR_LAUNCH_ID']
other = subprocess.Popen([sys.executable, '-c',
    'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN);time.sleep(180)'], start_new_session=True)
Path('marker.tmp').write_text(marker)
Path('marker.tmp').rename('marker')
if os.environ['CASE'].startswith('docker'):
    subprocess.run(['docker','run','--pull=never','--rm','--sig-proxy=false','--network','none',
                    '--name',os.environ['CONTAINER'],os.environ['IMAGE'],'sleep','180'], check=True)
else:
    while not Path('release').exists():
        time.sleep(0.05)
    other.kill()
    other.wait()
"""


def parent(case, folder):
    from common import check_execution, conformance, docker_relay
    if case != "docker-direct":
        docker_relay.install(str(folder))
    env = check_execution.inherited_environment(dict(CASE=case, CONTAINER=folder.name, IMAGE=os.getenv(
        "CSF_EVAL_IMAGE", "alpine:3.20"), CONDUCTOR_PATH_PREPEND=str(folder / ".cc-cache/bin")))
    if case == "docker-relay":
        from common import capabilities, launch_guard
        marker = check_execution.new_launch_marker()
        guard = launch_guard.Guard(marker)
        try:
            session = capabilities.Readiness("", str(folder), marker)
            child = subprocess.Popen([sys.executable, "child.py"], cwd=folder, env={
                **env, docker_relay.ASK_ENV: "1", check_execution.LAUNCH_MARKER: marker})
            while child.poll() is None:
                docker_relay.serve(str(folder), session)
                time.sleep(0.1)
        finally:
            guard.close()
    elif case == "command":
        result = check_execution.execute([sys.executable, "child.py"], cwd=str(folder), env=env)
        assert result.exit_code == 0
    else:
        adapter = conformance.Adapter("python3 child.py", str(folder), env)
        try:
            adapter.call({"op": "reset"})
        finally:
            adapter.close()


def until(condition):
    deadline = time.monotonic() + 35
    while not condition():
        if time.monotonic() > deadline:
            raise RuntimeError("Timed out waiting for lifecycle evidence")
        time.sleep(0.1)


def container(name):
    return subprocess.check_output(["docker", "ps", "--filter", "name=^/" + name + "$",
                                    "--format", '{{.Label "csf.check"}}'], text=True).strip()


def prove(root, docker):
    from common import check_execution, launch_guard

    def start(case):
        folder = root / ("csf-eval-" + uuid.uuid4().hex)
        folder.mkdir()
        (folder / "child.py").write_text(CHILD)
        proc = subprocess.Popen([sys.executable, __file__, case, str(folder)], start_new_session=True)
        until(lambda: proc.poll() is not None or (folder / "marker").is_file())
        assert proc.poll() is None
        marker = (folder / "marker").read_text()
        until(lambda: len(check_execution._marked_pids(marker)) >= 2)
        return proc, folder, marker

    control, sibling, active = start("command")
    try:
        for case in ["adapter", "command", "sweep"] + (["docker", "docker-direct", "docker-relay"] if docker else []):
            owner, folder, marker = start(case)
            try:
                if case.startswith("docker"):
                    until(lambda: container(folder.name) == marker)
                if case == "sweep":
                    # Simulate a supervisor taking the observer down as well.
                    rows = subprocess.check_output(["ps", "-Ao", "pid=,ppid=,command="], text=True).splitlines()
                    observer, = [int(p) for p, pp, cmd in (s.split(None, 2) for s in rows if len(s.split()) >= 3)
                                 if int(pp) == owner.pid and "launch_guard.py" in cmd and marker in cmd]
                    os.kill(observer, signal.SIGKILL)
                launch_guard.sweep()
                assert check_execution._marked_pids(marker) and check_execution._marked_pids(active)
                owner.kill()
                owner.wait()
                if case == "sweep":
                    launch_guard.sweep()
                until(lambda: not (launch_guard.directory() / marker).exists())
                assert not check_execution._marked_pids(marker)
                if case.startswith("docker"):
                    assert not container(folder.name)
                assert control.poll() is None and check_execution._marked_pids(active)
                print(folder.name, case, "owner killed, children gone, sibling alive", flush=True)
            finally:
                if owner.poll() is None:
                    owner.kill()
                    owner.wait()
                check_execution.reap_marked(marker)
                if case.startswith("docker") and container(folder.name) == marker:
                    subprocess.run(["docker", "rm", "-f", folder.name], check=True)
    finally:
        (sibling / "release").touch()
        until(lambda: control.poll() is not None)
        assert control.returncode == 0
        assert not check_execution._marked_pids(active)
    assert not list(launch_guard.directory().iterdir())
    print(sibling.name, "normal completion, no remaining leases", flush=True)


def silent_containers(root):
    """Use an accelerated inactivity window. A silent busy builder must outlive several windows."""
    from common import check_execution
    for busy in (True, False):
        name = "csf-quiet-" + uuid.uuid4().hex
        body = ("end=$(($(date +%s)+13)); while [ $(date +%s) -lt $end ]; do i=0; "
                "while [ $i -lt 40000 ]; do i=$((i+1)); done; done") if busy else "sleep 45"
        result = check_execution.execute(
            ["docker", "run", "--rm", "--network", "none", "--pull=never", "--name", name,
             os.getenv("CSF_EVAL_IMAGE", "alpine:3.20"), "sh", "-c", body],
            cwd=str(root), env=check_execution.inherited_environment({}), stall_after_s=4)
        assert (result.exit_code == 0 and not result.stalled) if busy else result.stalled, result
        assert not container(name)
        print(name, "busy" if busy else "idle", result.duration_seconds, "stalled", result.stalled, flush=True)


def shared_instance(root):
    from common import qa_run, csf_port, qa_live, check_execution
    from swarm import qa
    folder = root / str(uuid.uuid4())
    home = folder / qa_run.SERVICES_REL
    home.mkdir(parents=True)
    runner = folder / qa_live.RUNNER_REL
    runner.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(qa_run.__file__, runner)
    shutil.copyfile(csf_port.__file__, runner.parent / "csf_port.py")
    (folder / qa_run.QA_REL).mkdir(parents=True)
    (folder / qa_run.QA_REL / "app.json").write_text(json.dumps(dict(
        start="python3 app.py", ports=["PORT"], url="http://127.0.0.1:{PORT}")))
    (home / "app.py").write_text("""import http.server, os
http.server.HTTPServer(("127.0.0.1", int(os.environ["PORT"])),
                       http.server.SimpleHTTPRequestHandler).serve_forever()
""")
    env = check_execution.inherited_environment({"QA_ROOT": str(folder)})
    state = folder / qa_run.SHARED_FILE
    try:
        error = qa._start_shared_now(str(folder), env)
        assert not error, error
        before = json.loads(state.read_text())
        assert csf_port.healthy(before, qa_run._answers)
        assert not qa._start_shared_now(str(folder), env)
        assert json.loads(state.read_text())["token"] == before["token"]
        print(folder.name, "shared QA service retained across checks", flush=True)
    finally:
        if state.exists():
            csf_port.cleanup(json.loads(state.read_text()))


if __name__ == "__main__":
    if len(sys.argv) == 3:
        parent(sys.argv[1], Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.update(CSF_HOME=tmp, STATE_DIR=tmp + "/state", FACTORY_STORAGE="sqlite")
            shared_instance(Path(tmp).resolve())
            prove(Path(tmp).resolve(), "--docker" in sys.argv)
            if "--docker" in sys.argv:
                silent_containers(Path(tmp).resolve())

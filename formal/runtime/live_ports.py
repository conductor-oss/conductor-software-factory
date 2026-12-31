"""Use real listeners, competing binders, standalone qa-run and the installed JS kit."""

import concurrent.futures
import contextlib
import http.server
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "workers"))
from common import csf_port as ports, qa_run

server = """
from http.server import BaseHTTPRequestHandler, HTTPServer
import os,sys,time
from pathlib import Path
port=int(os.environ['PORT'])
if 'race' in sys.argv:
    assert os.environ['CALLBACK'] == f'http://localhost:{port}/callback'
with open('attempts','a') as f: print(port,file=f)
if 'race' in sys.argv and not Path('bound').exists():
    Path('chosen').write_text(str(port))
    while not Path('bound').exists(): time.sleep(.01)
if 'slow' in sys.argv: time.sleep(1)
if 'conflict' in sys.argv: sys.exit('EADDRINUSE')
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'intended')
HTTPServer(('127.0.0.1', port),Handler).serve_forever()
"""


def read(url):
    with urllib.request.urlopen(url, timeout=3) as response:
        return response.read()


def stress():
    def start(n):
        token = secrets.token_hex(16)
        with tempfile.TemporaryDirectory() as wd:
            doc = subprocess.check_output([root / "scripts/csf-port", "PORT"], cwd=wd)
            port = int(json.loads(doc)["PORT"])
            assert 49152 <= port <= 65535
            sock = socket.socket()
            sock.bind(("127.0.0.1", port))
            sock.listen()
            return sock, port, token

    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        opened = list(pool.map(start, range(100)))
    try:
        assert len({p for _, p, _ in opened}) == 100
        for listener, port, token in opened:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                with listener.accept()[0] as peer:
                    peer.sendall(token.encode())
                    assert client.recv(128) == token.encode()
    finally:
        for listener, _, _ in opened:
            listener.close()
    assert not any(ports.connected(p) for _, p, _ in opened)
    print("100 simultaneous listeners and unique responses, all released", flush=True)


class Foreign(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests += 1
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"unrelated")


def project_sandbox(work):
    if sys.platform != "darwin":
        return []
    policy = ('(version 1)(allow default)(deny file-write* '
              f'(require-not (subpath "{work.resolve()}")))(allow file-write* (literal "/dev/null"))')
    return ["/usr/bin/sandbox-exec", "-p", policy]


def race(work, javascript):
    home = work / qa_run.SERVICES_REL
    home.mkdir(parents=True)
    (home / "app.py").write_text(server)
    endpoint = "{PORT}" if javascript else "3000"
    cfg = dict(start=f"python3 app.py race /tmp/qa-app.db --port {endpoint}",
               ports=["PORT" if javascript else endpoint], url=f"http://127.0.0.1:{endpoint}",
               env={"CALLBACK": "http://localhost:${PORT}/callback"})
    # The booking QA plan duplicated the foreground launch
    # as its own dependency. Exercise both copies under an actual bind race.
    cfg["services"] = dict(start=cfg["start"], ports=cfg["ports"], stop="pkill -f qa-port-fixture")
    cfg["stop"] = cfg["services"]["stop"]
    recipe = ports.normalize(cfg, home)
    assert not recipe["services"] and not recipe["stop"] and recipe["ports"] == ["PORT"]
    assert "./qa-app.db --port {PORT}" in recipe["start"]
    assert ports.normalize(recipe, home) == recipe
    with contextlib.ExitStack() as stack:

        def steal():
            for _ in range(500):
                if (home / "chosen").exists() and (home / "chosen").stat().st_size:
                    break
                time.sleep(0.01)
            port = int((home / "chosen").read_text())
            other = stack.enter_context(http.server.HTTPServer(("127.0.0.1", port), Foreign))
            other.requests = 0
            threading.Thread(target=other.serve_forever, daemon=True).start()
            stack.callback(other.shutdown)
            (home / "bound").touch()
            return other

        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            foreign = pool.submit(steal)
            if javascript:
                (home / "check.mjs").write_text("""
import assert from 'node:assert/strict';
const {withApp} = await import(process.env.QA_KIT);
let calls = 0;
await assert.rejects(withApp(async app => {
  calls++;
  assert.equal(await (await fetch(app.url)).text(), 'intended');
  throw Error('unrelated failing assertion');
}, JSON.parse(process.env.OPTIONS)), /unrelated failing assertion/);
assert.equal(calls, 1);
""")
                subprocess.run(
                    project_sandbox(work) + ["node", "check.mjs"],
                    cwd=home,
                    check=True,
                    timeout=30,
                    env={
                        **os.environ,
                        "QA_ROOT": str(work),
                        "QA_RUN_DIR": str(home),
                        "QA_KIT": str(root / "workers/common/qa_kit.mjs"),
                        "QA_SERVICE_PORTS": "{}",
                        "QA_TARGET_URL": "",
                        "OPTIONS": json.dumps(cfg),
                    },
                )
            else:
                url, error = qa_run.shared_app(str(work), cfg)
                assert url, error
                state = json.loads((work / qa_run.SHARED_FILE).read_text())
                stack.callback(ports.cleanup, state)
                assert read(url) == b"intended"
                assert qa_run.shared_app(str(work), cfg) == (url, "")
                # Simulate stale state pointing at a real unrelated listener.
                stale = {**state, "url": "http://127.0.0.1:" + str(foreign.result().server_port)}
                assert not ports.healthy(stale, qa_run._answers)
                ports.cleanup(state)
            other = foreign.result()
            attempts = (home / "attempts").read_text().split()
            assert len(set(attempts)) == len(attempts) == 2, attempts
            assert not ports.connected(attempts[-1])
            assert other.requests == 0
            assert read(f"http://127.0.0.1:{other.server_port}") == b"unrelated"
            print("race", "private" if javascript else "shared", attempts, "foreign listener survived", flush=True)


def sandbox_runner(work):
    """Reproduce the booking QA sandbox failure with the installed runner and an actual HTTP request."""
    from common import qa_live
    from swarm import qa

    work = work.resolve()
    base = work / qa_run.BASE_REL
    base.mkdir(parents=True)
    (base / "app.py").write_text(server)
    tests = work / qa_run.QA_REL / "tests" / "probe"
    tests.mkdir(parents=True)
    (tests / "visit.mjs").write_text("""
const {main, withApp} = await import(process.env.QA_KIT);
await main(() => withApp(async app => {
  if (await (await fetch(app.url)).text() !== 'intended') throw Error('unexpected server');
  console.log('private HTTP', app.url);
  const first = app.pid;
  await app.restart();
  if (first === app.pid || await (await fetch(app.url)).text() !== 'intended') throw Error('restart failed');
}));
""")
    start = "python3 app.py --port 8080"
    cfg = dict(start=start, ports=["8080"], url="http://127.0.0.1:8080",
               services=dict(start=start, ports=["8080"]))
    (work / qa_run.QA_REL / "app.json").write_text(json.dumps(cfg))
    runner = qa.install_runner(str(work))
    env = dict(os.environ, QA_ROOT=str(work), QA_KIT=str(root / "workers/common/qa_kit.mjs"),
               QA_TARGET_URL="", TMPDIR=str(base.parent))
    env["PATH"] = str(Path(runner).parent) + os.pathsep + env["PATH"]
    args = ["node", ".cc/qa/tests/probe/visit.mjs"]
    sandbox = project_sandbox(work)

    def invoke(command, code=0):
        proc = subprocess.run(sandbox + command, cwd=work, env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        assert proc.returncode == code, proc.stdout
        return proc.stdout
    assert 49152 <= int(invoke(["csf-port"])) <= 65535
    argv = [runner, "--", *args]
    output = invoke(argv)
    print(output.strip(), flush=True)
    url = output.split('private HTTP ', 1)[1].splitlines()[0]
    assert not ports.connected(ports.urlsplit(url).port), "test server survived teardown"
    # The launch recipe participates in the attempt ID. Only the original
    # recipe may reuse its pass. Failed setup contributes no assertion result.
    original = json.dumps(cfg)
    cfg["ports"] = ["BAD-PORT"]
    cfg["url"] = "http://127.0.0.1:{BAD-PORT}"
    cfg["services"] = {}
    (work / qa_run.QA_REL / "app.json").write_text(json.dumps(cfg))
    assert "test did not run" in invoke(argv, qa_run.NOT_RUN)
    ledger = qa_live.read_ledger(str(work))
    assert [r["exitCode"] for r in ledger] == [0, qa_run.NOT_RUN], ledger
    proof = qa_live.earlier_runs(ledger, str(work), "probe", " ".join(args), False)
    assert [(r["exitCode"], r["outcome"]) for r in proof] == [(qa_run.NOT_RUN, "UNRESOLVED")], proof
    (work / qa_run.QA_REL / "app.json").write_text(original)
    proof = qa_live.earlier_runs(ledger, str(work), "probe", " ".join(args), False)
    assert [(r["exitCode"], r["outcome"]) for r in proof] == [(0, "PASS")], proof
    print("Installed port CLI and private QA runner passed. Setup failure excluded from verdict.", flush=True)


def negative(work):
    home = work / qa_run.SERVICES_REL
    home.mkdir(parents=True)
    (home / "app.py").write_text(server)
    url, problem = qa_run.shared_app(
        str(work), dict(start="python3 app.py conflict", ports=["PORT"], url="http://127.0.0.1:{PORT}")
    )
    assert not url and "attempt 3" in problem
    assert len(set((home / "attempts").read_text().split())) == 3
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        t = time.monotonic()
        assert not qa_run._answers("http://127.0.0.1:" + str(listener.getsockname()[1]))
        assert 1.8 < time.monotonic() - t < 4
    print("exhausted exactly three attempts, hung HTTP probe stopped in 2s")


def recovery(work):
    home = work / qa_run.SERVICES_REL
    home.mkdir(parents=True)
    (home / "app.py").write_text(server)
    (work / qa_run.QA_REL).mkdir(parents=True)
    (work / qa_run.QA_REL / "app.json").write_text(
        json.dumps(dict(start="python3 app.py slow", ports=["PORT"], url="http://127.0.0.1:{PORT}"))
    )
    state = work / qa_run.SHARED_FILE
    pending = Path(str(state) + ".pending")
    env = {**os.environ, "QA_ROOT": str(work)}
    argv = [sys.executable, qa_run.__file__, "--start-shared"]

    def start():
        child = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, text=True)
        for _ in range(100):
            if pending.exists():
                return child, json.loads(pending.read_text())
            time.sleep(0.025)
        child.terminate()
        raise AssertionError("startup was never journalled")

    try:
        interrupted, before = start()
        interrupted.kill()
        interrupted.wait()
        url = subprocess.check_output(argv, env=env, text=True, timeout=20).strip()
        assert read(url) == b"intended"
        assert not ports.connected(before["ports"]["PORT"])
        after = json.loads(state.read_text())
        assert before["token"] != after["token"]
        assert subprocess.check_output(argv, env=env, text=True, timeout=20).strip() == url
        assert json.loads(state.read_text())["token"] == after["token"]
        ports.cleanup(after)
        # A different process takes the old endpoint before another runner recovers.
        with http.server.HTTPServer(("127.0.0.1", int(after["ports"]["PORT"])), Foreign) as unrelated:
            unrelated.requests = 0
            threading.Thread(target=unrelated.serve_forever, daemon=True).start()
            try:
                recovered = subprocess.check_output(argv, env=env, text=True, timeout=20).strip()
                assert recovered != url and read(recovered) == b"intended"
                assert unrelated.requests == 0
            finally:
                unrelated.shutdown()
        ports.cleanup(json.loads(state.read_text()))
        cancelled, attempt = start()
        pending.unlink()
        assert cancelled.wait(timeout=10) != 0
        assert not state.exists() and not ports.connected(attempt["ports"]["PORT"])
        print("recovered after runner exit, reused generation, rejected takeover, cancelled pending launch")
    finally:
        for file in (state, pending):
            if file.exists():
                ports.cleanup(json.loads(file.read_text()))


def scaffold(work):
    import shutil

    scripts = work / "scripts"
    shutil.copytree(root / "app-templates/_shared/scripts", scripts)
    (work / ".env.example").write_text("WEB_PORT=8080\n")
    (work / "app.py").write_text(server)
    start = work / "start.sh"
    start.write_text("""#!/bin/bash
set -eu
. scripts/launch.sh
launch_env
launch_running web || launch_port WEB_PORT 8080
export PORT=$WEB_PORT
launch_part web "http://127.0.0.1:$WEB_PORT/" python3 app.py
""")
    stop = work / "stop.sh"
    stop.write_text("#!/bin/bash\nset -eu\n. scripts/launch.sh\nlaunch_env\nlaunch_stop web\n")
    start.chmod(0o700)
    stop.chmod(0o700)
    try:
        subprocess.run([start], cwd=work, check=True, timeout=15)
        url = (work / ".run/web.url").read_text().strip()
        assert int(ports.urlsplit(url).port) >= 49152 and read(url) == b"intended"
        subprocess.run([start], cwd=work, check=True, timeout=15)
        assert len((work / "attempts").read_text().split()) == 1
        # Keep the original PID alive but lose the advertised endpoint.
        unused = ports.allocate(["UNUSED"], uuid.uuid4().hex)["UNUSED"]
        (work / ".run/web.url").write_text(f"http://127.0.0.1:{unused}/")
        subprocess.run([start], cwd=work, check=True, timeout=15)
        assert len((work / "attempts").read_text().split()) == 2
        assert read((work / ".run/web.url").read_text().strip()) == b"intended"
    finally:
        subprocess.run([stop], cwd=work, check=True, timeout=15)
    assert not ports.connected(ports.urlsplit(url).port)
    smoke = [sys.executable, root / "workers/defaults/checks/app_starts.py"]
    subprocess.run(smoke, cwd=work, check=True, timeout=15)
    start.write_text('#!/bin/bash\nexport PORT=$WEB_PORT\necho "READY web http://127.0.0.1:$PORT/"\nexec python3 app.py slow\n')
    subprocess.run(smoke, cwd=work, check=True, timeout=15)
    assert not ports.connected((work / "attempts").read_text().split()[-1])
    start.write_text("#!/bin/bash\nexit 0\n")
    rejected = subprocess.run(smoke, cwd=work, capture_output=True, text=True, timeout=15)
    assert rejected.returncode and "printed no" in rejected.stdout
    print("scaffold rechecked cached URLs, exercised both launch modes and rejected exit-only success")


def dependencies(work):
    home = work / qa_run.SERVICES_REL
    home.mkdir(parents=True)
    stamp = work / ".cc-cache/qa-services.stamp"
    (home / "api.py").write_text("""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import os
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        status = 404 if self.path != '/health' or not Path('checked').exists() else (
            503 if Path('cold').exists() else 200)
        Path('checked').touch()
        if status == 503:
            Path('cold').unlink()
        with open('responses','a') as f: print(status,file=f)
        self.send_response(status)
        self.end_headers()
        self.wfile.write(b'intended')
Path('cold').touch()
HTTPServer(('127.0.0.1',int(os.environ['API_PORT'])),Handler).serve_forever()
""")
    recipe = dict(start="python3 api.py", ports=["API_PORT"], health="http://127.0.0.1:{API_PORT}/health")

    def ensure(**changes):
        problem = qa_run.start_services(str(work), {"services": {**recipe, **changes}})
        assert not problem, problem
        return json.loads(stamp.read_text())

    try:
        # A saved plan has remapped the command and ports, but the new health
        # field still describes the original port. It must reach the same service.
        assert not qa_run.start_services(str(work), {
            "_mapped": {"4000": "API_PORT"},
            "services": {**recipe, "health": "http://127.0.0.1:4000/health"},
        })
        first = json.loads(stamp.read_text())
        assert (home / "responses").read_text().split() == ["404", "503", "200"]
        assert ports.birth(first["group"]) == first["birth"]
        # Legacy plans gave numeric ports for both roles. The frontend and
        # its proxy must use the values actually assigned to their listeners.
        web = home / "web"
        web.mkdir()
        (web / "dev.config.js").write_text("const port = process.env.WEB_PORT ?? '5173';\n"
                                           "const backend = process.env.API_PORT || '4000';\n")
        (home / "front.py").write_text(
            "import os, urllib.request\n"
            "assert os.environ['WEB_PORT'] == os.environ['PORT']\n"
            "assert urllib.request.urlopen('http://127.0.0.1:'+os.environ['API_PORT']+'/health', timeout=2).read() == b'intended'\n"
            + server
        )
        cfg = dict(start="python3 front.py --workspace web", ports=["5173", "4000"],
                   url="http://127.0.0.1:5173/", services=dict(start="python3 api.py", ports=["4000"]))
        local = ports.normalize(cfg, str(home))
        state = work / qa_run.SHARED_FILE
        origin, issue = ports.shared(str(home), str(state), local,
                                    {"SERVICE_4000_PORT": first["ports"]["API_PORT"]}, "fixture", qa_run._answers)
        assert not issue and read(origin) == b"intended", issue
        assert ensure() == first and (home / "responses").read_text().split()[-2:] == ["200", "200"]
        (home / "cold").touch()
        assert ensure()["token"] != first["token"]
        detached = ensure(start="sh -c 'sleep .5 && python3 api.py &'")
        assert read(detached["health"]) == b"intended"
        worker = "python3 -c 'import time; time.sleep(.3); print(\"online\", flush=True); time.sleep(60)'"
        for spec in ("pid", "log:online"):
            running = ensure(start=worker, ports=[], health=spec)
            assert ensure(start=worker, ports=[], health=spec) == running
            ports.cleanup(running)
            assert ensure(start=worker, ports=[], health=spec)["token"] != running["token"]
        for spec in ("pid", "log:unseen"):
            problem = qa_run.start_services(str(work), {"services": dict(start="true", ports=[], health=spec)})
            assert "before readiness" in problem and not stamp.exists(), problem
        for spec in ("", "http://example.invalid:{API_PORT}/", "http://localhost:{OTHER_PORT}/health"):
            problem = qa_run.start_services(str(work), {"services": dict(start="true", ports=[], health=spec)})
            assert "services need" in problem, problem
    finally:
        qa_run.stop_services(str(work))
    assert not ports.connected(first["ports"]["API_PORT"])
    print("dependency health verified foreground, detached, HTTP status, PID, log, stale reuse and no-probe rejection")


def docker_collision():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as hog:
        cfg = {
            "start": "true",
            "ports": ["PORT"],
            "url": "http://127.0.0.1:{PORT}",
            "services": {"ports": ["DB_PORT"], "start": "bash boot", "stop": "docker compose down"},
        }
        home = Path(tmp) / qa_run.SERVICES_REL
        home.mkdir(parents=True)
        (Path(tmp) / qa_run.QA_REL).mkdir(parents=True)
        (Path(tmp) / qa_run.QA_REL / "app.json").write_text(json.dumps(cfg))
        (home / "compose.yaml").write_text("""services:
      db:
        image: postgres:16.11-alpine
        environment:
          POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
        ports:
          - "127.0.0.1:${DB_PORT}:5432"
        healthcheck:
          test: ["CMD", "pg_isready", "-U", "postgres"]
          interval: 1s
          retries: 30
    """)
        os.environ["POSTGRES_PASSWORD"] = uuid.uuid4().hex
        (home / "boot").write_text(
            'echo "$DB_PORT" >> tries\nfor i in {1..100}; do test -e bound && break; sleep .05; done; test -e bound || exit 1\nexec docker compose up -d --wait --wait-timeout 30'
        )

        def race():
            for _ in range(100):
                if (home / "tries").exists():
                    break
                time.sleep(0.02)
            port = int((home / "tries").read_text().strip())
            hog.bind(("127.0.0.1", port))
            hog.listen()
            (home / "bound").touch()

        t = threading.Thread(target=race, daemon=True)
        t.start()
        try:
            problem = qa_run.start_services(tmp, cfg)
            assert not problem, problem
            tries = (home / "tries").read_text().split()
            print("PostgreSQL ports", tries, flush=True)
            assert len(set(tries)) == 2 and ports.connected(tries[0])
            assert not qa_run.start_services(tmp, cfg) and (home / "tries").read_text().split() == tries
            assert (
                subprocess.check_output(
                    [
                        "docker",
                        "compose",
                        "-p",
                        qa_run.services_project(tmp),
                        "exec",
                        "-T",
                        "db",
                        "psql",
                        "-U",
                        "postgres",
                        "-Atc",
                        "select 1",
                    ],
                    cwd=home,
                    text=True,
                ).strip()
                == "1"
            )
            print("PostgreSQL answered SELECT 1, retry reused the original database")
        finally:
            qa_run.stop_services(tmp)
            t.join(5)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    os.environ.update(PORT="8750", QA_SHARED_BY_HARNESS="0")
    print("Port evaluation", uuid.uuid4(), flush=True)
    if "--docker" in sys.argv:
        docker_collision()
    stress()
    with tempfile.TemporaryDirectory() as tmp:
        race(Path(tmp) / "shared", False)
        race(Path(tmp) / "private", True)
        sandbox_runner(Path(tmp) / "sandbox")
        negative(Path(tmp) / "negative")
        recovery(Path(tmp) / "recovery")
        dependencies(Path(tmp) / "dependencies")
        scaffold(Path(tmp) / "scaffold")

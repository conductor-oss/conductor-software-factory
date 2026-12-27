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


def race(work, javascript):
    home = work / qa_run.SERVICES_REL
    home.mkdir(parents=True)
    (home / "app.py").write_text(server)
    cfg = dict(start="python3 app.py race", ports=["3000"], url="http://127.0.0.1:3000")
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
                    ["node", "check.mjs"],
                    cwd=home,
                    check=True,
                    timeout=30,
                    env={
                        **os.environ,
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
launch_port WEB_PORT 8080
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
    finally:
        subprocess.run([stop], cwd=work, check=True, timeout=15)
    assert not ports.connected(ports.urlsplit(url).port)
    print("shell scaffold gave 8080 a dynamic endpoint, reused it and released it")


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
        negative(Path(tmp) / "negative")
        recovery(Path(tmp) / "recovery")
        scaffold(Path(tmp) / "scaffold")

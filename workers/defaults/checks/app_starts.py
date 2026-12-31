#!/usr/bin/env python3
"""app-starts: the app starts with one command and no setup, answers on the ports it is given, keeps its data in
SQLite, renders in its theme, and stops (the harness's launch contract, docs/APP_LAUNCH.md in the harness).

Run from a freshly generated project when verifying its scaffold:
1. Chooses a free port for every `<PART>_PORT` variable in .env.example and a fresh, empty DATA_DIR.
2. Runs ./start.sh in an isolated RUN_DIR. start.sh must start every part in the
   background or foreground and announce each endpoint with `READY <part> <url>` (a pipeline: `DONE <part> <path>`).
3. Each URL must answer, on the port it was given (proof the ports can be overridden).
4. When .env.example has DATABASE_URL, a SQLite database must now be in DATA_DIR (proof the default needs no setup).
5. A part named web, ui, frontend, site, app or console, or whose URL answers HTML, must render in the app's theme
   when the tree has one (.ux-theme/ or product/ux/tokens.css): app_theme.mjs, in the harness's browser.
6. ./stop.sh must exit 0, and every port must be free again.
On a failure it prints why, and the last lines of each part's log in .run/.
"""
import glob
import http.cookiejar
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.getcwd()
ENV_LINE = re.compile(r"^\s*(?:export\s+)?((?:[A-Z][A-Z0-9_]*)?PORT)\s*=", re.M)
READY = re.compile(r"^\s*(READY|DONE)\s+(\S+)\s+(\S+)", re.M)
WEB_NAMES = {"web", "ui", "frontend", "site", "app", "console", "client", "www"}
ATTEMPTS = 40          # x 0.5 s for a URL start.sh already said is ready, and for a port to be let go


def fail(why: str) -> None:
    print(f"FAIL: {why}")
    for log in sorted(glob.glob(os.path.join(ROOT, ".run", "*.log")))[:6]:
        try:
            lines = open(log, encoding="utf-8", errors="replace").read().splitlines()[-40:]
        except OSError:
            continue
        print(f"----- last lines of {os.path.relpath(log, ROOT)} -----")
        print("\n".join(lines))
    sys.exit(1)


def free_port() -> int:
    import secrets
    with socket.socket() as s:
        for port in secrets.SystemRandom().sample(range(49152, 65536), 128):
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise OSError("no available dynamic port")


def answers(url: str, cafile=None, local_gateway=False) -> tuple[int, str]:
    """(status, content type); (0, why) when nothing answers."""
    try:
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=cafile)))
        if local_gateway:
            opener.add_handler(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        with opener.open(url, timeout=2) as r:
            return r.status, r.headers.get("content-type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", "") if e.headers else ""
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)


def listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start(env, given, launchers):
    """Read announcements while the launcher runs. The URL and artifact checks below decide readiness."""
    with tempfile.TemporaryFile() as output:
        p = subprocess.Popen(["./start.sh"], cwd=ROOT, env=env, stdout=output, stderr=output, start_new_session=True)
        launchers.append(p)
        started = time.monotonic()
        progress = started + 10
        while True:
            exited = p.poll() is not None
            size = os.fstat(output.fileno()).st_size
            text = os.pread(output.fileno(), size, 0).decode(errors="replace")
            announced = {int(port) for port in re.findall(r"^READY\s+\S+\s+https?://[^/:]+:(\d+)\b", text, re.M)}
            now = time.monotonic()
            if re.search("EADDRINUSE|already in use|port is already allocated", text, re.I):
                return text, "port collision"
            if exited and p.returncode:
                return text, "launcher failed before readiness"
            # A completed wrapper closes the list (some templates also declare
            # unused Compose ports). A live server need never close its output.
            if given <= announced or exited:
                return text, ""
            if now - started >= 120:
                return text, "startup deadline"
            if now >= progress:
                print(f"./start.sh PID {p.pid}, {int(now-started)}s, {size} bytes, announced {announced}", flush=True)
                progress += 10
            time.sleep(.25)


def stop(env, launchers):
    try:
        stopper = subprocess.Popen(["./stop.sh"], cwd=ROOT, env=env, start_new_session=True)
        try:
            return stopper.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(stopper.pid, signal.SIGKILL)
            return stopper.wait()
    finally:
        for p in launchers:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                except ProcessLookupError:
                    pass
        launchers.clear()


def run(cmd: list[str], env: dict) -> tuple[int, str]:
    p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = []
    for line in p.stdout:   # streamed: the harness's progress rule sees output while dependencies install
        sys.stdout.write(line)
        sys.stdout.flush()
        out.append(line)
    return p.wait(), "".join(out)


def sqlite_files(folder: str) -> list[str]:
    found = []
    for path in glob.glob(os.path.join(folder, "**", "*"), recursive=True):
        try:
            with open(path, "rb") as fh:
                if fh.read(16) == b"SQLite format 3\x00":
                    found.append(os.path.relpath(path, folder))
        except OSError:
            pass
    return found


def main() -> None:
    for f in ("start.sh", "stop.sh"):
        path = os.path.join(ROOT, f)
        if not os.path.isfile(path):
            fail(f"{f} is missing at the repository root")
        if not os.access(path, os.X_OK):
            fail(f"{f} is not executable (chmod +x {f})")
    env_example = open(os.path.join(ROOT, ".env.example"), encoding="utf-8").read() \
        if os.path.isfile(os.path.join(ROOT, ".env.example")) else ""
    start_text = open(os.path.join(ROOT, "start.sh"), encoding="utf-8", errors="replace").read()
    names = sorted(set(ENV_LINE.findall(env_example)) | set(re.findall(r"\$\{((?:[A-Z][A-Z0-9_]*)?PORT):[-=]\d", start_text)))
    # Templates can list ports used only by optional Compose profiles.
    expected = [n for n in names if re.search(r"\b" + n + r"\b", start_text)] or names
    if not names:
        fail("no `<PART>_PORT` variable in .env.example or start.sh: every port is a variable start.sh reads")
    ports = {}
    for name in names:
        value = free_port()
        while value in ports.values():
            value = free_port()
        ports[name] = value
    data = tempfile.mkdtemp(prefix="app-starts-data-")
    env = {**os.environ, **{n: str(p) for n, p in ports.items()}, "DATA_DIR": data}
    # The defaults, not this host's: no database URL, and no Conductor server or key of the machine running the check
    # (an app under test once started workflows and polled tasks on the operator's server).
    for name in [k for k in env if k == "DATABASE_URL" or k.startswith(("CONDUCTOR_", "SPRING_DATASOURCE"))]:
        env.pop(name, None)
    print("ports given: " + ", ".join(f"{n}={p}" for n, p in ports.items()) + f"; DATA_DIR={data}", flush=True)
    env["RUN_DIR"] = os.path.join(data, "run")
    if "PORT" not in ports:
        env.pop("PORT", None)
    launchers = []
    try:
        for attempt in range(1, 4):
            out, problem = start(env, {ports[n] for n in expected}, launchers)
            print(out, flush=True)
            if problem not in ("port collision", "startup deadline"):
                break
            if attempt < 3:
                stop(env, launchers)
                for name in names:
                    value = free_port()
                    while value in ports.values():
                        value = free_port()
                    ports[name] = value
                    env[name] = str(value)
                print(f"startup retry {attempt+1} with fresh ports {ports}", flush=True)
        if problem:
            fail(f"./start.sh: {problem}")
        parts = READY.findall(out)
        if not parts:
            fail("./start.sh printed no `READY <part> <url>` line (a pipeline: `DONE <part> <path>`)")
        given = set(ports.values())
        web = []
        for kind, name, where in parts:
            if kind == "DONE":
                if not os.path.exists(os.path.join(ROOT, where)) and not os.path.exists(where):
                    fail(f"{name} says DONE with {where}, which does not exist")
                continue
            m = re.match(r"https?://[^/:]+:(\d+)", where)
            if not m:
                fail(f"{name}: `{where}` is not a URL with a port")
            if int(m.group(1)) not in given:
                fail(f"{name} answers on port {m.group(1)}, not on the port it was given ({', '.join(f'{n}={p}' for n, p in ports.items())}): "
                     "start.sh must use the <PART>_PORT variables")
            status, ctype = 0, ""
            local_cert = os.path.join(env.get('RUN_DIR') or '.run', 'dex', 'cert.pem')
            dev_https = (os.path.isfile('.app-template/oidc-enabled') and os.path.isfile(local_cert)
                         and where.startswith(f'https://localhost:{m.group(1)}/'))
            for _ in range(ATTEMPTS):
                status, ctype = answers(where, local_cert if dev_https else None,
                                        os.path.isfile('compose.dex.yml') and where.startswith(f'http://localhost:{m.group(1)}/'))
                if status and status < 500:
                    break
                time.sleep(0.5)
            if not status or status >= 500:
                fail(f"{name} at {where} does not answer ({status or ctype})")
            print(f"ok: {name} answers {status} at {where}", flush=True)
            if name.lower() in WEB_NAMES or "text/html" in ctype:
                web.append((where, os.path.abspath(local_cert) if dev_https else None))
        if re.search(r"^\s*DATABASE_URL\s*=", env_example, re.M):
            found = sqlite_files(data)
            if not found:
                fail(f"no SQLite database in DATA_DIR ({data}) after start: with no DATABASE_URL the app keeps its "
                     "data in SQLite under $DATA_DIR, created and migrated on first start")
            print("ok: SQLite database " + ", ".join(found), flush=True)
        themed = os.path.isdir(os.path.join(ROOT, ".ux-theme")) or os.path.isfile(os.path.join(ROOT, "product", "ux", "tokens.css"))
        if web and themed:
            if not os.environ.get("PLAYWRIGHT_SCENARIO") or not shutil.which("node"):
                print("note: no browser here (PLAYWRIGHT_SCENARIO); the theme was not looked at", flush=True)
            else:
                for url, cert in web:
                    browser_env = {**env, 'NODE_EXTRA_CA_CERTS': cert, 'FACTORY_THEME_LOCAL_TLS': url} if cert else env
                    code, _ = run(["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_theme.mjs"), url], browser_env)
                    if code != 0:
                        fail(f"{url} does not render in the app's theme (above)")
    finally:
        code = stop(env, launchers)
    if code != 0:
        fail(f"./stop.sh exited {code}")
    for _ in range(ATTEMPTS):
        left = [f"{n}={p}" for n, p in ports.items() if listening(p)]
        if not left:
            break
        time.sleep(0.5)
    if left:
        fail("still listening after ./stop.sh: " + ", ".join(left))
    shutil.rmtree(data, ignore_errors=True)
    print("PASS: app-starts")


if __name__ == "__main__":
    main()

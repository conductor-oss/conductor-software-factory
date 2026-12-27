#!/usr/bin/env python3
"""Shared by workers, standalone qa-run, and the installed browser and QA kits.

The kernel chooses the port. A lease covers the gap before exec for cooperating
callers. An unrelated process can still bind first, so check the actual listener.
"""

import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

APP_SECONDS = 120
INFRA_SECONDS = 300
ATTEMPTS = 3
COLLISION = re.compile(
    r"\bEADDRINUSE\b|address already in use|port (?:is already allocated|\d+ .*already in use)|failed to bind host port|bind:.*in use",
    re.I,
)
NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")


def command(args, seconds=2):
    try:
        return subprocess.run(
            args, capture_output=True, text=True, timeout=seconds, errors="replace"
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def birth(pid):
    return command(["ps", "-p", str(pid), "-o", "lstart="]) if pid > 1 else ""


def tagged(pid, token):
    if not token or pid <= 1:
        return False
    launch_marker = "CSF_LAUNCH_ID=" + token
    if sys.platform == "darwin":
        return launch_marker in command(["ps", "eww", "-p", str(pid), "-o", "command="]).split()
    try:
        return launch_marker.encode() in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return False


def listeners(port):
    import shutil

    if not shutil.which("lsof"):
        raise OSError("listener ownership requires lsof on PATH")
    # lsof can report both v4 and v6 owners. Never trust a port with mixed ownership.
    out = command(["lsof", "-nP", "-t", "-iTCP:" + str(int(port)), "-sTCP:LISTEN"])
    return {int(n) for n in out.split() if n.isdigit()}


def identity(token, group, pid, claim=False):
    # Puma rewrites argv and macOS ps can no longer see its environment.
    # Record the original process generation while the launch is supervised.
    if not token or not group or group <= 1 or pid <= 1:
        return False
    try:
        if os.getpgid(pid) != group:
            return False
    except OSError:
        return False
    stamp = birth(pid)
    if not stamp:
        return False
    key = f"pid-{pid}"
    with registry() as leases:
        if claim:
            leases[key] = [token, time.time() + 86400, stamp]
        record = leases.get(key)
        return bool(record and record[0] == token and record[2] == stamp)


def owner(port, token, group=0, claim=False):
    pids = listeners(port)
    if not pids:
        return "waiting"
    return "owned" if all(tagged(pid, token) or identity(token, group, pid, claim) for pid in pids) else "foreign"


def terminate(token, group=0, ports=()):
    # A background child may have changed groups. A recycled PID is never proof.
    if not token:
        return
    pids = set()
    if group > 1:
        for line in command(["ps", "-axo", "pid=,pgid="]).splitlines():
            pair = line.split()
            if len(pair) == 2 and pair[1] == str(group):
                pids.add(int(pair[0]))
    for port in ports:
        pids.update(listeners(port))
    pids = {pid for pid in pids if tagged(pid, token) or identity(token, group, pid)}
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            if tagged(pid, token) or identity(token, group, pid):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, sig)
        if pids and sig == signal.SIGTERM:
            time.sleep(0.25)


@contextlib.contextmanager
def registry():
    folder = Path("/tmp") / f"csf-ports-{os.getuid()}"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise PermissionError("unsafe port lease folder")
    with (folder / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = folder / "leases"
        leases = json.loads(path.read_text()) if path.exists() else {}
        yield leases
        tmp = folder / "next"
        tmp.write_text(json.dumps(leases))
        tmp.replace(path)


def release(token):
    with registry() as leases:
        for key in list(leases):
            if leases[key][0] == token:
                del leases[key]


def allocate(names, token, exclude=(), *, udp=False, ipv6=False, pairs=False):
    names = list(dict.fromkeys(names))
    if any(not NAME.fullmatch(name) or name in ("PATH", "HOME", "USER", "SHELL") for name in names):
        raise ValueError("ports must be environment variable names")
    result = {}
    with contextlib.ExitStack() as stack, registry() as leases:
        now = time.time()
        for key in list(leases):
            if leases[key][1] <= now and (not key.startswith("pid-") or birth(int(key[4:])) != leases[key][2]):
                del leases[key]
        avoid = set(map(str, exclude)) | set(leases)
        for name in names:
            candidates = (
                secrets.SystemRandom().sample(range(5554, 5682, 2), 64)
                if pairs
                else secrets.SystemRandom().sample(range(49152, 65536), 128)
            )
            for candidate in candidates:
                with contextlib.ExitStack() as trial:
                    try:
                        sock = trial.enter_context(
                            socket.socket(
                                socket.AF_INET6 if ipv6 else socket.AF_INET,
                                socket.SOCK_DGRAM if udp else socket.SOCK_STREAM,
                            )
                        )
                        sock.bind(("::1" if ipv6 else "127.0.0.1", candidate))
                        port = sock.getsockname()[1]
                        if not pairs and port < 49152:
                            continue
                        keys = [str(port)]
                        if pairs:
                            trial.enter_context(socket.socket()).bind(("127.0.0.1", port + 1))
                            keys.append(str(port + 1))
                        if avoid.intersection(keys):
                            continue
                    except OSError:
                        continue
                    stack.enter_context(trial.pop_all())
                    for key in keys:
                        leases[key] = [token, now + INFRA_SECONDS + 30]
                    result[name] = str(port)
                    avoid.update(keys)
                    break
            else:
                raise OSError("no available dynamic port")
    return result


def normalize(cfg, root):
    """Recover legacy numeric plans only where the endpoint has a unique role."""
    cfg = dict(cfg)
    services = dict(cfg.get("services") or {})
    url = cfg.get("url") or ""
    if not cfg.get("start") or cfg.get("targetUrl"):
        return cfg
    numbers = {}
    service_names = []
    for key in map(str, services.get("ports") or []):
        if key.isdecimal():
            numbers[key] = (
                "DEX_PORT" if re.search(r"\bdex\b", str(services.get("start"))) else "SERVICE_" + key + "_PORT"
            )
        service_names.append(numbers.get(key, key))
    primary = re.match(r"^https?://(?:localhost|127\.0\.0\.1|\[::1\]):(\d+)\b", url)
    names = [str(n) for n in cfg.get("ports") or [] if str(n) not in numbers and str(n) not in service_names]
    if primary:
        key = primary[1]
        if key in numbers:
            raise ValueError("app readiness points at its dependency")
        possible = [n for n in names if not n.isdigit()]
        env = Path(root) / ".env.example"
        if env.is_file():
            possible = re.findall(r"^([A-Z_]*PORT)=" + key + r"\b", env.read_text(), re.M) or possible
        if len(possible) > 1:
            raise ValueError("ambiguous fixed URL, use a named {PORT} in the launch plan")
        numbers[key] = possible[0] if possible else "PORT"
        names.append(numbers[key])
    names = [numbers.get(n, n) for n in names]
    if any(n.isdigit() for n in names):
        raise ValueError("ambiguous numeric port, name each app port in the launch plan")

    def replace(value):
        if isinstance(value, list):
            return [replace(v) for v in value]
        for key, name in numbers.items():
            # Preserve the container side of a Docker host:container publication.
            value = re.sub(
                r"(?<![\w.])" + key + r"(?![\w.])",
                lambda m: key if re.search(r"(?<![.\d])\d+:$", m.string[: m.start()]) else "{" + name + "}",
                value,
            )
        return value

    for section in (cfg, services):
        for field in ("start", "stop", "url"):
            if section.get(field):
                section[field] = replace(section[field])
    for name in re.findall(r"\{([A-Z_][A-Z0-9_]*)\}", cfg.get("url", "")):
        if name not in service_names:
            names.append(name)
    # A local identity provider with a static callback is per application. Keep a
    # different project for every copy if its own launcher already brings it up.
    launcher = Path(root) / "start.sh"
    if not launcher.exists():
        launcher = Path(root) / ".cc-cache/qa-base/start.sh"
    if (
        "DEX_PORT" in service_names
        and "DEX_PORT" in numbers.values()
        and service_names == ["DEX_PORT"]
        and "start.sh" in str(cfg["start"])
        and launcher.is_file()
        and str(services.get("start") or "").strip() in launcher.read_text()
    ):
        names.append("DEX_PORT")
        cfg["services"] = services = {}
    if services:
        services["ports"] = service_names
        cfg["services"] = services
    cfg["ports"] = list(dict.fromkeys(names))
    cfg["_mapped"] = numbers or cfg.get("_mapped", {})
    return cfg


def configure(root, cfg, ports):
    """Render host publications and OIDC URLs only in an isolated QA copy."""
    env = {}
    mapped = cfg.get("_mapped", {})
    if not mapped:
        return env
    root = Path(root)
    for file in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        path = root / file
        if not path.is_file() or path.is_symlink():
            continue
        text = path.read_text()
        for key, name in mapped.items():
            if name in ports:
                text = re.sub(
                    r"(?m)^(\s*-\s*[\"']?(?:127\.0\.0\.1:)?)" + key + r"(?=:\d+)",
                    lambda m: m[1] + str(ports[name]),
                    text,
                )
        dest = root / ".csf-compose.yaml"
        atomic(dest, text)
        env["COMPOSE_FILE"] = str(dest)
        dex = root / "dex/config.yaml"
        if "DEX_PORT" in ports and dex.is_file() and dex.resolve().is_relative_to(root.resolve()):
            text = dex.read_text()
            for key, name in mapped.items():
                if name in ports:
                    text = re.sub(
                        r"(https?://(?:localhost|127\.0\.0\.1):)" + key + r"\b",
                        lambda m: m[1] + str(ports[name]),
                        text,
                    )
            issuer = re.search(r"(?m)^issuer:\s*['\"]?(https?://[^'\")\s]+)", text)
            callback = re.search(r"(?m)^\s*-\s*['\"]?(https?://[^'\")\s]+/callback)", text)
            if issuer and callback:
                env.update(DEX_ISSUER=issuer[1], DEX_REDIRECT_URI=callback[1])
                atomic(root / ".csf-dex.yaml", text)
                atomic(dest, dest.read_text().replace("./dex/config.yaml:", "./.csf-dex.yaml:"))
        break
    return env


def atomic(path, text):
    path = Path(path)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(text)
    os.replace(f.name, path)


def decision(status, healthy, crashed, collision, expired, cancelled=False):
    if cancelled:
        return "cancel"
    if collision or status == "foreign":
        return "retry"
    if crashed:
        return "failed"
    if expired:
        return "retry"
    return "ready" if status == "owned" and healthy else "waiting"


def service_owned(port, token, project):
    if owner(port, token) == "owned":
        return True
    if not project:
        return False
    # Docker Desktop owns the host socket. Verify the exact publication via labels.
    rows = command(
        ["docker", "ps", "--filter", "label=com.docker.compose.project=" + project, "--format", "{{.Ports}}"]
    )
    if token and not rows:
        rows = command(["docker", "ps", "--filter", "label=csf.launch=" + token, "--format", "{{.Ports}}"])
    return bool(re.search(r":" + str(int(port)) + r"->", rows))


def start_dependencies(argv, home, env, ports, attempt):
    token, project = env["CSF_LAUNCH_ID"], env["COMPOSE_PROJECT_NAME"]
    if argv[:2] == ["docker", "run"]:
        argv = [*argv[:2], "--label", "csf.launch=" + token, *argv[2:]]
    start = time.monotonic()
    progress = start + 10
    with tempfile.TemporaryFile() as log:
        try:
            proc = subprocess.Popen(
                argv, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
            )
        except (ValueError, OSError) as exc:
            return str(exc), False
        while True:
            code = proc.poll()
            size = os.fstat(log.fileno()).st_size
            tail = os.pread(log.fileno(), 4096, max(0, size - 4096)).decode(errors="replace")
            elapsed = time.monotonic() - start
            if COLLISION.search(tail) or elapsed >= INFRA_SECONDS or code:
                retry = bool(COLLISION.search(tail)) or elapsed >= INFRA_SECONDS
                terminate(token, proc.pid, ports.values())
                return (
                    f"dependencies attempt {attempt} failed after {elapsed:.1f}s (exit {code}): {tail[-400:]}",
                    retry,
                )
            if code == 0 and all(
                service_owned(port, token, project) and connected(port) for port in ports.values()
            ):
                return "", False
            if time.monotonic() >= progress:
                print(
                    f"qa-run: dependencies attempt {attempt}, {elapsed:.0f}s, exit {code}, {size} bytes",
                    file=sys.stderr,
                    flush=True,
                )
                progress += 10
            time.sleep(0.5)


def connected(port):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=2):
            return True
    except OSError:
        return False


def cleanup(state):
    if state.get("token"):
        terminate(state["token"], state.get("group") or 0, state.get("ports", {}).values())
        release(state["token"])


def healthy(state, probe):
    port = urlsplit(state["url"]).port

    def verified():
        return owner(port, state["token"], state.get("group", 0)) == "owned" or bool(
            state.get("gateway") and service_owned(port, state["token"], state["gateway"])
        )

    return verified() and probe(state["url"]) and verified()


def gateway(root):
    import hashlib

    if (Path(root) / "scripts/auth-gateway.sh").exists():
        return "factory-" + hashlib.sha256((os.path.realpath(root) + "\n").encode()).hexdigest()[:16]
    return ""


def shared(home, path, cfg, services, project, probe):
    import shlex

    avoid = set(services.values())
    log_path = Path(path).with_suffix(".log")
    pending = Path(path + ".pending")
    if pending.exists():
        cleanup(json.loads(pending.read_text()))
        pending.unlink()
    for attempt in range(1, ATTEMPTS + 1):
        token = secrets.token_hex(16)
        ports = dict(services)
        ports.update(allocate([n for n in cfg["ports"] if n not in services], token, avoid))
        avoid.update(ports.values())

        def fill(text):
            return re.sub(r"\{(\w+)\}", lambda m: ports.get(m[1], m[0]), text)

        url = fill(cfg["url"])
        parsed = urlsplit(url)
        if parsed.hostname not in ("localhost", "127.0.0.1", "::1") or str(parsed.port) not in ports.values():
            release(token)
            return "", "managed readiness requires a loopback URL with a named application port"
        env = {k: v for k, v in os.environ.items() if k != "PORT"}
        env.update({k: fill(v) for k, v in cfg.get("env", {}).items()})
        env.update(ports, CSF_LAUNCH_ID=token, COMPOSE_PROJECT_NAME=project)
        env.update(configure(home, cfg, ports))
        state = dict(url=url, ports=ports, services=services, token=token, recipe=cfg, gateway=gateway(home))
        started = time.monotonic()
        progress = started + 10
        try:
            with log_path.open("wb") as log:
                proc = subprocess.Popen(
                    shlex.split(fill(cfg["start"])),
                    cwd=home,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    env=env,
                    start_new_session=True,
                )
            state["group"] = proc.pid
            atomic(path + ".pending", json.dumps(state))
            while True:
                with log_path.open("rb") as log:
                    size = os.fstat(log.fileno()).st_size
                    log.seek(max(0, size - 4096))
                    tail = log.read().decode(errors="replace")
                if not Path(path + ".pending").exists():
                    cleanup(state)
                    return "", "shared launch cancelled"
                status = owner(parsed.port, token, proc.pid, claim=True)
                if (
                    state["gateway"]
                    and status != "waiting"
                    and service_owned(parsed.port, token, state["gateway"])
                ):
                    status = "owned"
                answered = status == "owned" and healthy(state, probe)
                code = proc.poll()
                elapsed = time.monotonic() - started
                outcome = decision(
                    status, answered, code not in (None, 0), bool(COLLISION.search(tail)), elapsed >= APP_SECONDS
                )
                if outcome == "ready":
                    if not Path(path + ".pending").exists():
                        cleanup(state)
                        return "", "shared launch cancelled"
                    state["launcherExited"] = code == 0
                    atomic(path, json.dumps(state))
                    Path(path + ".pending").unlink(missing_ok=True)
                    return f"{parsed.scheme}://{parsed.netloc}", ""
                if outcome != "waiting":
                    reason = (
                        f"launcher exited with code {code}"
                        if outcome == "failed"
                        else (
                            "port collision"
                            if status == "foreign" or COLLISION.search(tail)
                            else "startup deadline"
                        )
                    )
                    problem = f"shared {reason} on {parsed.port}, attempt {attempt}: {tail[-400:]}"
                    break
                if time.monotonic() >= progress:
                    print(
                        f"qa-run: startup {attempt} port {parsed.port} {status}, {elapsed:.0f}s, {size} bytes",
                        file=sys.stderr,
                        flush=True,
                    )
                    progress += 10
                time.sleep(0.5)
        except (OSError, ValueError) as exc:
            cleanup(state)
            return "", str(exc)
        cleanup(state)
        Path(path + ".pending").unlink(missing_ok=True)
        if outcome == "failed":
            return "", problem
        print(problem, file=sys.stderr, flush=True)
    return "", problem


def infrastructure(label, start):
    """Bound only the listener start, leaving installation and jobs outside."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return start()
        except (TimeoutError, AddressConflict) as exc:
            print(f"{label} startup attempt {attempt}: {exc}", file=sys.stderr, flush=True)
            if attempt == ATTEMPTS:
                raise


class AddressConflict(OSError):
    pass


def startup_ticks(label, pid, log_path="", offset=0):
    started = time.monotonic()
    progress = started + 10
    original = birth(pid)
    while original and birth(pid) == original:
        now = time.monotonic()
        if now >= progress:
            print(f"{label}: waiting for PID {pid} ({now - started:.0f}s)", file=sys.stderr, flush=True)
            progress += 10
        conflict = False
        if log_path:
            with contextlib.suppress(OSError):
                with open(log_path, "rb") as fh:
                    fh.seek(max(offset, os.fstat(fh.fileno()).st_size - 4096))
                    conflict = bool(COLLISION.search(fh.read().decode(errors="replace")))
        if conflict or now - started >= INFRA_SECONDS:
            if birth(pid) == original:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGTERM)
            if conflict:
                raise AddressConflict(f"{label} bind failed")
            raise TimeoutError(f"{label} exceeded {INFRA_SECONDS}s")
        yield
        time.sleep(0.3)
    if log_path:
        with contextlib.suppress(FileNotFoundError):
            with open(log_path, "rb") as fh:
                fh.seek(max(offset, os.fstat(fh.fileno()).st_size - 4096))
                if COLLISION.search(fh.read().decode(errors="replace")):
                    raise AddressConflict(f"{label} bind failed")


def main():
    if len(sys.argv) < 2 or sys.argv[1] != "--json":
        import argparse

        cli = argparse.ArgumentParser()
        for flag in ("ipv6", "udp", "pairs"):
            cli.add_argument("--" + flag, action="store_true")
        cli.add_argument("names", nargs="*")
        args = cli.parse_args()
        values = allocate(
            args.names or ["PORT"], secrets.token_hex(16), udp=args.udp, ipv6=args.ipv6, pairs=args.pairs
        )
        print(json.dumps(values) if args.names else values["PORT"])
        return
    data = json.load(sys.stdin)
    op = data.pop("op")
    if op == "prepare":
        cfg = normalize(data["cfg"], data["root"])
        token = secrets.token_hex(16)
        ports = dict(data["services"])
        ports.update(
            allocate([n for n in cfg["ports"] if n not in ports], token, [*ports.values(), *data["avoid"]])
        )
        extra = configure(data["root"], cfg, ports) if data["isolated"] else {}
        result = dict(cfg=cfg, ports=ports, token=token, extra=extra, gateway=gateway(data["root"]))
    else:
        result = {
            "owner": owner,
            "service": service_owned,
            "release": release,
            "terminate": terminate,
            "decision": decision,
        }[op](**data)
    print(json.dumps(result))


if __name__ == "__main__":
    main()

"""Docker for agents, through the harness. An agent's OS sandbox refuses the Docker socket (Claude's and Codex's
alike), and opening the socket to the sandbox would give the agent root on Docker's VM, which mounts the host's
home: no sandbox at all. So an agent never touches the socket. It runs `docker ...` or `with-docker <command>`,
and the harness runs that command outside the sandbox, in the agent's own tree, with the environment the harness's
checks get, streaming its output back. It is the trust the harness already gives the tree: its check scripts run
outside the sandbox at every measurement.

Run R070 handed the same red to three agents in rounds 2 to 4: a Testcontainers test no agent could run
("permission denied while trying to connect to the docker API"), while the harness's own measurement ran it and
passed. Run R139 never ran its app against a real Conductor for the same reason, and QA run R099 could not
boot its image.

Outside a sandbox (a harness check) the same `docker` runs the real one directly, and a failing call keeps its
error: the check that printed "Docker unreachable" in R070 sent `docker info` to /dev/null twice while the
daemon answered `/info` in 5 ms, and nothing was left to say why. Now the measurement shows it under the check.

`with-network <command>` is the same relay for a command that needs the network: Antigravity's command sandbox has
none at all (DNS fails, measured 2026-12-01), so a dependency install there runs through the harness.

`ps` and `lsof` use the same way (``look``), only to see what runs and who has a port.

The shim, the requests and the answers live in the tree's `.cc-cache` (the one place the sandbox writes):
`.cc-cache/docker/<id>.json` the request, `<id>.out` its output as it runs, `<id>.exit` its exit code,
`<id>.cancel` the agent stopped waiting (its command was interrupted), and the harness stops the command.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from . import tool_shims

DIR_REL = os.path.join(".cc-cache", "docker")
NAMES = ("docker", "with-docker", "with-network", "require-tool")
# Set in an agent session's environment only (common/coding_agent.py), never in the harness's: there the shim asks.
ASK_ENV = "DOCKER_BY_HARNESS"
# The file a harness check's failing docker calls are written to (one per check run): shown under the check.
ERRORS_ENV = "CC_DOCKER_ERRORS"

SHIM = r'''#!/usr/bin/env python3
"""docker / with-docker in an agent's tree (workers/common/docker_relay.py).
In an agent's session: the harness runs the command outside the sandbox, in this tree, and its output streams here.
Elsewhere: the real docker runs, and a failing call keeps its error for the check that made it."""
import json, os, signal, subprocess, sys, time, uuid
here = os.path.dirname(os.path.realpath(__file__))
root = os.path.abspath(os.path.join(here, "..", ".."))
name = os.path.basename(sys.argv[0])
cmd = sys.argv[1:] if name != "docker" else ["docker", *sys.argv[1:]]
if not cmd:
    print(f"usage: {name} <command> [args...]  (runs it outside the sandbox, in this tree)", file=sys.stderr)
    sys.exit(2)


''' + tool_shims.LOOKUP + r'''
if os.environ.get("DOCKER_BY_HARNESS") == "1":
    folder = os.path.join(root, ".cc-cache", "docker")
    os.makedirs(folder, exist_ok=True)
    rid = uuid.uuid4().hex[:16]
    base = os.path.join(folder, rid)
    cwd = os.path.relpath(os.getcwd(), root)
    req = {"wrapper": name, "argv": cmd, "cwd": "." if cwd.startswith("..") else cwd, "env": dict(os.environ), "ts": time.time()}
    with open(base + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(req, fh)
    os.replace(base + ".tmp", base + ".json")

    def stop(signum, frame):
        open(base + ".cancel", "w").close()
        sys.exit(128 + signum)
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, stop)
    sent, waited = 0, 0
    while True:
        chunk = b""
        try:
            with open(base + ".out", "rb") as fh:
                fh.seek(sent)
                chunk = fh.read()
            if chunk:
                sent += len(chunk)
                sys.stdout.buffer.write(chunk)
                sys.stdout.flush()
        except OSError:
            pass
        if os.path.isfile(base + ".exit") and not chunk:
            with open(base + ".exit", encoding="utf-8") as fh:
                code = int((fh.read().strip() or "1"))
            for ext in (".json", ".claimed", ".out", ".exit", ".cancel"):
                try:
                    os.remove(base + ext)
                except OSError:
                    pass
            sys.exit(code)
        if not sent and not os.path.isfile(base + ".exit"):
            waited += 1
            if waited % 75 == 0:  # 15 s at 0.2 s a look
                print(f"{name}: waiting for the harness to start it ({waited // 5} s)", file=sys.stderr, flush=True)
        time.sleep(0.2)

if name == "require-tool":
    sys.exit(0 if len(cmd) == 1 and real_tool(cmd[0]) else 127)
if name in ("with-docker", "with-network"):
    os.execvp(cmd[0], cmd)
docker = real_tool("docker")
if not docker:
    print("docker: not installed on this machine", file=sys.stderr)
    sys.exit(127)
# The Docker daemon outlives its CLI. Mark only disposable runs of a
# managed launch. Compose and shared services retain their own lifetimes.
marker = os.environ.get("CONDUCTOR_LAUNCH_ID", "")
folder = os.environ.get("CSF_LAUNCH_DIRECTORY")
pos = 3 if cmd[1:3] == ["container", "run"] else 2 if cmd[1:2] == ["run"] else 0
if pos and folder and len(marker) == 32 and all(c in "0123456789abcdef" for c in marker):
    if "--rm" in cmd[pos:] or "--rm=true" in cmd[pos:]:
        lease = os.path.join(folder, marker)
        if not os.path.isfile(lease):
            sys.exit("Docker launch owner has ended")
        try:
            with open(lease + ".docker", "x"):
                pass
        except FileExistsError:
            pass
        cmd[pos:pos] = ["--label", "csf.check=" + marker]
if sys.stderr.isatty():
    os.execv(docker, cmd)
child = subprocess.Popen([docker, *cmd[1:]], stderr=subprocess.PIPE)
for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(s, lambda signum, frame: child.send_signal(signum))
kept = []
for line in iter(child.stderr.readline, b""):
    sys.stderr.buffer.write(line)
    sys.stderr.flush()
    kept = (kept + [line.decode("utf-8", "replace").rstrip()])[-20:]
code = child.wait()
if code != 0:
    log = os.environ.get("CC_DOCKER_ERRORS") or os.path.join(root, ".cc-cache", "docker", "errors.log")
    try:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"`docker {' '.join(cmd[1:])[:200]}` exited {code}" + (": " + " | ".join(kept) if kept else
                     " with nothing on stderr") + "\n")
    except OSError:
        pass
sys.exit(code)
'''


def install(worktree: str) -> list[str]:
    """Write ``docker`` and ``with-docker`` into the tree's tool bin (first on every session's and check's PATH)."""
    return tool_shims.install(worktree, NAMES, SHIM)


# ── the harness side: run what an agent asked for ───────────────────────────────────────────────────────────
_POOL = ThreadPoolExecutor(max_workers=max(2, (os.cpu_count() or 4) // 2), thread_name_prefix="docker-relay")
# What the session's sandbox put in its environment, which a command outside it must not carry: the sandbox's
# proxy, its temp dir, the backends' own settings and keys, and the ask itself (the command would ask again).
_DROP_PREFIXES = ("CLAUDE", "CODEX", "ANTHROPIC", "OPENAI", "GEMINI", "GOOGLE_API", "GOOGLE_GENAI", "GOOGLE_CLOUD",
                  "GOOGLE_APPLICATION", "ANTIGRAVITY", "SANDBOX", "__CF", "XPC_")
_DROP = {"PATH", "HOME", "TMPDIR", "PWD", "OLDPWD", "SHLVL", "_", ASK_ENV, "SSH_AUTH_SOCK"}


def _carried(asked: dict, base: dict) -> dict:
    """What the agent set for its command (``FOO=1 with-docker ...``): what differs from the harness's own."""
    out = {}
    for k, v in (asked or {}).items():
        k, v = str(k), str(v)
        if k in _DROP or k.upper().startswith(_DROP_PREFIXES) or k.lower().endswith("_proxy"):
            continue
        if base.get(k) != v:
            out[k] = v
    return out


def _read(*argv) -> str:
    return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, errors="replace").stdout


def look(work: str, name: str, args: list[str]) -> tuple[int, str, str]:
    """`ps` and `lsof` for an agent (agent_bin/ps), outside its sandbox: ``(exit code, output, note)``. The arguments
    only narrow what is shown and never reach the real command. Command lines are left out: they can hold a password."""
    root, pid, folders = os.path.realpath(work), "", {}
    for line in _read("lsof", "-nP", "-w", "-d", "cwd", "-Fpn").splitlines():
        if line[:1] == "p":
            pid = line[1:]
        elif line[:1] == "n":
            folders[pid] = line[1:]
    programs = {p: (parent, os.path.basename(path)) for p, parent, path in (
        line.split(None, 2) for line in _read("ps", "-axo", "pid=,ppid=,comm=").splitlines() if len(line.split(None, 2)) == 3)}

    def whose(p):
        folder = folders.get(p, "")
        return "this project" if folder == root or folder.startswith(root + os.sep) else "other"

    text = " ".join(args)
    asked = set(re.findall(r"\d+", " ".join(re.findall(r"(?:^|\s)-p\s*([\d,\s]+)", text))))
    if name == "ps":
        rows = [f"{p:>7} {parent:>7}  {whose(p):<12}  {program}" for p, (parent, program) in programs.items()
                if not asked or p in asked]
        return (0 if rows else 1), "\n".join(["    PID    PPID  BELONGS TO    NAME", *rows]) + "\n", (
            "ps: shows only names here, never command lines. A search for a script or a file name finds nothing.")
    ports, found, pid = set(re.findall(r":(\d+)", text)), {}, ""
    for line in _read("lsof", "-nP", "-w", "-iTCP", "-sTCP:LISTEN", "-Fpn").splitlines():
        if line[:1] == "p":
            pid = line[1:]
        elif line[:1] == "n":
            address = line[1:]
            if (not ports or address.rsplit(":", 1)[-1] in ports) and (not asked or pid in asked):
                found[pid, address] = None
    note = "lsof: shows only listening TCP ports here."
    if any(whose(p) == "other" for p, _ in found):
        note += " A program marked other does not belong to this project: leave it running."
    if any(re.match(r"-[a-hj-z]*t", a) for a in args):  # -t, -ti:4000: only the numbers
        out = list(dict.fromkeys(p for p, _ in found))
    else:
        out = [f"{p:>7}  {whose(p):<12}  {programs.get(p, ('', '?'))[1]:<20}  {address}" for p, address in found]
        out = ["    PID  BELONGS TO    NAME                  LISTENS ON", *out] if out else []
    return (0 if found else 1), "".join(line + "\n" for line in out), note


def _run(work: str, base: str, req: dict, readiness=None) -> None:
    from . import check_execution
    from .coding_agent import _tool_cache_env
    code = 1
    out_path = base + ".out"
    try:
        wrapper = req.get("wrapper")
        args = req.get("argv") or []
        if wrapper in ("ps", "lsof"):
            try:
                code, out, note = look(work, wrapper, [str(a) for a in args])
            except OSError as e:
                code, out, note = 127, "", f"{wrapper}: {e}"
            with open(out_path, "w", encoding="utf-8") as fh:
                json.dump({"out": out, "note": note}, fh)
            _finish(base, code)
            return
        if wrapper == "require-tool":
            if len(args) != 1 or not readiness:
                raise ValueError("require-tool needs a worker session and one executable name")
            readiness.require(args[0], base)
            _finish(base, 0)
            return
        # Client-only operations must work even on a machine without a daemon.
        if readiness and wrapper in ("docker", "with-docker"):
            readiness.require("docker", base, daemon=wrapper == "with-docker" or needs_daemon(args[1:]))
        env = check_execution.inherited_environment(_tool_cache_env(work))
        env.pop(ASK_ENV, None)
        env.update(_carried(req.get("env") or {}, env))
        from . import launch_guard
        env.pop(launch_guard.DIRECTORY, None)
        marker = str((req.get("env") or {}).get(check_execution.LAUNCH_MARKER) or "")
        if marker:  # the session's own: what the command leaves running is stopped when the session ends
            env[check_execution.LAUNCH_MARKER] = marker
            if readiness and readiness.marker == marker:
                env[launch_guard.DIRECTORY] = str(launch_guard.directory())
        root = os.path.realpath(work)
        cwd = os.path.realpath(os.path.join(root, str(req.get("cwd") or ".")))
        if cwd != root and not cwd.startswith(root + os.sep):
            cwd = root
        argv = [str(a) for a in req.get("argv") or []]
        if not argv:
            raise ValueError("no command")
        if readiness and wrapper == "with-network":
            readiness.authorize_build(cwd, argv, base)
        r = check_execution.execute(["/bin/sh", "-c", 'out=$1; shift; exec "$@" >>"$out" 2>&1', "sh", out_path, *argv],
                                    cwd=cwd, env=env, reap_escaped=False, capture_limit=4000,
                                    stop_if=lambda: "the agent stopped waiting" if os.path.isfile(base + ".cancel") else "")
        code = r.exit_code if r.exit_code is not None else 1
        if r.cancelled or r.limited:
            code = 130
    except Exception as e:  # noqa: BLE001 - the agent is told why instead of waiting forever
        with open(out_path, "a", encoding="utf-8") as fh:
            fh.write(f"with-docker: the harness could not run it: {e}\n")
    _finish(base, code)


def _finish(base, code):
    with open(base + ".exit.tmp", "w", encoding="utf-8") as fh:
        fh.write(str(code))
    os.replace(base + ".exit.tmp", base + ".exit")


def serve(work: str, readiness=None) -> int:
    """Start every command this tree's agents asked to run with Docker; how many were started. Called from an agent
    session's poll (common/feedback.serve), so it only reads a folder and hands the work to a pool. Teammates share
    a tree and each session polls it: a request is claimed by renaming it, so it runs once."""
    folder = os.path.join(work or "", DIR_REL)
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".json")]
    except OSError:
        return 0
    started = 0
    for n in names:
        base = os.path.join(folder, n[:-len(".json")])
        try:
            with open(base + ".json", encoding="utf-8") as fh:
                req = json.load(fh)
            if not isinstance(req, dict) or not isinstance(req.get("env", {}), dict):
                continue
            if readiness and req.get("env", {}).get("CONDUCTOR_LAUNCH_ID") != readiness.marker:
                continue
            os.replace(base + ".json", base + ".claimed")
        except (OSError, ValueError):
            continue
        _POOL.submit(_run, work, base, req, readiness)
        started += 1
    return started


# ── a harness check's failing docker calls ──────────────────────────────────────────────────────────────────
def errors_file(work: str) -> str:
    import uuid
    return os.path.join(work, DIR_REL, f"errors-{uuid.uuid4().hex[:12]}.log")


def take_errors(path: str) -> str:
    """The failing docker calls a check made (its ``ERRORS_ENV`` file), removed once read."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read().strip()
        os.remove(path)
    except OSError:
        return ""
    return text


def with_errors(output: str, errors: str) -> str:
    return f"{output.rstrip()}\n\ndocker calls that failed during this check:\n{errors}\n" if errors else output


# ── settling an agent's request about Docker ────────────────────────────────────────────────────────────────
ABOUT_DOCKER = re.compile(r"\b(docker|testcontainers?|container (daemon|runtime|engine))\b", re.I)
_HOST_LOCK = threading.Lock()


def host_status() -> tuple[bool, str]:
    """``(answers, detail)``: does Docker answer on this host, outside any sandbox? The server version, or the
    error ``docker info`` gave."""
    from . import check_execution
    with _HOST_LOCK:
        env = check_execution.inherited_environment()
        env.pop(ASK_ENV, None)
        home = os.path.expanduser("~")
        docker = check_execution.executable_for(["docker"], cwd=home, env=env)
        if not docker:
            return False, "docker is not installed on this machine"
        r = check_execution.execute([docker, "info", "--format", "{{.ServerVersion}}"], cwd=home,
                                    env=env, reap_escaped=False, capture_limit=2000)
        out = " ".join(((r.stdout or "") + " " + (r.stderr or "")).split())
        if r.exit_code == 0 and out:
            return True, f"server {out.split()[0]}"
        return False, f"`docker info` exited {r.exit_code}: {out[-400:] or 'no output'}"


ANSWER = ("Docker works on this machine ({detail}). Your sandbox cannot open its socket, and never will: run what "
          "needs Docker with `with-docker <command>` (a test that uses Testcontainers, `docker compose up`, a "
          "script) or plain `docker ...`. The harness runs it outside the sandbox, in your tree, and its output "
          "and exit code come back to you.")


def needs_daemon(args):
    """Check engine readiness before dispatch, without replaying a command after a partial failure."""
    if not args or "--help" in args or "-h" in args:
        return False
    if args[0] in {"--version", "-v", "help", "context", "completion", "manifest", "login", "logout"}:
        return False
    if args[0] in {"compose", "buildx"}:
        # Skip option values such as the file name in compose -f <file> config.
        values = {"-f", "--file", "-p", "--project-name", "--profile", "--env-file", "--project-directory",
                  "--parallel", "--progress", "--ansi", "--builder"}
        options = iter(args[1:])
        for word in options:
            if word in values:
                next(options, None)
            elif not word.startswith("-"):
                return word not in {"config", "convert", "version", "help", "completion"}
        return False
    return True

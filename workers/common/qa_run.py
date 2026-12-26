#!/usr/bin/env python3
"""qa-run [--shared | --tree] [--label NAME] [--seconds N] [--result FILE] -- <command ...>

Run ONE QA test the only way a QA test is ever run (workers/common/qa.py): in a fresh copy of the snapshot
of the code under test, with the tree's `.cc/qa` folder put into it. The same file is the harness's runner
(`swarm/qa.py` starts it through `check_execution`) and, installed as `.cc-cache/bin/qa-run`, the tester's:
there is one way to run a test, so a tester's result and the harness's cannot differ by where they ran.

Why a copy: testers share one working tree, a shell can write anywhere in it, and nothing is reverted. A test
that started the app from that tree would be testing whatever a teammate last left there. In the copy the app
has its own state and its own ports, a restart inside the test keeps that state (which is what a durability
test needs), and a kill or a fault touches nobody else.

Against a deployed target (`targetUrl` in `.cc/qa/app.json`) there is no code to copy: the test runs in an
empty folder holding `.cc/qa`, and the kit hands it the URL.

`--tree`: the test runs in a fresh copy of the WORKING TREE as it is now, not of the snapshot: how a build run
that fixes what QA found proves a fix.

`--shared`: the test runs against the ONE instance of the app this run keeps up for every test that only reads
and navigates. It waits for no start-up and for nobody's turn; it cannot kill, restart or fault that instance.

What the test leaves behind is collected under `.cc-cache/qa-out/<label>/`: `evidence/` (screenshots and
other files it wrote to `$QA_EVIDENCE`), `signals.jsonl` (what the kit saw: errors in logs, memory and open
files, ports left bound), `baselines-new/` (visual baselines recorded because none existed), `perf.json`
(a load test's numbers) and `coverage/`. The copy itself is removed. Exit code: the command's.

Standard library only: it runs inside an agent's sandbox as well as under the harness.
"""
import fcntl
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid

BASE_REL = os.path.join(".cc-cache", "qa-base")
NOT_RUN = 69  # this test tested nothing (the kit uses the same code; qa.NOT_RUN_CODES)
RUNS_REL = os.path.join(".cc-cache", "qa-runs")
OUT_REL = os.path.join(".cc-cache", "qa-out")
QA_REL = os.path.join(".cc", "qa")
# Not part of a test's input: last run's evidence and report.
LEAVE_OUT = ("evidence", "report.md", "report.json")
TRIAL_SECONDS = 30  # how long a load or soak script runs when a tester tries it; the harness passes the real length


def root_dir() -> str:
    given = os.environ.get("QA_ROOT")
    if given:
        return os.path.abspath(given)
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, "..", ".."))


def remove_tree(path: str) -> None:
    """Delete a copy, read-only tool caches included (a Go module cache is read-only by design)."""
    if not os.path.lexists(path):
        return
    shutil.rmtree(path, ignore_errors=True)
    if not os.path.lexists(path):
        return
    for base, dirs, _files in os.walk(path):
        for name in dirs:
            try:
                os.chmod(os.path.join(base, name), stat.S_IRWXU)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


# Folders an agent's sandbox will not let anything write, wherever they are: version control and the agent CLIs'
# own settings. The snapshot holds no `.git` (run R256: every tester's copy failed on `.git/config`, "Operation
# not permitted", before any test ran); the others are a repository's own files for tools, never for the app.
PROTECTED = (".git", ".claude", ".codex", ".gemini")


def copy_tree(src: str, dst: str) -> None:
    """A copy of the snapshot, dependencies included: copy-on-write where the file system can. A file under
    one of the ``PROTECTED`` folders that cannot be written is left out and named; anything else that cannot
    be copied fails the run, by its path."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    # File times are kept (-p): an app whose start rebuilds when a source is newer than its build (a jar, a bundle) saw
    # every copied source as new and rebuilt it for every test and for the shared instance: Maven for 2.5 minutes before
    # QA run R089's shared instance answered, while its testers had cut the wait at 120 s (2026-12-04).
    argv = (["cp", "-c", "-p", "-R", src, dst] if platform.system() == "Darwin"
            else ["cp", "-R", "-p", "--reflink=auto", src, dst])
    if subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True).returncode == 0:
        return
    remove_tree(dst)
    try:
        shutil.copytree(src, dst, symlinks=True)
    except shutil.Error as e:
        failed = [(str(a), str(why)) for a, _b, why in e.args[0]]
        real = [(a, why) for a, why in failed if not set(os.path.relpath(a, src).split(os.sep)) & set(PROTECTED)]
        if real:
            raise OSError("the snapshot could not be copied: " + "; ".join(f"{a}: {why}" for a, why in real[:5])) from e
        print(f"qa-run: {len(failed)} file(s) under {', '.join(PROTECTED)} were not copied (the sandbox protects "
              "them); the app does not read them", file=sys.stderr)


def copy_working_tree(root: str, dst: str) -> None:
    """A copy of the working tree as it is now (``--tree``), without the harness's cache and the folders a sandbox
    protects. A build run that fixes what QA found proves a fix against the code it has just changed; the snapshot
    is the code as QA tested it."""
    os.makedirs(dst, exist_ok=True)
    skip = set(PROTECTED) | {".cc-cache", ".cc-worktrees"}
    for name in sorted(os.listdir(root)):
        if name in skip:
            continue
        src, to = os.path.join(root, name), os.path.join(dst, name)
        argv = ["cp", "-c", "-R", src, to] if platform.system() == "Darwin" else ["cp", "-R", "--reflink=auto", src, to]
        if subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True).returncode != 0:
            remove_tree(to)
            if os.path.isdir(src) and not os.path.islink(src):
                shutil.copytree(src, to, symlinks=True)
            else:
                shutil.copy2(src, to, follow_symlinks=False)


LEDGER_REL = os.path.join(".cc-cache", "qa-ledger.jsonl")


def charter_of(command: list) -> str:
    """The charter whose test a command runs: the folder under `.cc/qa/tests/` its script is in ("" for none)."""
    marker = QA_REL.replace(os.sep, "/") + "/tests/"
    for arg in command:
        text = str(arg).replace(os.sep, "/")
        if marker in text:
            return text.split(marker, 1)[1].split("/", 1)[0]
    return ""


def script_of(command: list) -> str:
    """The test script a command runs, as its path inside the charter's folder ("" for none)."""
    marker = QA_REL.replace(os.sep, "/") + "/tests/"
    for arg in command:
        text = str(arg).replace(os.sep, "/")
        if marker in text and "/" in text.split(marker, 1)[1]:
            return text.split(marker, 1)[1].split("/", 1)[1]
    return ""


def tests_hash(root: str, charter: str, script: str = "") -> str:
    """What ONE test is, as a hash: its script, and the charter's shared helpers (files whose name starts with
    `_`). A run counts for a test only while these are what they were when it ran. Hashing the whole folder made
    every finding of a charter look changed each time its tester wrote another test: ten findings were checked 37
    times (QA run R285). With no script named, every file of the folder."""
    folder = os.path.join(root, QA_REL, "tests", charter)
    digest = hashlib.sha256()
    for base, _dirs, files in sorted(os.walk(folder)):
        for name in sorted(files):
            if name in ("tests.json", "checks.json") or name.startswith("."):
                continue  # the list of tests and the harness's verdicts on them are not the tests
            path = os.path.join(base, name)
            rel = os.path.relpath(path, folder).replace(os.sep, "/")
            if script and rel != script and not name.startswith("_"):
                continue
            digest.update(rel.encode())
            try:
                with open(path, "rb") as fh:
                    digest.update(fh.read())
            except OSError:
                continue
    return digest.hexdigest()[:16]


OUTPUT_LINES_KEPT = 400   # the end of a run's output, kept in its out folder (output.txt)


def record(root: str, command: list, code: int, *, seconds: float, shared: bool, label: str, sha: str, out: str = "") -> None:
    """Every run of a test through this runner is written down, whoever started it: the tester's and the
    challenger's runs are evidence the harness need not produce again. The harness used to run every test five
    more times at the end of a round whatever its tester and challenger had already run: 87 runs, ten minutes of
    a 35-minute run (QA run R112)."""
    charter = charter_of(command)
    if not charter:
        return
    line = json.dumps({"charter": charter, "command": " ".join(map(str, command)), "sha": sha, "exitCode": code,
                       "seconds": round(seconds, 1), "shared": bool(shared), "label": label, "ts": round(time.time(), 1),
                       "out": out,
                       # "harness" for the harness's own runs (outside any agent's sandbox), else an agent's
                       "by": os.environ.get("QA_RUN_BY") or "agent"})
    try:
        with open(os.path.join(root, LEDGER_REL), "a", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            fh.write(line + "\n")
    except OSError:
        pass


def overlay(root: str, dst: str) -> None:
    """Put the tree's `.cc/qa` (tests, baselines, how to start the app) into the copy."""
    src, target = os.path.join(root, QA_REL), os.path.join(dst, QA_REL)
    remove_tree(target)
    if os.path.isdir(src):
        shutil.copytree(src, target, symlinks=True, ignore=shutil.ignore_patterns(*LEAVE_OUT))
    else:
        os.makedirs(target, exist_ok=True)


def collect(dst: str, out: str) -> None:
    for rel, name in ((os.path.join(QA_REL, "evidence"), "evidence"), (os.path.join(QA_REL, "baselines-new"), "baselines-new"),
                      (os.path.join(".cc-cache", "qa-coverage"), "coverage")):
        src = os.path.join(dst, rel)
        if os.path.isdir(src) and os.listdir(src) and os.path.realpath(src) == os.path.join(os.path.realpath(dst), rel):
            shutil.copytree(src, os.path.join(out, name), dirs_exist_ok=True,
                            ignore=lambda folder, names: [n for n in names if os.path.islink(os.path.join(folder, n))])
    for rel, name in ((os.path.join(".cc-cache", "qa-signals.jsonl"), "signals.jsonl"),
                      (os.path.join(".cc-cache", "qa-perf.json"), "perf.json")):
        src = os.path.join(dst, rel)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(out, name))


def app_config(root: str) -> dict:
    try:
        with open(os.path.join(root, QA_REL, "app.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def project_name(dst: str) -> str:
    """The compose project of one copy: its containers, networks and volumes are its own, whatever name the
    compose file gives (the variable outranks the file's ``name:``). Every copy of QA run R007's app was
    project ``harness``: the copies stopped each other's database and wrote into the volume the developer's own
    stack uses."""
    return "qa-" + "".join(c if c.isalnum() else "-" for c in os.path.basename(dst).lower())


def uses_compose(config: dict) -> bool:
    text = " ".join(str(config.get(k) or "") for k in ("start", "stop")) + " " + " ".join(map(str, config.get("prepare") or []))
    return "compose" in text and shutil.which("docker") is not None


def compose_down(project: str) -> None:
    """Remove one compose project. Its volumes go with it only when the project is a copy's own (``qa-…``)."""
    own = ["-v"] if project.startswith("qa-") else []
    subprocess.run(["docker", "compose", "-p", project, "down", *own, "--remove-orphans"], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def sweep(root: str) -> list:
    """Remove what earlier runs left behind when they were cut off before their own clean-up (a session stopped
    at its spend cap, a killed worker): the compose stacks started from this tree's copies, and the copies. Call
    it only when no test of this tree is running: at a round's end, or holding an exclusive app's turn. QA run
    R007 ended with a database and a second Conductor still up on fixed host ports, started from a copy
    three minutes before the run ended."""
    runs = os.path.join(root, RUNS_REL)
    removed = []
    if shutil.which("docker") and os.path.isdir(runs) and os.listdir(runs):
        listed = subprocess.run(["docker", "ps", "-a", "--filter", "label=com.docker.compose.project", "--format",
                                 '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.working_dir"}}'],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True)
        inside = os.path.realpath(runs) + os.sep
        for line in sorted(set(listed.stdout.splitlines())):
            project, _, folder = line.partition("\t")
            if project and (os.path.realpath(folder) + os.sep).startswith(inside):
                compose_down(project)
                removed.append(project)
    if os.path.isdir(runs):
        for name in os.listdir(runs):
            remove_tree(os.path.join(runs, name))
    return removed


SERVICES_REL = os.path.join(".cc-cache", "qa-services")
# The services' start command is asked for again only this long after it last succeeded: often enough that a
# service that died comes back, without every test waiting its turn for a command that has nothing to do.
SERVICES_FRESH_S = 30


def _listening(port: int) -> bool:
    import socket
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _code(root: str, dst: str) -> None:
    """The code the run's services and shared instance start from: the snapshot, or the working tree where there
    is none (a build run's tree)."""
    base = os.path.join(root, BASE_REL)
    copy_tree(base, dst) if os.path.isdir(base) else copy_working_tree(root, dst)


def services(config: dict) -> dict:
    """What the app needs running that is slow to start or can exist only once on this machine (a compose stack,
    a database), as ``.cc/qa/app.json`` names it: ``{"start", "stop"}``, or ``{}``."""
    named = config.get("services")
    return named if isinstance(named, dict) and str(named.get("start") or "").strip() else {}


SERVICE_PORTS_FILE = os.path.join(".cc-cache", "qa-service-ports.json")
PORT_PLACEHOLDER = re.compile(r"\{([A-Z][A-Z0-9_]*PORT)\}")   # `{DB_PORT}` in a services or app command


def service_ports(root: str, config: dict) -> dict:
    """``{NAME: port}`` for each host port the services publish (``services.ports``): free ports picked once for the
    run and kept in its tree, so every test, the shared instance and the stop see the same ones."""
    import socket
    named = services(config)
    names = [str(n) for n in (named.get("ports") or []) if str(n).strip()]
    # A port the commands use but the plan did not declare is picked too: pantry's plan wrote `{DB_PORT}` in its
    # services' start and never listed it, so the placeholder reached Docker as written and every harness run of
    # QA runs R280 and R149 was UNRUNNABLE (2026-12-03).
    used = " ".join(str(x or "") for x in (named.get("start"), named.get("stop"), config.get("start"), config.get("stop")))
    names += [n for n in dict.fromkeys(PORT_PLACEHOLDER.findall(used)) if n not in names]
    if not names:
        return {}
    path = os.path.join(root, SERVICE_PORTS_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            kept = json.load(fh)
    except (OSError, ValueError):
        kept = {}
    out = {n: str(kept[n]) for n in names if str(kept.get(n) or "").isdigit()}
    for n in names:
        if n not in out:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                out[n] = str(sock.getsockname()[1])
    if out != kept:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(out, fh)
    return out


def fill_ports(text: str, ports: dict) -> str:
    """``{NAME}`` in a command written as the app's ports are (common/qa_kit.mjs ``_fill``)."""
    return re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: str(ports.get(m.group(1), m.group(0))), str(text or ""))


def services_project(root: str) -> str:
    return "qa-svc-" + hashlib.sha1(os.path.realpath(root).encode()).hexdigest()[:10]


def start_services(root: str, config: dict) -> str:
    """Make sure the run's services are up; "" or why they are not. They start ONCE for the run, from a copy of
    the code of their own, and every test shares them: each test then starts only the app's own processes. One
    test of QA run R078 started a database and a workflow server, migrated, loaded data and tore it all down
    again: 80 seconds a run, one run at a time, 16 runs in the 21 minutes four testers worked. Their start
    command is safe to repeat (it is run before every test, under a lock: a service that died comes back)."""
    named = services(config)
    if not named:
        return ""
    home = os.path.join(root, SERVICES_REL)
    os.makedirs(os.path.join(root, ".cc-cache"), exist_ok=True)
    stamp = os.path.join(root, ".cc-cache", "qa-services.stamp")
    ports = service_ports(root, config)

    def fresh() -> bool:
        """Up already: started once (the stamp), and every port the services publish still answers. Only a service that
        died is started again. A 30-second stamp made every test past it run the whole start again (compose, migrate,
        seed) under one lock, a tester after another (QA run R165, 2026-12-04)."""
        if not os.path.isfile(stamp):
            return False
        if not ports:
            return time.time() - os.path.getmtime(stamp) < SERVICES_FRESH_S
        return all(_listening(int(p)) for p in ports.values())
    if fresh():
        return ""
    with open(os.path.join(root, ".cc-cache", "qa-services.lock"), "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if fresh():  # another test asked while this one waited for the lock
            return ""
        try:
            if not os.path.isdir(home):
                _code(root, home)
            first = os.path.join(root, ".cc-cache", "qa-services.started")
            if named.get("stop") and not os.path.isfile(first):
                # The run's first start begins clean: what an earlier run left (a container with a fixed name, which
                # `docker start NAME || docker run ...` starts again with ITS ports) is removed first. Pantry's database
                # container kept an earlier run's port, the migration was refused on this run's, and every harness run
                # of QA runs R280 and R149 was UNRUNNABLE (2026-12-03).
                subprocess.run(shlex.split(fill_ports(named["stop"], ports)), cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True,
                               env={**os.environ, **ports, "COMPOSE_PROJECT_NAME": services_project(root)})
            with open(first, "w", encoding="utf-8") as fh:
                fh.write(str(time.time()))
            r = subprocess.run(shlex.split(fill_ports(named["start"], ports)), cwd=home, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True,
                               env={**os.environ, **ports, "COMPOSE_PROJECT_NAME": services_project(root)})
        except (OSError, ValueError) as e:
            return f"the services could not be started (`{named['start']}`): {e}"
        if r.returncode == 0:  # marked while the lock is held: the test waiting for it sees it and starts nothing
            with open(stamp, "w", encoding="utf-8") as fh:
                fh.write(str(time.time()))
            return ""
    tail = " ".join(((r.stdout or "") + (r.stderr or "")).split())[-400:]
    return f"the services did not start (`{fill_ports(named['start'], ports)}` exited {r.returncode}): {tail}"


SHARED_FILE = os.path.join(".cc-cache", "qa-shared.json")
# A tester asks the harness for the shared instance here; the harness starts it outside the tester's sandbox.
SHARED_REQUEST = os.path.join(".cc-cache", "qa-shared.request")


ASK_HARNESS_ENV = "QA_SHARED_BY_HARNESS"  # set in an agent session's environment (common/coding_agent.py)


def by_harness() -> bool:
    """Whether this runner was started by the harness (outside any agent sandbox), not by a tester."""
    return os.environ.get("QA_RUN_BY") == "harness"


def asks_harness() -> bool:
    """Whether this runner is in an agent's session, whose sandbox the app may not run in: it asks the harness for
    the shared instance. A person, or a test of the kit, starts it as before."""
    return not by_harness() and os.environ.get(ASK_HARNESS_ENV) == "1"
READY_ATTEMPTS = 240  # x 0.5 s, as the kit waits for an app of its own


def _java_tmpdir(options: str, folder: str) -> str:
    """JAVA_TOOL_OPTIONS with java.io.tmpdir set to `folder` (common/coding_agent.java_tmpdir; the runner runs in a
    tester's sandbox with no package of the harness to import)."""
    kept = [o for o in options.split() if not o.startswith("-Djava.io.tmpdir=")]
    return " ".join([*kept, f"-Djava.io.tmpdir={folder}"])


def _alive(group: int) -> bool:
    """The process group exists. Inside an agent's sandbox, signalling a process the harness started outside it is
    refused (EPERM): the group exists, and only "no such process" means it is gone. Read as gone, every tester's
    `qa-run --shared` waited forever for a shared instance that was up and answering, and testers learned that the
    runner "hangs" (QA runs R089, R173 and earlier; 2026-12-04)."""
    try:
        os.killpg(group, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _answers(url: str) -> bool:
    """The shared instance this run started on this machine answers. A certificate it signed itself is trusted:
    nothing else on this machine could have signed it. An app with a self-signed one never answered, and every
    `--shared` test was refused (QA run R239). Any other certificate error is still refused."""
    import ssl
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit

    def get(context) -> bool:
        with urllib.request.urlopen(url, context=context):  # noqa: S310 - the app this run started, on this machine
            return True
    try:
        try:
            return get(None)
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", None)
            self_signed = isinstance(reason, ssl.SSLCertVerificationError) and reason.verify_code in (18, 19)
            if not (self_signed and (urlsplit(url).hostname or "") in ("127.0.0.1", "localhost", "::1")):
                raise
            return get(ssl._create_unverified_context())
    except urllib.error.HTTPError as e:
        return e.code < 500
    except (OSError, ValueError):
        return False


def _origin(url: str) -> str:
    """What a test is handed as the app's address, as the kit hands it for an instance of the test's own: scheme,
    host and port, without the path the readiness check asks for."""
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def readiness(code, answered: bool, last: bool) -> str:
    # Mirrors readiness.mjs. This runner also runs standalone inside the sandbox.
    if code not in (None, 0):
        return "failed"
    return "ready" if answered else "exhausted" if last else "waiting"


def shared_app(root: str, config: dict) -> tuple:
    """``(url, problem)``: ONE instance of the app, started once for the run, that every test which only reads and
    navigates runs against (``qa-run --shared``). Such a test waits for no start-up and for nobody's turn: starting
    the app for each test cost 20 to 35 seconds a test, one test at a time, when the app can only be tested one
    at a time (QA run R126). A test that kills, restarts, faults or needs a clean state still gets an instance
    of its own."""
    import socket
    command = str(config.get("start") or "").strip()
    template = str(config.get("url") or "").strip()
    if not command or not template:
        return "", "the app has no start command or URL to share an instance of"
    home, state_path = os.path.join(root, SERVICES_REL), os.path.join(root, SHARED_FILE)

    def running() -> dict:
        try:
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            return {}
        # A successful launcher can put the service in its own process group.
        group = int(state.get("group") or 0)
        owned = state.get("launcherExited") or (group > 1 and _alive(group))
        return state if state.get("url") and owned and _answers(state["url"]) else {}
    # An instance that answers needs nothing started and no lock: a hundred harness runs of shared tests each
    # took the services' lock for a `compose up` that had nothing to do (8 measuring minutes for 20 tests).
    state = running()
    if state:
        return _origin(state["url"]), ""
    if asks_harness():
        # A tester's runner never starts the shared instance itself: in the tester's sandbox the app may not run at
        # all. The CRM's API died at start-up with an empty log whenever a tester started it, and the browser and
        # visual suites of QA runs R241 and R307 tested nothing, while the same tests run by the harness
        # passed and failed as they should. The harness starts it (common/qa_live.serve_shared) and the test waits.
        with open(os.path.join(root, SHARED_REQUEST), "w", encoding="utf-8") as fh:
            fh.write(str(time.time()))
        waited = 0
        while not state:
            time.sleep(1)
            waited += 1
            state = running()
            problem_path = os.path.join(root, SHARED_REQUEST + ".problem")
            if not state and os.path.isfile(problem_path):
                with open(problem_path, encoding="utf-8") as fh:
                    return "", fh.read().strip()
            if waited % 15 == 0 and not state:
                print(f"qa-run: the harness is starting the shared instance ({waited} s)", file=sys.stderr, flush=True)
        return _origin(state["url"]), ""
    problem = start_services(root, config)
    if problem:
        return "", problem
    with open(os.path.join(root, ".cc-cache", "qa-shared.lock"), "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        state = running()
        if state:
            return _origin(state["url"]), ""
        try:
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            state = {}
        if state.get("group"):
            stop_group(int(state["group"]))
        if not os.path.isdir(home):
            _code(root, home)
        ports = dict(service_ports(root, config))  # the services' ports first: the app's start names them too
        for name in config.get("ports") or []:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                ports[str(name)] = str(sock.getsockname()[1])
        url = template
        for name, value in ports.items():
            url = url.replace("{" + name + "}", value)
            # The command's `{PORT}` too (common/qa_kit.mjs `_fill`, QA run R117): one port for the URL and the app.
            command = command.replace("{" + name + "}", value)
        log_path = os.path.join(root, ".cc-cache", "qa-shared.log")
        try:
            with open(log_path, "w", encoding="utf-8") as log:
                child = subprocess.Popen(shlex.split(command), cwd=home, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                         start_new_session=True,
                                         env={**os.environ, **ports, "COMPOSE_PROJECT_NAME": services_project(root)})
        except (OSError, ValueError) as e:
            return "", f"the shared instance could not be started (`{command}`): {e}"
        for attempt in range(1, READY_ATTEMPTS + 1):
            answered = child.poll() in (None, 0) and _answers(url)
            outcome = readiness(child.poll(), answered, attempt == READY_ATTEMPTS)
            if outcome in ("failed", "exhausted"):
                break
            if outcome == "ready":
                with open(state_path, "w", encoding="utf-8") as fh:
                    json.dump({"url": url, "group": child.pid if _alive(child.pid) else 0,
                               "launcherExited": child.returncode == 0, "ports": ports}, fh)
                return _origin(url), ""
            if attempt % 20 == 0:
                print(f"qa-run: waiting for the shared instance at {url}: attempt {attempt} of {READY_ATTEMPTS}",
                      file=sys.stderr, flush=True)
            time.sleep(0.5)
        stop_group(child.pid)
        try:
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                tail = " ".join(fh.read().split())[-400:]
        except OSError:
            tail = ""
        if outcome == "failed":
            return "", f"the shared launcher exited with code {child.returncode} before {url} answered: {tail}"
        return "", f"the shared instance never answered at {url}: {tail}"


def stop_group(group: int) -> None:
    for number in (signal.SIGTERM, signal.SIGKILL):
        if group <= 1 or not _alive(group):
            return
        try:
            os.killpg(group, number)
        except OSError:
            return
        time.sleep(1)


def stop_under(folder: str) -> int:
    """End every process that runs from a folder: its working directory is in it, or its command names a file in
    it. The shared instance is started from the services' copy of the code, and whatever of it outlives its
    process group is found this way: a web server of QA run R249's shared instance was still serving twenty
    minutes after the run was stopped and its group ended."""
    inside = os.path.realpath(folder) + os.sep
    found = set()
    listed = subprocess.run(["ps", "-axo", "pid=,command="], stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    for line in listed.splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit() and (inside in command or folder + os.sep in command):
            found.add(int(pid))
    if shutil.which("lsof"):
        cwds = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fpn"], stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
        pid = 0
        for line in cwds.splitlines():
            if line.startswith("p") and line[1:].isdigit():
                pid = int(line[1:])
            elif line.startswith("n") and pid and (os.path.realpath(line[1:]) + os.sep).startswith(inside):
                found.add(pid)
    found.discard(os.getpid())
    found.discard(os.getppid())
    for number in (signal.SIGTERM, signal.SIGKILL):
        alive = set()
        for pid in found:
            try:
                os.kill(pid, number)
                alive.add(pid)
            except OSError:
                continue
        if not alive:
            break
        time.sleep(1)
    return len(found)


def stop_services(root: str) -> list:
    """Stop the run's services and remove what they held (their compose project with its volumes, their copy of
    the code). Called when the run ends, however it ends."""
    home = os.path.join(root, SERVICES_REL)
    try:
        os.remove(os.path.join(root, ".cc-cache", "qa-services.stamp"))
    except OSError:
        pass
    if not os.path.isdir(home):
        return []
    try:  # the shared instance first: it runs against the services
        with open(os.path.join(root, SHARED_FILE), encoding="utf-8") as fh:
            stop_group(int(json.load(fh).get("group") or 0))
        os.remove(os.path.join(root, SHARED_FILE))
    except (OSError, ValueError):
        pass
    config = app_config(root)
    named, project, ports = services(config), services_project(root), service_ports(root, config)
    env = {**os.environ, **ports, "COMPOSE_PROJECT_NAME": project}
    if str(named.get("stop") or "").strip():
        try:
            subprocess.run(shlex.split(fill_ports(named["stop"], ports)), cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, env=env)
        except (OSError, ValueError):
            pass
    if shutil.which("docker"):
        compose_down(project)
    stop_under(home)
    remove_tree(home)
    return [project]


def stop_apps(dst: str) -> None:
    """End the process groups the kit started in this copy and that are still alive: the test was cut off before
    its own teardown (the kit starts an app in a group of its own, so stopping the test does not reach it)."""
    try:
        with open(os.path.join(dst, ".cc-cache", "qa-app-groups"), encoding="utf-8") as fh:
            groups = {int(line) for line in fh.read().split() if line.isdigit() and int(line) > 1}
    except OSError:
        return
    for number in (signal.SIGTERM, signal.SIGKILL):
        alive = set()
        for group in groups:
            try:
                os.killpg(group, number)
                alive.add(group)
            except OSError:
                continue
        if not alive:
            return
        groups = alive
        time.sleep(1)


def source_only(config: dict) -> bool:
    """A library or CLI with no server uses the snapshot even if a tester requested a shared instance."""
    return config.get("kind") in ("library", "cli", "source") and not any(config.get(k) for k in ("start", "url", "targetUrl"))


def run(root: str, command: list, *, label: str = "", seconds: int = 0, result: str = "", shared: bool = False,
        tree: bool = False) -> int:
    config = app_config(root)
    target = str(config.get("targetUrl") or "").strip()
    deployed = bool(target)        # a deployed target has no code here; the shared instance (below) does
    shared = shared and not tree and not source_only(config)   # a fix is proven against the code as it is now, never against an instance started earlier
    if shared and not target:
        # The test reads the run's shared instance: to the test it is an app that is already running at a URL.
        target, problem = shared_app(root, app_config(root))
        if problem:
            print(f"qa-run: {problem}", file=sys.stderr)
            return NOT_RUN
    base = os.path.join(root, BASE_REL)
    if not target and not tree and not os.path.isdir(base):
        print(f"qa-run: no snapshot at {BASE_REL}: the harness builds it before testers start (the plan's "
              "prepare commands). Without it there is nothing to run a test against.", file=sys.stderr)
        return NOT_RUN
    label = label or f"trial-{os.getpid()}"
    if not target:
        problem = start_services(root, app_config(root))
        if problem:
            print(f"qa-run: {problem}", file=sys.stderr)
            return NOT_RUN
    if app_config(root).get("exclusive") and not shared:
        # Only one instance of this app can run at a time on this machine (fixed container names or host ports):
        # every run, by whichever tester or by the harness, takes its turn. Testers working side by side each
        # started the stack and none came up (QA run R007: "fixed Compose resources repeatedly blocked
        # isolated startup").
        os.makedirs(os.path.join(root, ".cc-cache"), exist_ok=True)
        turn = open(os.path.join(root, ".cc-cache", "qa-app.lock"), "a+")
        try:
            fcntl.flock(turn.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("qa-run: another test has the app (only one instance can run at a time); waiting for its turn",
                  file=sys.stderr, flush=True)
            fcntl.flock(turn.fileno(), fcntl.LOCK_EX)
        globals()["_TURN"] = turn  # held until this process ends
        sweep(root)  # it has the turn: whatever is still up from this tree's copies is nobody's
    dst = os.path.join(root, RUNS_REL, f"{label}-{uuid.uuid4().hex[:8]}")
    out = os.path.join(root, OUT_REL, label)
    remove_tree(out)
    os.makedirs(out, exist_ok=True)
    started = time.time()
    code = 1
    apps_stopped = False
    sha = tests_hash(root, charter_of(command), script_of(command)) if charter_of(command) else ""  # the test as it is when it starts
    # A stopped session ends this process with a signal: the clean-up below still runs.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda n, _frame: sys.exit(128 + n))
    try:
        try:
            if target and (deployed or not os.path.isdir(base)):
                os.makedirs(dst, exist_ok=True)
            elif target:
                # A test of the shared instance still runs in a copy of the code (copy-on-write, a second or two): a
                # test marked shared that imports the project's own files (a setup file, a helper, `@/...`) found an
                # empty folder and BROKE. All seven suite tests of QA run R199 did, and its report read "0 tests
                # passed" (2026-12-03).
                copy_tree(base, dst)
            elif tree:
                copy_working_tree(root, dst)
            else:
                copy_tree(base, dst)
            overlay(root, dst)
        except OSError as e:
            print(f"qa-run: the test did not run: {e}", file=sys.stderr)
            code = NOT_RUN
            return code
        os.makedirs(os.path.join(dst, ".cc-cache"), exist_ok=True)
        os.makedirs(os.path.join(dst, QA_REL, "evidence"), exist_ok=True)
        # The test's temporary files live in its copy and go with it: a test that made a folder in TMPDIR on every run
        # and never removed it left 51,831 of them in the sandbox's shared /tmp/claude-501 (run R122).
        scratch = os.path.join(dst, ".cc-cache", "tmp")
        os.makedirs(scratch, exist_ok=True)
        env = {**os.environ, "TMPDIR": scratch + os.sep, "TMP": scratch, "TEMP": scratch,
               "FACTORY_VITE_CACHE_ROOT": os.path.join(scratch, "vite"),
               "QA_ROOT": root, "QA_RUN_DIR": dst, "QA_LABEL": label,
               "QA_EVIDENCE": os.path.join(dst, QA_REL, "evidence"),
               "QA_SIGNALS": os.path.join(dst, ".cc-cache", "qa-signals.jsonl"),
               "QA_PERF": os.path.join(dst, ".cc-cache", "qa-perf.json"),
               "QA_COVERAGE": os.path.join(dst, ".cc-cache", "qa-coverage"),
               "QA_SECONDS": str(seconds or os.environ.get("QA_SECONDS") or TRIAL_SECONDS),
               "COMPOSE_PROJECT_NAME": project_name(dst),
               # A JVM ignores TMPDIR on macOS: the app the test starts uses the copy's folder too (QA run R056: a
               # tester's own Spring Boot instance could not make Tomcat's folder in the sandbox and exited 69).
               "JAVA_TOOL_OPTIONS": _java_tmpdir(os.environ.get("JAVA_TOOL_OPTIONS", ""), scratch),
               # The services' ports, for the kit to write into the app's start (`{DB_PORT}`) and for the test itself.
               "QA_SERVICE_PORTS": json.dumps(service_ports(root, app_config(root)))}
        if target:
            env["QA_TARGET_URL"] = target
        if tree:
            # A fix changes how a page looks on purpose: compared with screenshots of the broken page, every visual
            # test of a fixed defect fails (run R275). Against the working tree the current look is recorded;
            # the next QA run compares against it. The test's own assertions (sizes, overflow) still decide.
            env["QA_BASELINES"] = "update"
        try:
            # The test inherits this process's group and output: whoever started qa-run (the harness's runner, or an
            # agent's shell) owns stopping it, and sees its output as it comes.
            # Its output is also kept (the run's `out/output.txt`): a tester's run is the result of its test, with no
            # harness run after it, so what it printed is what the report shows (2026-12-04, "no QA on QA").
            proc = subprocess.Popen(command, cwd=dst, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)
            tail: list[bytes] = []
            kept = threading.Lock()

            def relay(stream, to) -> None:   # each stream to where it went before, both into the kept tail
                for line in stream:
                    to.write(line)
                    to.flush()
                    with kept:
                        tail.append(line)
                        if len(tail) > OUTPUT_LINES_KEPT:
                            del tail[0]
            relays = [threading.Thread(target=relay, args=(proc.stdout, sys.stdout.buffer), daemon=True),
                      threading.Thread(target=relay, args=(proc.stderr, sys.stderr.buffer), daemon=True)]
            for t in relays:
                t.start()
            code = proc.wait()
            stop_apps(dst)
            apps_stopped = True
            for t in relays:
                t.join()
            with open(os.path.join(out, "output.txt"), "wb") as fh:
                fh.write(b"".join(tail))
        except OSError as e:
            print(f"qa-run: could not start {command[0]!r}: {e}", file=sys.stderr)
            code = 127
        collect(dst, out)
    finally:
        if not apps_stopped:
            stop_apps(dst)
        if not target and uses_compose(app_config(root)):
            compose_down(project_name(dst))  # whether the test stopped its app or was cut off before it could
        remove_tree(dst)
        if not tree and not str(app_config(root).get("targetUrl") or "").strip():
            record(root, command, code, seconds=time.time() - started, shared=shared, label=label, sha=sha, out=out)
        if result:
            with open(result, "w", encoding="utf-8") as fh:
                json.dump({"exitCode": code, "seconds": round(time.time() - started, 1), "out": out, "label": label}, fh)
    return code


def main(argv: list) -> int:
    label, seconds, result, shared, tree = "", 0, "", False, False
    args = list(argv)
    while args and args[0] != "--":
        flag = args.pop(0)
        if flag in ("-h", "--help"):
            print(__doc__)
            return 0
        if flag == "--sweep":  # the harness, at a round's end
            print(json.dumps({"removed": sweep(root_dir())}))
            return 0
        if flag == "--start-shared":  # the harness, when a tester asked for the shared instance (qa_live.serve_shared)
            url, problem = shared_app(root_dir(), app_config(root_dir()))
            print(problem or url, file=sys.stderr if problem else sys.stdout)
            return 1 if problem else 0
        if flag == "--stop-services":  # the harness, when the run ends
            print(json.dumps({"removed": stop_services(root_dir())}))
            return 0
        if flag == "--shared":
            shared = True
            continue
        if flag == "--tree":
            tree = True
            continue
        if flag not in ("--label", "--seconds", "--result") or not args:
            print(f"qa-run: unknown or incomplete option {flag!r}\n\n{__doc__}", file=sys.stderr)
            return 2
        value = args.pop(0)
        if flag == "--label":
            label = "".join(c if c.isalnum() or c in "-_." else "-" for c in value)[:80]
        elif flag == "--seconds":
            seconds = int(value)
        else:
            result = value
    command = args[1:] if args and args[0] == "--" else args
    if not command:
        print(f"qa-run: no command to run\n\n{__doc__}", file=sys.stderr)
        return 2
    return run(root_dir(), command, label=label, seconds=seconds, result=result, shared=shared, tree=tree)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

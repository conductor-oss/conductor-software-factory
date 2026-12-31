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

if __package__:
    from . import csf_port as launch
else:
    import csf_port as launch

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
    return digest.hexdigest()


OUTPUT_LINES_KEPT = 400   # the end of a run's output, kept in its out folder (output.txt)


def execution_key(root, command, shared, purpose="primary"):
    """The same executable test, helpers, target, prepared tree, mode and baselines."""
    charter = charter_of(command)
    version = tests_hash(root, charter, script_of(command))
    config = app_config(root)
    digest = hashlib.sha256(json.dumps([command, version, shared, purpose, config],
                                        sort_keys=True).encode())
    for name in (".cc-cache/qa-inputs.json", ".cc-cache/qa-base.json"):
        path = os.path.join(root, name)
        if os.path.isfile(path):
            with open(path, "rb") as fh:
                digest.update(fh.read())
    return digest.hexdigest(), version


def record(root: str, command: list, code: int, *, seconds: float, shared: bool, label: str, sha: str, out: str = "",
           receipt=None) -> None:
    """Every run of a test through this runner is written down, whoever started it: the trial ledger is diagnostic.
    Only the worker's independent receipt can authorize reuse. The harness used to run every test five
    more times at the end of a round whatever its tester and challenger had already run: 87 runs, ten minutes of
    a 35-minute run (QA run R112)."""
    charter = charter_of(command)
    if not charter:
        return
    line = json.dumps({**(receipt or {}), "charter": charter, "command": shlex.join(command), "sha": sha, "exitCode": code,
                       "seconds": round(seconds, 1), "shared": bool(shared), "label": label, "ts": round(time.time(), 1),
                       "out": out,
                       # "harness" for the harness's own runs (outside any agent's sandbox), else an agent's
                       "by": os.environ.get("QA_RUN_BY") or "agent"})
    try:
        with open(os.path.join(root, LEDGER_REL), "a", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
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
    return ("compose" in text or "compose" in str(config.get("services"))) and shutil.which("docker") is not None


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
    config = launch.normalize(config, root)
    named = services(config)
    names = [str(n) for n in (named.get("ports") or []) if str(n).strip()]
    # A port the commands use but the plan did not declare is picked too: pantry's plan wrote `{DB_PORT}` in its
    # services' start and never listed it, so the placeholder reached Docker as written and every harness run of
    # QA runs R280 and R149 was UNRUNNABLE (2026-12-03).
    used = " ".join(str(x or "") for x in (named.get("start"), named.get("stop"), config.get("start"), config.get("stop")))
    names += [n for n in dict.fromkeys(PORT_PLACEHOLDER.findall(used)) if n not in names and n not in config.get("ports", [])]
    if not names:
        return {}
    path = os.path.join(root, SERVICE_PORTS_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            kept = json.load(fh)
    except (OSError, ValueError):
        kept = {}
    out = {n: str(kept[n]) for n in names if str(kept.get(n) or "").isdigit() and 49152 <= int(kept[n]) <= 65535}
    if missing := [n for n in names if n not in out]:
        out.update(launch.allocate(missing, uuid.uuid4().hex, out.values()))
    if out != kept:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        launch.atomic(path, json.dumps(out))
    return out


def fill_ports(text: str, ports: dict) -> str:
    """``{NAME}`` in a command written as the app's ports are (common/qa_kit.mjs ``_fill``)."""
    return launch.fill_ports(text, ports)


def services_project(root: str) -> str:
    return "qa-svc-" + hashlib.sha1(os.path.realpath(root).encode()).hexdigest()[:10]


def start_services(root: str, config: dict) -> str:
    """Make sure the run's services are up; "" or why they are not. They start ONCE for the run, from a copy of
    the code of their own, and every test shares them: each test then starts only the app's own processes. One
    test of QA run R078 started a database and a workflow server, migrated, loaded data and tore it all down
    again: 80 seconds a run, one run at a time, 16 runs in the 21 minutes four testers worked. Their start
    command is safe to repeat (it is run before every test, under a lock: a service that died comes back)."""
    try:
        config = launch.normalize(config, root)
    except ValueError as error:
        return str(error)
    named = services(config)
    if not named:
        return ""
    home = os.path.join(root, SERVICES_REL)
    os.makedirs(os.path.join(root, ".cc-cache"), exist_ok=True)
    stamp = os.path.join(root, ".cc-cache", "qa-services.stamp")
    project = services_project(root)
    with open(os.path.join(root, ".cc-cache", "qa-services.lock"), "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        ports = service_ports(root, config)
        try:
            health = launch.service_probe(named.get("health"), ports)
        except ValueError as exc:
            return str(exc)
        if not os.path.isdir(home):
            _code(root, home)
        pending = stamp + ".pending"
        for path in (pending, stamp):
            try:
                with open(path) as fh:
                    previous = json.load(fh)
            except (ValueError, OSError):
                continue
            if not isinstance(previous, dict) or not previous.get("token"):
                continue
            if (path == stamp and previous.get("ports") == ports and previous.get("start") == named["start"]
                    and previous.get("health", "tcp") == health
                    and launch.dependency_health({**previous, "health": health}, project, _answers)[1]):
                return ""
            launch.cleanup(previous)
            os.remove(path)
        for attempt in range(1, launch.ATTEMPTS + 1):
            token = uuid.uuid4().hex
            if attempt > 1 or any(launch.service_status(p, token, project) == "foreign" for p in ports.values()):
                ports = launch.allocate(ports, token, ports.values())
                launch.atomic(os.path.join(root, SERVICE_PORTS_FILE), json.dumps(ports))
            state = dict(ports=ports, token=token, start=named["start"])
            published = False
            try:
                state["health"] = launch.service_probe(named.get("health"), ports)
                env = {**{k: v for k, v in os.environ.items() if k != "PORT"}, **ports,
                       **launch.configure(home, config, ports), "CSF_LAUNCH_ID": token,
                       "COMPOSE_PROJECT_NAME": project}
                argv = shlex.split(fill_ports(named["start"], ports))
                problem, retry = launch.start_dependencies(argv, home, env, state, attempt, _answers, pending)
                if not problem:
                    launch.atomic(stamp, json.dumps(state))
                    published = True
                    return ""
            except (ValueError, OSError) as exc:
                return str(exc)
            finally:
                if not published:
                    launch.cleanup(state)
                if os.path.exists(pending):
                    os.remove(pending)
            if not retry:
                break
        return problem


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


def _java_tmpdir(options: str, folder: str) -> str:
    """JAVA_TOOL_OPTIONS with java.io.tmpdir set to `folder` (common/coding_agent.java_tmpdir; the runner runs in a
    tester's sandbox with no package of the harness to import)."""
    kept = [o for o in options.split() if not o.startswith("-Djava.io.tmpdir=")]
    return " ".join([*kept, f"-Djava.io.tmpdir={folder}"])


def _answers(url: str, *, strict=False) -> bool:
    """The shared instance this run started on this machine answers. A certificate it signed itself is trusted:
    nothing else on this machine could have signed it. An app with a self-signed one never answered, and every
    `--shared` test was refused (QA run R239). Any other certificate error is still refused."""
    import ssl
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit

    class LocalOnly(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def get(context) -> bool:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly(),
                                              urllib.request.HTTPSHandler(context=context))
        with opener.open(url, timeout=2):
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
        return not strict and e.code < 500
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
    try:
        config = launch.normalize(config, root)
    except ValueError as exc:
        return "", str(exc)
    command = str(config.get("start") or "").strip()
    template = str(config.get("url") or "").strip()
    if not command or not template:
        return "", "the app has no start command or URL to share an instance of"
    home, state_path = os.path.join(root, SERVICES_REL), os.path.join(root, SHARED_FILE)

    def running(confirmed_after=0) -> dict:
        try:
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            return {}
        if state.get("recipe") != config or not state.get("token"):
            return {}
        if not asks_harness() and state.get("services") != service_ports(root, config):
            return {}
        # Agent sandboxes can be denied process enumeration. The harness can attest
        # this generation in response to this request, including a reused service.
        if confirmed_after and state.get("verifiedAt", 0) >= confirmed_after:
            return state
        if asks_harness() or not launch.healthy(state, _answers):
            return {}
        return state
    # An instance that answers needs nothing started and no lock: a hundred harness runs of shared tests each
    # took the services' lock for a `compose up` that had nothing to do (8 measuring minutes for 20 tests).
    if not asks_harness() and services(config):
        problem = start_services(root, config)
        if problem:
            return "", problem
    state = running()
    if state:
        return _origin(state["url"]), ""
    if asks_harness():
        # A tester's runner never starts the shared instance itself: in the tester's sandbox the app may not run at
        # all. The CRM's API died at start-up with an empty log whenever a tester started it, and the browser and
        # visual suites of QA runs R241 and R307 tested nothing, while the same tests run by the harness
        # passed and failed as they should. The harness starts it (common/qa_live.serve_shared) and the test waits.
        requested = time.time()
        launch.atomic(os.path.join(root, SHARED_REQUEST), str(requested))
        waited = 0
        end = time.monotonic() + launch.ATTEMPTS * (launch.INFRA_SECONDS + launch.APP_SECONDS)
        while not state:
            if time.monotonic() >= end:
                return "", "the harness did not publish a verified shared endpoint"
            time.sleep(1)
            waited += 1
            state = running(requested)
            problem_path = os.path.join(root, SHARED_REQUEST + ".problem")
            if not state and os.path.isfile(problem_path) and os.path.getmtime(problem_path) >= requested:
                with open(problem_path, encoding="utf-8") as fh:
                    return "", fh.read().strip()
            if waited % 10 == 0 and not state:
                print(f"qa-run: the harness is starting the shared instance ({waited} s)", file=sys.stderr, flush=True)
        return _origin(state["url"]), ""
    os.makedirs(os.path.join(root, ".cc-cache"), exist_ok=True)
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
        launch.cleanup(state)
        if os.path.exists(state_path):
            os.remove(state_path)
        if not os.path.isdir(home):
            _code(root, home)
        return launch.shared(home, state_path, config, service_ports(root, config), services_project(root), _answers)


def stop_services(root: str) -> list:
    """Stop the run's services and remove what they held (their compose project with its volumes, their copy of
    the code). Called when the run ends, however it ends."""
    home = os.path.join(root, SERVICES_REL)
    previous = {}
    stamp = os.path.join(root, ".cc-cache", "qa-services.stamp")
    for path in (stamp + ".pending", stamp):
        try:
            with open(path) as fh:
                previous = json.load(fh)
            if isinstance(previous, dict):
                launch.cleanup(previous)
            os.remove(path)
        except (OSError, ValueError):
            pass
    if not os.path.isdir(home):
        return []
    for path in (SHARED_FILE, SHARED_FILE + ".pending"):
        try:
            with open(os.path.join(root, path), encoding="utf-8") as fh:
                launch.cleanup(json.load(fh))
            os.remove(os.path.join(root, path))
        except (OSError, ValueError):
            pass
    config = launch.normalize(app_config(root), root)
    named, project, ports = services(config), services_project(root), service_ports(root, config)
    env = {**os.environ, **ports, **launch.configure(home, config, ports), "COMPOSE_PROJECT_NAME": project}
    if str(named.get("stop") or "").strip() and isinstance(previous, dict) and previous.get("start") == named.get("start"):
        try:
            subprocess.run(shlex.split(fill_ports(named["stop"], ports)), cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, env=env)
        except (OSError, ValueError):
            pass
    if shutil.which("docker"):
        compose_down(project)
    remove_tree(home)
    return [project]


def stop_apps(dst: str) -> None:
    """End the process groups the kit started in this copy and that are still alive: the test was cut off before
    its own teardown (the kit starts an app in a group of its own, so stopping the test does not reach it)."""
    try:
        with open(os.path.join(dst, ".cc-cache", "qa-app-groups"), encoding="utf-8") as fh:
            for line in fh:
                try:
                    state = json.loads(line)
                    if isinstance(state, dict):
                        launch.cleanup(state)
                except ValueError:
                    continue
    except OSError:
        return


def source_only(config: dict) -> bool:
    """A library or CLI with no server uses the snapshot even if a tester requested a shared instance."""
    return config.get("kind") in ("library", "cli", "source") and not any(config.get(k) for k in ("start", "url", "targetUrl"))


def run(root: str, command: list, *, label: str = "", seconds: int = 0, result: str = "", shared: bool = False,
        tree: bool = False) -> int:
    """Serialize only callers of the same attempt. A crashed owner never licenses a second launch."""
    private = os.environ.pop("CSF_QA_RECEIPTS", "")
    if tree or not charter_of(command):
        return _execute(root, command, label, seconds, result, shared, tree)
    config = app_config(root)
    shared = bool(shared and not source_only(config) and not config.get("targetUrl"))
    purpose = os.environ.get("QA_SAMPLE") if os.environ.get("QA_RUN_BY") == "harness" else None
    purpose = purpose or "primary"
    key, version = execution_key(root, command, shared, purpose)
    folder = private or os.path.join(root, ".cc-cache", "qa-attempts")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, key)
    with open(path + ".lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.exists(path):
            try:
                with open(path) as fh:
                    receipt = json.load(fh)
            except (OSError, ValueError):
                receipt = {}
            if (not isinstance(receipt, dict) or receipt.get("attempt") != key or receipt.get("sha") != version
                    or not isinstance(receipt.get("exitCode"), int) or not receipt.get("out")):
                print("qa-run: previous launch has no terminal receipt. Reconcile before retry.", file=sys.stderr)
                return NOT_RUN
            if result:
                launch.atomic(result, json.dumps(receipt))
            output = os.path.join(receipt["out"], "output.txt")
            if os.path.isfile(output):
                with open(output, "rb") as fh:
                    shutil.copyfileobj(fh, sys.stdout.buffer)
            print("qa-run: reused recorded attempt", key[:12], file=sys.stderr)
            return receipt["exitCode"]
        receipt = dict(attempt=key, purpose=purpose, sha=version, pid=os.getpid())
        actual = (label or "trial") + "-" + key[:20]
        return _execute(root, command, actual, seconds, result, shared, False, receipt, path)


def _execute(root, command, label, seconds, result, shared, tree, receipt=None, receipt_path=None):
    original_command = command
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
    # No test outcome exists until the child actually returns. Setup errors
    # (including a refused port lease) and interrupted launches are not reds.
    code = NOT_RUN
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
        env.pop("PORT", None)
        nonce = None
        if receipt:
            if tests_hash(dst, charter_of(command), script_of(command)) != receipt["sha"]:
                print("qa-run: test changed while copying", file=sys.stderr)
                return NOT_RUN
            env["QA_RESULT"] = os.path.join(scratch, "qa-" + uuid.uuid4().hex + ".json")
            env["QA_ATTEMPT"] = receipt["attempt"]
            # The installed adapter captures the one-use challenge before loading
            # the project. Copying the attempt ID into a result file proves nothing.
            if os.path.basename(command[0]) in ("node", "nodejs") and env.get("QA_KIT"):
                nonce = uuid.uuid4().hex
                env["QA_CHALLENGE"] = nonce
                command = [command[0], "--import", env["QA_KIT"], *command[1:]]
            env.pop("QA_SAMPLE", None)
        if not target and config.get("start"):
            local = launch.normalize(config, dst)
            direct = launch.allocate(local["ports"], uuid.uuid4().hex)
            values = {**json.loads(env["QA_SERVICE_PORTS"]), **direct}
            env.update(values)
            env.update(launch.configure(dst, local, values))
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
            if receipt:
                launch.atomic(receipt_path, json.dumps(receipt))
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
            if receipt:
                try:
                    with open(env["QA_RESULT"]) as fh:
                        event = json.load(fh)
                except (OSError, ValueError):
                    event = None
                if (nonce and isinstance(event, dict) and event.get("attempt") == receipt["attempt"]
                        and event.get("challenge") == nonce):
                    receipt["kind"] = event.get("kind")
        except OSError as e:
            print(f"qa-run: could not start {command[0]!r}: {e}", file=sys.stderr)
            code = 127
        collect(dst, out)
    except (OSError, ValueError) as exc:
        if code != NOT_RUN:
            raise
        print(f"qa-run: the test did not run: {exc}", file=sys.stderr)
    finally:
        if not apps_stopped:
            stop_apps(dst)
        if not target and uses_compose(app_config(root)):
            compose_down(project_name(dst))  # whether the test stopped its app or was cut off before it could
        remove_tree(dst)
        answer = dict(exitCode=code, seconds=round(time.time() - started, 1), out=out, label=label)
        if receipt:
            answer.update(receipt, sha=receipt["sha"], kind=receipt.get("kind", "unknown"))
            launch.atomic(receipt_path, json.dumps(answer))
            record(root, original_command, code, seconds=answer["seconds"], shared=shared, label=label,
                   sha=receipt["sha"], out=out, receipt=answer)
        if result:
            launch.atomic(result, json.dumps(answer))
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
            if url:
                path = os.path.join(root_dir(), SHARED_FILE)
                with open(os.path.join(root_dir(), ".cc-cache", "qa-shared.lock"), "a+") as lock:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                    with open(path) as fh:
                        current = json.load(fh)
                    if launch.healthy(current, _answers):
                        launch.atomic(path, json.dumps({**current, "verifiedAt": time.time()}))
                    else:
                        problem = "the shared endpoint changed during verification"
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

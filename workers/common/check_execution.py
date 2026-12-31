"""Shared execution primitives for campaign and exact-SHA checks.

These commands are trusted, but they still need one reproducible environment
and one lifecycle.  In particular, a check must not silently depend on the
supervisor's complete environment, nor leave a process tree behind when a
Conductor task is explicitly cancelled.
"""

from __future__ import annotations

import os
import shlex
import errno
from contextlib import contextmanager
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path


_MAX_CAPTURE_CHARS = 1_000_000
_TRANSIENT_SPAWN_ERRNOS = {errno.EAGAIN, errno.ENOMEM, errno.EMFILE, errno.ENFILE}
_RUNTIME_COMMANDS = (
    "java", "go", "python", "python3", "ruby", "bundle", "bundler", "rake",
    "node", "npm", "npx", "pnpm", "yarn", "tsc",
)
_POWER_ASSERTION_STATE = threading.local()


JAVA_VERSION_VAR = "CONDUCTOR_JAVA_VERSION"


def candidate_jdk_homes(version: str = "") -> list[str]:
    """Return explicit and conventional JDK homes without invoking Java.

    Runtime discovery belongs in the shared command layer so every worker that
    launches repository checks sees the same JDK, including workers started by
    launchd/systemd without an interactive ``JAVA_HOME``.
    """
    homes: list[str] = []
    if version:
        homes.extend([os.environ.get(f"JAVA{version}_HOME", ""),
                      os.environ.get(f"JDK{version}_HOME", "")])
        tags = (f"openjdk@{version}",)
    else:
        homes.append(os.environ.get("JAVA_HOME", ""))
        tags = ("openjdk@21", "openjdk")
    for prefix in (Path("/opt/homebrew/opt"), Path("/usr/local/opt")):
        for tag in tags:
            homes.append(str(prefix / tag / "libexec/openjdk.jdk/Contents/Home"))
    for cellar in (Path("/opt/homebrew/Cellar"), Path("/usr/local/Cellar")):
        for tag in tags:
            homes.extend(str(path / "libexec/openjdk.jdk/Contents/Home")
                         for path in sorted(cellar.glob(f"{tag}/*"), reverse=True))
    if version:
        homes.extend([f"/usr/lib/jvm/java-{version}-openjdk",
                      f"/usr/lib/jvm/java-{version}-openjdk-amd64"])
        # Where macOS keeps JDKs (`/usr/libexec/java_home -V` lists them), each named by its `release` file. Only for a
        # JDK asked for by version: this host's JDK 24 was in ~/Library/Java and never found (2026-12-21).
        for root in ((Path("/Library/Java/JavaVirtualMachines"), Path.home() / "Library/Java/JavaVirtualMachines")
                     if version.isdigit() else ()):
            homes.extend(str(home) for home in sorted(root.glob("*/Contents/Home"), reverse=True)
                         if java_major(str(home)) == int(version))
    else:
        homes.extend(str(path) for path in
                     sorted(Path("/usr/lib/jvm").glob("java-*-openjdk*"), reverse=True))
    return [home for home in homes if home]


def java_major(home: str) -> int | None:
    """The major version of the JDK at ``home``, from its `release` file (JAVA_VERSION="21.0.5"); None when unknown."""
    # Homebrew's opt/openjdk@25 has bin/java linked into libexec/openjdk.jdk/Contents/Home, where `release` is.
    for folder in (Path(home), Path(home, "bin", "java").resolve().parent.parent):
        try:
            with open(folder / "release", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("JAVA_VERSION="):
                        head = line.split("=", 1)[1].strip().strip('"').split(".")[0]
                        return int(head) if head.isdigit() else None
        except OSError:
            continue
    return None


def resolve_java_home(version: object = None) -> str | None:
    """Resolve an installed JDK for all worker-launched repository commands."""
    value = str(version or "").strip()
    for candidate in candidate_jdk_homes(value):
        if Path(candidate, "bin", "java").is_file():
            return candidate
    return None


def runtime_bin_directories() -> list[str]:
    """Resolve concrete runtime bin directories without relying on shell init."""
    candidates = [
        Path(__file__).resolve().parents[1] / ".venv" / "bin",
        Path(sys.executable).resolve().parent,
        Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
        Path("/opt/homebrew/opt/go/bin"), Path("/usr/local/opt/go/bin"),
        Path("/opt/homebrew/opt/ruby/bin"), Path("/usr/local/opt/ruby/bin"),
        Path("/opt/homebrew/opt/node/bin"), Path("/usr/local/opt/node/bin"),
        Path("/Library/Frameworks/Python.framework/Versions/Current/bin"),
    ]
    host_path = os.environ.get("PATH", "")
    for command in _RUNTIME_COMMANDS:
        executable = shutil.which(command, path=host_path)
        if executable:
            candidates.append(Path(executable).resolve().parent)
    found: list[str] = []
    for candidate in candidates:
        value = str(candidate)
        if candidate.is_dir() and value not in found:
            found.append(value)
    return found


def install_runtime_environment(env: dict[str, str] | None = None, *,
                                java_version: object = None) -> str | None:
    """Install the resolved JDK into a worker/command environment in place.

    This is idempotent and deliberately centralized: worker supervisors call it
    once for all child processes, while isolated check environments call it
    again after stripping credentials and incidental host state.
    """
    target = os.environ if env is None else env
    # Every command the harness runs is non-interactive. CI=1 is the signal test runners honour:
    # without it `npm test` ran Vitest in WATCH mode in the team's final test cycle and the run sat
    # in it for 436 s until the operator stopped it (run R148); jest, Playwright and npm itself
    # read the same variable.
    target.setdefault("CI", "1")
    # A tree whose build cannot run on the fleet's JDK names the one it needs (common/jvm_profile.py `java_needed`).
    java_home = resolve_java_home(java_version or target.get(JAVA_VERSION_VAR))
    runtime_bins = runtime_bin_directories()
    if java_home:
        target["JAVA_HOME"] = java_home
        runtime_bins.insert(0, str(Path(java_home) / "bin"))
    # The Android SDK, when the operator named it (ANDROID_SDK_ROOT in .env): adb and the emulator live in its
    # platform-tools/ and emulator/, not on the PATH, so the android pack's host check, the device service and Flutter
    # find them only this way. Both names are set: Gradle and Flutter read ANDROID_HOME, the emulator ANDROID_SDK_ROOT.
    sdk = target.get("ANDROID_SDK_ROOT") or target.get("ANDROID_HOME")
    if sdk and Path(sdk).is_dir():
        target.setdefault("ANDROID_SDK_ROOT", sdk)
        target.setdefault("ANDROID_HOME", sdk)
        runtime_bins += [str(Path(sdk) / d) for d in ("platform-tools", "emulator") if (Path(sdk) / d).is_dir()]
    path_parts = [part for part in target.get("PATH", "").split(os.pathsep) if part]
    # A worktree's own tool bin goes first (CONDUCTOR_PATH_PREPEND): the shims there wrap the real
    # tools, e.g. one `npm install` at a time per shared tree.
    first = [part for part in target.get("CONDUCTOR_PATH_PREPEND", "").split(os.pathsep) if part]
    target["PATH"] = os.pathsep.join([
        *first,
        *[part for part in runtime_bins if part not in first],
        *[part for part in path_parts if part not in runtime_bins and part not in first],
    ])
    return java_home


def start_detached(argv: list[str], log_path: str, *, cwd: str | None = None, env: dict | None = None) -> int:
    """Start a long-lived helper in its own session with no parent in the worker fleet, its output appended to
    ``log_path``; returns its pid. A helper started as a poller's child counts as that poller's work in flight: two
    deploy proxies (09:15, 10:15) kept two worker generations draining for the rest of the day, 100 idle pollers
    between them (2026-11-22), and the device service would do the same. The short-lived shell starts the helper in
    the background and exits, so the helper belongs to init and is never left as a zombie of a worker."""
    launcher = subprocess.run(
        ["/bin/sh", "-c", 'log=$1; shift; "$@" >>"$log" 2>&1 </dev/null & echo $!', "sh", log_path, *argv],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, start_new_session=True, cwd=cwd,
        env=env if env is not None else inherited_environment())
    pid = int((launcher.stdout or "0").strip() or 0)
    if launcher.returncode != 0 or pid <= 0:
        raise OSError((launcher.stderr or "").strip() or f"could not start {argv[0]}")
    return pid


def inherited_environment(overrides: dict[str, str] | None = None) -> dict[str, str]:
    """Install runtimes without forwarding publisher and factory credentials to project code."""
    from .capabilities import private_keys
    hidden = private_keys() | {"CSF_GITHUB_READ_TOKEN"}
    # Only a measurement can bind prepared inputs. A worker's parent shell may
    # still reference a different checkout, even for an independent rebuild.
    env = {k: v for k, v in os.environ.items() if k not in hidden and not k.startswith("CSF_DEP_")}
    env.pop("PORT", None)  # the console address is never an application default
    if overrides:
        env.update(overrides)
    install_runtime_environment(env)
    return env


def idle_sleep_inhibition_active() -> bool:
    """Return whether the current worker call is protected from idle sleep."""
    return bool(getattr(_POWER_ASSERTION_STATE, "active", False))


@contextmanager
def prevent_idle_system_sleep(reason: str):
    """Keep a macOS worker host awake while one Conductor task is active.

    Conductor lease renewal runs in the worker process. If macOS suspends that
    process, the server can enforce its normalized response lease during a dark
    wake before Python gets CPU time to send a heartbeat. ``caffeinate -i`` is
    an assertion, not a deadline: it exists only for the duration of the worker
    call and is explicitly released when that call returns or is cancelled.
    """
    previous = idle_sleep_inhibition_active()
    assertion = None
    if sys.platform == "darwin" and not previous:
        executable = "/usr/bin/caffeinate"
        if not Path(executable).is_file():
            raise RuntimeError("macOS idle-sleep inhibition is unavailable: /usr/bin/caffeinate missing")
        assertion = subprocess.Popen(
            [executable, "-i"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        if assertion.poll() is not None:
            raise RuntimeError(f"macOS idle-sleep inhibition failed for {reason}")
    _POWER_ASSERTION_STATE.active = True
    try:
        yield
    finally:
        _POWER_ASSERTION_STATE.active = previous
        if assertion is not None:
            _terminate_process_group(assertion)


@dataclass(frozen=True)
class CommandResult:
    argv: list[str]
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    cancelled: bool = False
    output_truncated: bool = False
    # Stopped by the progress rule (``stall_after_s``): no output and next to no CPU for the window.
    stalled: bool = False
    # Stopped past its expected duration (``expected_s``): far longer than this command usually takes.
    overran: bool = False
    # Stopped because the caller's ``stop_if`` said why (a size it measures, never a clock): that reason.
    limited: str = ""

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.cancelled

    @property
    def outcome(self) -> str:
        if self.cancelled:
            return "cancelled"
        return "passed" if self.exit_code == 0 else "code_failed"


def executable_for(argv: list[str], *, cwd: str, env: dict[str, str]) -> str | None:
    """Resolve an argv entrypoint in the same environment that will run it."""
    if not argv:
        return None
    command = argv[0]
    if "/" in command:
        path = Path(cwd) / command if not Path(command).is_absolute() else Path(command)
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    return shutil.which(command, path=env.get("PATH"))


def _reap_leftovers(proc: subprocess.Popen[str]) -> None:
    """After a command has exited, stop anything it left running in its own session: a test or a
    check that started a server and never stopped it. A respcache from a run the day before was still
    listening on 127.0.0.1:2345 and every later check tested it instead of the head under test (runs
    R092, R057). The command itself is already finished, so this is cleanup, never a deadline."""
    if os.name != "posix":
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        return  # nothing left in the group
    deadline_free_wait = 0
    while deadline_free_wait < 50:  # give the leftovers up to five seconds to exit, then SIGKILL
        try:
            os.killpg(proc.pid, 0)
        except OSError:
            return
        time.sleep(0.1)
        deadline_free_wait += 1
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    release_leaked_shm()  # what a killed database left behind


# Every process a check run or an agent's writing session starts carries this variable, with a value
# unique to that launch. Children inherit it whatever process group or session they move to, so when
# the launch ends everything still carrying its value is a leftover of it. Reaping by process group
# alone missed a `start.sh` that runs with `set -m` (Maven and Vite in groups of their own): the app a
# Codex session started kept its ports for the rest of run R067, every later scenario met a stale
# app, and the team spent three hours teaching the launcher to detect and reuse it.
LAUNCH_MARKER = "CONDUCTOR_LAUNCH_ID"


def new_launch_marker() -> str:
    return uuid.uuid4().hex


def _marked_pids(marker: str) -> list[int]:
    needle = f"{LAUNCH_MARKER}={marker}"
    me = os.getpid()
    found: list[int] = []
    if os.path.isdir("/proc/self"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit() or int(entry) == me:
                continue
            try:
                with open(f"/proc/{entry}/environ", "rb") as fh:
                    env = fh.read().split(b"\0")
            except OSError:
                continue
            if needle.encode() in env:
                found.append(int(entry))
        return found
    try:
        out = subprocess.run(["ps", "-A", "-E", "-ww", "-o", "pid=,command="], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, errors="replace").stdout
    except OSError:
        return found
    for line in out.splitlines():
        head, _, rest = line.strip().partition(" ")
        if head.isdigit() and int(head) != me and (f" {needle} " in f" {rest} "):
            found.append(int(head))
    return found


def _cpu_seconds(pids: list[int]) -> float:
    """Total CPU time (user + system) the given live processes have used so far."""
    if not pids:
        return 0.0
    if os.path.isdir("/proc/self"):
        total, tick = 0.0, os.sysconf("SC_CLK_TCK")
        for pid in pids:
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                    fields = fh.read().rsplit(")", 1)[1].split()
                total += (int(fields[11]) + int(fields[12])) / tick
            except (OSError, IndexError, ValueError):
                continue
        return total
    try:
        out = subprocess.run(["ps", "-o", "time=", "-p", ",".join(str(p) for p in pids)],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    except OSError:
        return 0.0
    total = 0.0
    for line in out.split():
        days, _, clock = line.rpartition("-")
        parts = [float(x) for x in clock.split(":")]
        seconds = sum(v * 60 ** n for n, v in enumerate(reversed(parts)))
        total += seconds + (int(days) * 86400 if days.isdigit() else 0)
    return total


# The progress rule (``execute(stall_after_s=...)``): a command is stalled when, for a whole window, it
# wrote no output and every process it started together used less CPU than this share of one core.
# A build or a test suite is never that quiet however long it runs; a check blocked forever on a socket
# is (its client and its server idle at ~0%: the pgwire scenario of run R026 waited 736 s on a
# reply it had already dropped). An idle JVM's background ticks stay well under 2%.
STALL_CPU_SHARE = 0.02


def _stop_group(proc: subprocess.Popen, marker: str) -> None:
    """Stop ``proc`` and everything it started: TERM, then KILL whatever ignores it."""
    if marker:
        reap_marked(marker)  # wherever it moved
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig) if os.name == "posix" else proc.kill()
        except OSError:
            pass
        waited = 0
        while proc.poll() is None and waited < 50:
            time.sleep(0.1)
            waited += 1
        if proc.poll() is not None:
            break


def watch_process(proc, marker, streams, stop_if, stall_after_s, stalled, finished) -> list:
    """Apply the same stop and idle rules to commands and interactive adapters."""
    limit_reason: list = []
    if stop_if is not None:
        threading.Thread(target=_watch_limit, daemon=True,
                         args=(proc, marker, stop_if, limit_reason, finished)).start()
    if stall_after_s:
        threading.Thread(target=_watch_progress, daemon=True,
                         args=(proc, marker, streams, float(stall_after_s),
                               stalled, finished)).start()
    return limit_reason


def _watch_limit(proc: subprocess.Popen, marker: str, stop_if, reason: list, done: threading.Event) -> None:
    """Stop ``proc`` and everything it started once ``stop_if()`` gives a reason (what the command has produced
    passed a bound the caller holds it to). It is asked again every half second while the command runs."""
    while not done.wait(0.5):
        try:
            why = str(stop_if() or "")
        except Exception:  # noqa: BLE001 - a check that cannot look yet looks again next time
            why = ""
        if why:
            reason.append(why)
            _stop_group(proc, marker)
            return


def _watch_budget(proc: subprocess.Popen, marker: str, expected_s: float, overran: threading.Event,
                  done: threading.Event) -> None:
    """Stop ``proc`` and everything it started once it runs past ``expected_s``."""
    if not done.wait(expected_s):
        overran.set()
        _stop_group(proc, marker)


def _watch_progress(proc: subprocess.Popen, marker: str, streams: list, stall_after_s: float,
                    stalled: threading.Event, done: threading.Event) -> None:
    """Stop ``proc`` and everything it started once it has made no progress for ``stall_after_s``."""
    interval = max(min(stall_after_s / 6.0, 10.0), 0.2)
    def sample() -> tuple[int, float]:
        pids = sorted(set(_marked_pids(marker)) | {proc.pid}) if marker else [proc.pid]
        return sum(s.seen for s in streams), _cpu_seconds(pids)
    last_output, window_cpu = sample()
    window_start = time.monotonic()
    while not done.wait(interval):
        output, cpu = sample()
        from common import launch_guard
        # Host ps sees a sleeping Docker client even when the VM is compiling a kernel.
        # Consult only this launch's containers during otherwise quiet intervals.
        if (output != last_output or cpu - window_cpu >= STALL_CPU_SHARE * stall_after_s
                or launch_guard.container_cpu(marker) >= STALL_CPU_SHARE):
            last_output, window_cpu, window_start = output, cpu, time.monotonic()
            continue
        # A daemon sample may take seconds. Output or exit during that interval wins.
        if done.is_set() or proc.poll() is not None:
            return
        if sum(s.seen for s in streams) != last_output:
            continue
        if time.monotonic() - window_start >= stall_after_s:
            stalled.set()
            _stop_group(proc, marker)
            return


def release_leaked_shm() -> int:
    """Remove the shared-memory segments this user's processes created and left behind when they were killed:
    nothing attached, and the process that created it gone. A Postgres stopped with SIGKILL keeps its segment, the
    machine allows 32 (`kern.sysv.shmmni` on macOS), and once 31 had leaked no check could start a database:
    every backend check of run R135 failed on `initdb`, three rounds running. A segment something still
    uses (the operator's own Postgres) is never touched. Returns how many were removed."""
    if sys.platform not in ("darwin", "linux") or not shutil.which("ipcs") or not shutil.which("ipcrm"):
        return 0
    try:
        listed = subprocess.run(["ipcs", "-m", "-o", "-p"], stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout
    except OSError:
        return 0
    me = os.environ.get("USER") or ""
    removed = 0
    for line in listed.splitlines():
        cols = line.split()
        # macOS: T ID KEY MODE OWNER GROUP NATTCH CPID LPID
        if len(cols) < 9 or cols[0] != "m" or not cols[1].isdigit() or (me and cols[4] != me):
            continue
        attached, creator = cols[6], cols[7]
        if attached != "0" or not creator.isdigit() or _alive(int(creator)):
            continue
        try:
            if subprocess.run(["ipcrm", "-m", cols[1]], stdin=subprocess.DEVNULL, capture_output=True).returncode == 0:
                removed += 1
        except OSError:
            continue
    return removed


# A process that renames itself rewrites the memory `ps` reads its environment from: `next-server (v15.5.20)` and
# `npm start` showed no environment at all, so the marker scan above never found them, and a check that started its
# app with `detached: true` (or under `npm start`, in a group of its own) left it running. Run R065 had 62 Next.js
# servers left over from its measurements. Lineage needs no environment: while a command runs, every process
# descended from it (by parent pid) is recorded with its start time, and whatever of them is still alive when the
# command ends is a leftover of it, whatever group, session or name it moved to.
_LINEAGE_POLL_S = 0.5  # how often the process table is sampled while a tracked command runs (not a deadline)


def _process_table() -> dict[int, tuple[int, str]]:
    """{pid: (parent pid, start time)} for every process; the start time tells a reused pid apart."""
    table: dict[int, tuple[int, str]] = {}
    if os.path.isdir("/proc/self"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open(f"/proc/{entry}/stat", encoding="utf-8") as fh:
                    fields = fh.read().rsplit(")", 1)[1].split()
                table[int(entry)] = (int(fields[1]), fields[19])
            except (OSError, IndexError, ValueError):
                continue
        return table
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,lstart="], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, errors="replace").stdout
    except OSError:
        return table
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return table


class _Lineage:
    """The processes descended from tracked commands, sampled by one shared thread while any command is tracked."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._roots: dict[int, dict[int, str]] = {}  # root pid -> {descendant pid: start time}
        self._thread: threading.Thread | None = None

    def watch(self, root: int) -> None:
        with self._lock:
            self._roots[root] = {}
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name="cc-lineage")
                self._thread.start()
        self.sample()

    def sample(self) -> None:
        table = _process_table()
        children: dict[int, list[int]] = {}
        for pid, (ppid, _start) in table.items():
            children.setdefault(ppid, []).append(pid)
        with self._lock:
            for root, seen in self._roots.items():
                todo = [root, *seen]
                while todo:
                    for child in children.get(todo.pop(), []):
                        if child != root and child not in seen and child in table:
                            seen[child] = table[child][1]
                            todo.append(child)

    def release(self, root: int) -> list[int]:
        """Stop tracking ``root``; the recorded descendants that are still the same processes and still alive."""
        with self._lock:
            seen = self._roots.pop(root, {})
        if not seen:
            return []
        table = _process_table()
        return [pid for pid, start in seen.items() if pid in table and table[pid][1] == start]

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._roots:
                    self._thread = None
                    return
            self.sample()
            time.sleep(_LINEAGE_POLL_S)


LINEAGE = _Lineage()


def _stop_pids(pids: list[int]) -> int:
    """SIGTERM, up to five seconds to exit, then SIGKILL: cleanup of processes whose command has ended."""
    pids = [p for p in pids if p != os.getpid()]
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    waited = 0
    while waited < 50:
        if not [pid for pid in pids if _alive(pid)]:
            return len(pids)
        time.sleep(0.1)
        waited += 1
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    release_leaked_shm()
    return len(pids)


def reap_lineage(root: int) -> int:
    """Stop whatever a tracked command started that is still running; returns how many."""
    if os.name != "posix":
        return 0
    left = LINEAGE.release(root)
    return _stop_pids(left) if left else 0


def reap_marked(marker: str) -> int:
    """Stop every process still carrying this launch's marker; the launch itself has already ended, so
    this is cleanup, never a deadline. Returns how many processes were found."""
    if os.name != "posix" or not marker:
        return 0
    pids = _marked_pids(marker)
    if not pids:
        return 0
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    waited = 0
    while waited < 50:  # up to five seconds to exit, then SIGKILL
        alive = [pid for pid in pids if _alive(pid)]
        if not alive:
            return len(pids)
        time.sleep(0.1)
        waited += 1
    # Recheck ownership after the grace period. A PID can have been reused.
    for pid in _marked_pids(marker):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    release_leaked_shm()  # what a killed database left behind
    return len(pids)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:  # a zombie is gone for our purposes
        waited, _ = os.waitpid(pid, os.WNOHANG)
        return waited == 0
    except ChildProcessError:
        return True
    except OSError:
        return True


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    """Stop a check and descendants after explicit cancellation."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
        proc.wait()
    except OSError:
        pass


class _BoundedStream:
    """Drain a subprocess pipe without retaining unbounded candidate output."""

    def __init__(self, stream, limit: int | None = _MAX_CAPTURE_CHARS):
        self._stream = stream
        self._limit = limit
        self._parts: list[str] = []
        self._size = 0
        self.seen = 0  # every character ever read, kept or not: output is progress
        self.truncated = False
        self._thread = threading.Thread(target=self._drain, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def join(self) -> str:
        self._thread.join()
        return "".join(self._parts)

    def _drain(self) -> None:
        try:
            # Whatever is available, as it arrives: a text read(n) waits for n characters or the end, so
            # a command printing a line a second looked silent until it exited (the progress rule
            # stopped one mid-run).
            import codecs
            decoder = codecs.getincrementaldecoder(getattr(self._stream, "encoding", None) or "utf-8")("replace")
            fd = self._stream.fileno()
            while True:
                raw = os.read(fd, 64 * 1024)
                chunk = decoder.decode(raw, final=not raw)
                if not raw and not chunk:
                    break
                if not chunk:
                    continue
                # The universal-newline translation the text pipe did (\r\n and \r become \n).
                chunk = chunk.replace("\r\n", "\n").replace("\r", "\n")
                self.seen += len(chunk)
                self._parts.append(chunk)
                self._size += len(chunk)
                while self._limit is not None and self._size > self._limit and self._parts:
                    excess = self._size - self._limit
                    first = self._parts[0]
                    if len(first) <= excess:
                        self._parts.pop(0)
                        self._size -= len(first)
                    else:
                        self._parts[0] = first[excess:]
                        self._size -= excess
                    self.truncated = True
        finally:
            self._stream.close()


def execute(
    argv: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    capture_limit: int | None = _MAX_CAPTURE_CHARS,
    reap_escaped: bool = True,
    stall_after_s: float | None = None,
    expected_s: float | None = None,
    stop_if=None,
) -> CommandResult:
    """Run one trusted check until completion or explicit cancellation.

    ``capture_limit`` bounds what is kept of each stream (the tail): right for a check's log, which a
    person reads. ``None`` keeps everything: for output the harness parses (``exec.run``), where a cut
    is a wrong answer, not a shorter one.

    ``reap_escaped`` marks the command's environment (``LAUNCH_MARKER``) and, once it ends, stops
    anything it started that left its process group. The harness's own short commands (git, gh)
    through ``exec.run`` skip the scan.

    ``stall_after_s`` applies the progress rule: the command (and everything it started) is stopped and
    reported ``stalled`` once it has written no output and used next to no CPU for that long. It is
    never a limit on how long working code may run; it is for commands an agent wrote, which the
    harness must not wait on forever when they block (``swarm_measure``).

    ``expected_s`` is how long this command may take given how long it has taken before (a multiple of its
    own history, never a fixed number for every command): past it the command and everything it started
    are stopped and reported ``overran``. A check that usually takes seconds and is still running minutes
    later is hung; one that usually takes minutes gets minutes. Without history there is none.

    ``stop_if`` is the caller's bound on what the command produces, asked every half second: a non-empty reason
    stops the command and everything it started, and the result carries it as ``limited``. TLC's state graph is
    held to the transitions the harness can replay (common/formal.py), not left to fill the disk and memory."""
    started = time.monotonic()
    # Shared memory a killed database left behind is released before every command, not only after one: a
    # process killed with SIGKILL still holds its segment for a moment after the kill, so a release right after it
    # found nothing to free, and 21 segments leaked again in one run (run R047) until no database could start.
    release_leaked_shm()
    marker = ""
    scratch = ""
    if reap_escaped:
        marker = new_launch_marker()
        # A temporary folder of the command's own, removed when it ends: a QA test that made a folder in TMPDIR on
        # every run and never removed it left 51,831 of them in the shared /tmp/claude-501 (run R122).
        scratch = tempfile.mkdtemp(prefix="cc-cmd-")
        env = {**env, LAUNCH_MARKER: marker, "TMPDIR": scratch + os.sep, "TMP": scratch, "TEMP": scratch,
               "FACTORY_VITE_CACHE_ROOT": os.path.join(scratch, "vite")}
    from . import launch_guard
    guard = launch_guard.Guard(marker) if marker and os.name == "posix" else None
    try:
        if guard:
            guard.configure(env)
        proc = None
        for attempt, delay in enumerate((0.0, 0.1, 0.25, 0.5)):
            if delay:
                time.sleep(delay)
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=os.name == "posix",
                )
                break
            except OSError as exc:
                if exc.errno not in _TRANSIENT_SPAWN_ERRNOS or attempt == 3:
                    raise
        assert proc is not None
        if marker and os.name == "posix":
            LINEAGE.watch(proc.pid)
        stdout_stream = _BoundedStream(proc.stdout, capture_limit)
        stderr_stream = _BoundedStream(proc.stderr, capture_limit)
        stdout_stream.start()
        stderr_stream.start()
        stalled, finished, overran = threading.Event(), threading.Event(), threading.Event()
        if expected_s:
            threading.Thread(target=_watch_budget, daemon=True,
                             args=(proc, marker, float(expected_s), overran, finished)).start()
        limit_reason = watch_process(proc, marker, [stdout_stream, stderr_stream], stop_if, stall_after_s, stalled, finished)
        try:
            proc.wait()
            finished.set()
            _reap_leftovers(proc)
            if marker:
                reap_marked(marker)
                reap_lineage(proc.pid)
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
            stdout, stderr = stdout_stream.join(), stderr_stream.join()
            if stalled.is_set():
                stderr += (f"\n[harness] stopped: no output and next to no CPU for {float(stall_after_s):.0f} s "
                           "(the command and everything it started were idle; it was waiting on something "
                           "that never came)\n")
            elif limit_reason:
                stderr += f"\n[harness] stopped: {limit_reason[0]}\n"
            elif overran.is_set():
                stderr += (f"\n[harness] stopped after {float(expected_s):.0f} s, far past how long this command has "
                           "taken before: it is hung (a server, socket or child it never closed, a port another run "
                           "holds, a wait with no bound), not slow\n")
            stopped = stalled.is_set() or overran.is_set() or bool(limit_reason)
            return CommandResult(argv, (proc.returncode or 0) if not stopped else (proc.returncode or 1),
                                 stdout, stderr, round(time.monotonic() - started, 3),
                                 output_truncated=stdout_stream.truncated or stderr_stream.truncated,
                                 stalled=stalled.is_set(), overran=overran.is_set(),
                                 limited=limit_reason[0] if limit_reason else "")
        except KeyboardInterrupt:
            finished.set()
            _terminate_process_group(proc)
            if marker:
                reap_marked(marker)
                reap_lineage(proc.pid)
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
            stdout, stderr = stdout_stream.join(), stderr_stream.join()
            return CommandResult(argv, 130, stdout, stderr,
                                 round(time.monotonic() - started, 3), cancelled=True,
                                 output_truncated=stdout_stream.truncated or stderr_stream.truncated)
    finally:
        if guard:
            guard.close()


def probe(argv: list[str], *, cwd: str, env: dict[str, str]) -> dict[str, str | int | bool]:
    """Return executable evidence without treating an unavailable runtime as code failure."""
    executable = executable_for(argv, cwd=cwd, env=env)
    if not executable:
        return {"available": False, "reason": f"executable not found: {argv[0]}"}
    try:
        result = execute(argv, cwd=cwd, env=env)
    except OSError as exc:
        return {"available": False, "executable": executable, "reason": str(exc)}
    output = (result.stdout or result.stderr).strip().replace("\n", " ")
    return {"available": result.passed, "executable": executable, "exitCode": result.exit_code,
            "version": output[:500], "reason": "" if result.passed else output[:500]}


def check_argv(command: str) -> list[str]:
    """The argv of a check command: one line, no shell operators (a script carries the rest)."""
    argv = shlex.split(str(command or ""))
    if not argv:
        raise ValueError("empty check command")
    bad = [t for t in argv if t in ("|", "||", "&&", ";", ">", ">>", "<", "&")]
    if bad:
        raise ValueError(f"shell operator {bad[0]!r} in a check command; put the steps in a script")
    return argv


# The lines that say why a check or test failed. One that prints its reason first and its logs after lost the reason to a
# keep-the-tail cut: run R085's platform-server printed "FAIL: <why>" and then 6 KB of fake GitHub state. Every
# output the build and QA keep goes through failure_output, so the two cannot drift apart again (QA RCA, 2026-11-30).
import re as _re
_CAUSE = _re.compile(r"^\s*(FAIL\b|FAIL:|FAILED\b|not ok\b|--- FAIL|panic:|\w*Error\b|AssertionError|Traceback|NOT RUN:)")


def cause_lines(out: str, limit: int = 10) -> list[str]:
    return [line[:400] for line in str(out or "").splitlines() if _CAUSE.search(line)][:limit]


def failure_output(out: str, failed: bool, keep: int = 3000) -> str:
    """The tail of ``out`` within ``keep`` characters; for a failure, its cause lines first when the tail lost them."""
    out = str(out or "")
    tail = out[-keep:]
    if not failed:
        return tail
    missing = [line for line in cause_lines(out) if line not in tail]
    if not missing:
        return tail
    head = "\n".join(missing) + "\n…\n"
    return head + out[-max(min(500, keep), keep - len(head)):]

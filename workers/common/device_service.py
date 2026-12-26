"""App UI checks on devices, as a host service: an iOS simulator, an Android emulator or an Electron window.

The agent sandbox cannot boot a simulator (CoreSimulator is a launchd service), start an emulator (it needs the
hypervisor) or open an Electron window, for the same reason it cannot launch a browser (common/browser_service).
So, like the browser, the device is a host service over loopback: a session or a check run calls

    .cc-cache/bin/device ios --scheme App [--project App.xcodeproj | --workspace App.xcworkspace] [--only-testing T]
    .cc-cache/bin/device android [--dir android] [--module app] [--avd NAME]
    .cc-cache/bin/device flutter --platform ios|android [--dir app] [--target integration_test/app_test.dart]
    .cc-cache/bin/device electron .cc/checks/<name>.mjs [--main main.js]
    .cc-cache/bin/deps gradle [--dir android-app] [:app:assembleDebug ...]
    .cc-cache/bin/deps maven [--dir server]

and the service runs that one fixed job on the host, in that tree, and answers with its output and exit code:

* ios: a simulator of its own (``simctl create``), ``xcodebuild test`` against it with the build output in the
  tree (``-derivedDataPath .cc-cache/DerivedData``), the simulator deleted afterwards;
* android: an emulator of its own (``-read-only``, so several run at once, on a free port), the instrumented
  tests (``gradlew connectedDebugAndroidTest``) against it, the emulator stopped afterwards;
* gradle / maven (`deps`): the project's dependencies fetched on the host into the tree's own caches
  (``.cc-cache/gradle``, ``.cc-cache/m2``), so a session builds offline from them. Inside the sandbox the JVM
  cannot download: the sandbox reaches the network only through a proxy set in environment variables, which Java
  does not read (run R303's Android app never compiled in three rounds, its cache holding only a spike's
  artifacts);
* electron: Playwright's Electron driver launches the tree's Electron on its main entry and hands the
  scenario ``{app, page}`` (the first window), like PLAYWRIGHT_SCENARIO does for a page.

The service takes jobs only for a harness tree (it has ``.cc-cache``) and only with this host's token (in the
session's environment); it builds every command itself from the job's fields, never a shell line. One service
per host, started by whichever worker first needs it, as the browser server is. A job is held to the expected
duration of its kind (common/check_execution), never waited on forever.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import csf_home

HOME = os.environ.get("CONDUCTOR_DEVICE_HOME") or csf_home.cache("devices")
STATE = os.path.join(HOME, "server.json")
CLIENT_REL = os.path.join(".cc-cache", "bin", "device")
DEPS_REL = os.path.join(".cc-cache", "bin", "deps")  # the same client, named for what it does there
DRIVERS = ("ios", "android", "flutter", "electron", "gradle", "maven")
EXPECTED_S = {"ios": 1200, "android": 900, "flutter": 1200, "electron": 300}  # no longer applied: see _run
STALL_S = 300  # the progress rule for a device job, as for a check (swarm/tasks.py STALL_AFTER_S)
NEEDS = {"ios", "android", "electron", "flutter", "react-native", "jvm"}  # the packs that use the service
# A running service is reused only while it runs this module's code with the caller's Android and Xcode settings.
# One started at 15:26 by a process without ANDROID_SDK_ROOT served every later run; run R276's Android check
# failed four rounds in a row with "No such file or directory: 'emulator'" (2026-11-22).
_SIGNATURE_ENV = ("ANDROID_SDK_ROOT", "ANDROID_AVD_HOME", "DEVELOPER_DIR", "FACTORY_WORKER_POLICY", "CONDUCTOR_DEVICE_HOME",
                  "WORKER_DOMAINS", "WORKER_DRAIN_SHARED", "GRADLE_USER_HOME", "HOME")
RETIRE_CHECK_S = 15.0  # how often a replaced service looks whether its last job is done (a polling interval)
_ELECTRON_RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "electron_scenario.mjs")

CLIENT = r'''#!/usr/bin/env python3
"""device ios|android|flutter|electron ...: an app UI check on a device the harness runs on the host;
deps gradle|maven ...: a JVM project's dependencies fetched on the host into this tree's caches (common/device_service.py)."""
import json, os, sys, threading, time, urllib.request
url, token = os.environ.get("DEVICE_SERVICE", ""), os.environ.get("DEVICE_TOKEN", "")
if not url:
    sys.stderr.write("device: this host has no device service (DEVICE_SERVICE is not set)\n"); sys.exit(127)
args = sys.argv[1:]
if not args or args[0] not in ("ios", "android", "flutter", "electron", "gradle", "maven"):
    sys.stderr.write(__doc__ + "\n"); sys.exit(2)
job = {"driver": args[0], "tree": os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")),
       "cwd": os.getcwd(), "args": args[1:]}
req = urllib.request.Request(url + "/run", data=json.dumps(job).encode(), method="POST",
                             headers={"Content-Type": "application/json", "X-Device-Token": token})
# A job may wait for a free device and then run for minutes: a line a minute says so, so the check running this is
# never taken for one that stalled (the harness stops a check with no output and no CPU for five minutes).
started, done = time.time(), threading.Event()
def _beat():
    while not done.wait(60):
        sys.stderr.write(f"device: the {args[0]} job is still running ({int(time.time() - started)} s)\n"); sys.stderr.flush()
threading.Thread(target=_beat, daemon=True).start()
try:
    # Straight to loopback: never through the sandbox's network proxy (HTTP_PROXY is set in a session).
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req) as r:
        out = json.load(r)
except Exception as e:
    sys.stderr.write(f"device: the device service did not answer: {e}\n"); sys.exit(1)
sys.stdout.write(out.get("stdout") or ""); sys.stderr.write(out.get("stderr") or "")
sys.exit(int(out.get("exit", 1)))
'''


# ---------------------------------------------------------------- the harness side: start it, hand it to sessions
def _read_state() -> dict:
    try:
        with open(STATE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _alive(state: dict) -> bool:
    pid, port = int(state.get("pid") or 0), int(state.get("port") or 0)
    if not pid or not port:
        return False
    try:
        os.kill(pid, 0)
        with socket.create_connection(("127.0.0.1", port)):  # loopback: answered at once, no wait needed
            return True
    except OSError:
        return False


def signature(env: dict | None = None) -> str:
    """What a service is started with: this module's code and the settings the device tools are found by."""
    env = os.environ if env is None else env
    h = hashlib.sha256(open(os.path.abspath(__file__), "rb").read())
    with open(os.path.join(os.path.dirname(__file__), "jvm_profile.py"), "rb") as profile:
        h.update(profile.read())
    for k in _SIGNATURE_ENV:
        h.update(f"{k}={env.get(k, '')}\0".encode())
    return h.hexdigest()[:16]


def ensure(tree: str, packs: list[str]) -> dict:
    """``{DEVICE_SERVICE, DEVICE_TOKEN}`` for the packs that check an app on a device, with the ``device`` command
    written into the tree; {} for every other run (nothing is started)."""
    if not NEEDS & set(packs or []):
        return {}
    try:
        os.makedirs(HOME, exist_ok=True)
        with open(os.path.join(HOME, ".lock"), "a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            state = _read_state()
            # A service started from older code or other settings is replaced, never stopped: it finishes the jobs
            # it holds and then exits by itself (serve), so no run's device job is cut short.
            if not _alive(state) or state.get("signature") != signature():
                state = _start()
        _install_client(tree)
    except OSError:
        return {}
    return {"DEVICE_SERVICE": f"http://127.0.0.1:{state['port']}", "DEVICE_TOKEN": state["token"]} if state else {}


def _install_client(tree: str) -> None:
    for rel in (CLIENT_REL, DEPS_REL):
        path = os.path.join(tree, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if open(path, encoding="utf-8").read() == CLIENT:
                continue
        except OSError:
            pass
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(CLIENT)
        os.chmod(path, 0o755)


def _start() -> dict:
    token = secrets.token_hex(16)
    from common import check_execution
    # Detached: a long-lived service started as a poller's child would keep that worker generation draining forever.
    pid = check_execution.start_detached([sys.executable, os.path.abspath(__file__), "serve", token, signature()],
                                         os.path.join(HOME, "server.log"),
                                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    while _pid_alive(pid):
        state = _read_state()
        if state.get("pid") == pid and _alive(state):
            return state
        time.sleep(0.2)
    return {}


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- the service: one fixed job per request
def _flag(args: list[str], name: str, default: str = "") -> str:
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


def _inside(tree: str, path: str) -> str:
    """``path`` (relative to the tree) resolved, or a ValueError when it leaves the tree."""
    full = os.path.realpath(os.path.join(tree, path))
    if full != tree and not full.startswith(tree + os.sep):
        raise ValueError(f"{path} is outside the tree")
    return full


def _cmd(argv: list[str]):
    """A short host command (simctl, adb, emulator -list-avds) through the harness's shared runner."""
    from common.exec import run
    return run(argv, check=False)


def _run(argv: list[str], tree: str, env: dict, expected_s: float):
    """A device job runs until it finishes, or until it is blocked: no output and next to no CPU for ``STALL_S`` (the
    progress rule). ``expected_s`` was a fixed deadline per platform (AGENTS.md Conductor Timeout Policy); it is kept in
    the signature for the callers and not applied."""
    from common import check_execution
    return check_execution.execute(argv, cwd=tree, env=env, stall_after_s=STALL_S)


class DeviceUnavailable(RuntimeError):
    """This host cannot give the job a device (no simulator runtime, no virtual device): said, never waited on."""


# ── warm devices ─────────────────────────────────────────────────────────────────────────────────────────────────
# A device is booted once and handed from job to job, wiped in between (the apps a job installed removed; on iOS its
# privacy grants and keychain reset too), instead of created, booted and thrown away by every job: a fresh simulator
# took 101 s to boot, longer than most of the tests it ran, and run R024's measurement booted three emulators and a
# simulator at once (load 141 on 18 cores). How many jobs use devices AT ONCE is bounded per platform; the others wait
# for a free device (the client says so every minute, so a check waiting for one is never taken for stalled).
DEVICES_AT_ONCE = max(1, min(4, (os.cpu_count() or 4) // 6))
DEVICE_REFUSED = 78            # the exit code a job gets when a build measurement asked for it
REFUSED_MARK = "[end-to-end]"  # and the words that say so
# Non-smoke checks share the dependency service with device jobs. Bind permission to
# this checkout and this invocation. A prefix alone must never authorize a host build.
BUILD_TOKEN_PREFIX = "build-measurement:"


def build_token(secret: str, tree: str, nonce: str) -> str:
    data = (nonce + "\0" + os.path.realpath(tree)).encode()
    mac = hmac.digest(secret.encode(), data, "sha256").hex()
    return f"{BUILD_TOKEN_PREFIX}{nonce}:{mac}"


def _refused_path(token: str) -> str:
    return os.path.join(HOME, "refused", hashlib.sha256(token.encode()).hexdigest()[:32])


def _record_failure(token: str, reason: str) -> None:
    path = _refused_path(token)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(reason)


def take_failure(token: str) -> str:
    """Even a wrapper swallowing the exit code cannot turn a refused job into a pass."""
    path = _refused_path(token)
    try:
        with open(path, encoding="utf-8") as f:
            reason = f.read()
        os.unlink(path)
        return reason or "device operation refused"
    except FileNotFoundError:
        return ""


_SLOTS = {"ios": threading.BoundedSemaphore(DEVICES_AT_ONCE), "android": threading.BoundedSemaphore(DEVICES_AT_ONCE)}
_POOL_LOCK = threading.Lock()
_WARM: dict[tuple, list[dict]] = {}
POOL_PREFIX = "cc-pool-"  # a pooled simulator's name: cc-pool-<service pid>-<hex>
EMULATORS_STATE = os.path.join(HOME, "emulators.json")  # the pooled emulators and the service that owns them


def _take(key: tuple, alive) -> dict | None:
    """A warm device for ``key`` that is still up, or None."""
    while True:
        with _POOL_LOCK:
            warm = _WARM.get(key) or []
            entry = warm.pop() if warm else None
        if entry is None:
            return None
        if alive(entry):
            return entry
        _DROP[key[0]](entry)


def _give(key: tuple, entry: dict) -> None:
    """A wiped device back to the pool, unless the pool already holds as many as can run at once."""
    with _POOL_LOCK:
        warm = _WARM.setdefault(key, [])
        if len(warm) < DEVICES_AT_ONCE:
            warm.append(entry)
            return
    _DROP[key[0]](entry)


def drop_all() -> None:
    """Every warm device thrown away: the service is replaced, or ends."""
    with _POOL_LOCK:
        entries = [(k[0], e) for k, warm in _WARM.items() for e in warm]
        _WARM.clear()
    for platform, entry in entries:
        _DROP[platform](entry)


def _ios_kind(args: list[str]) -> tuple[str, str]:
    """The simulator a job asks for: the newest model matching ``--device`` (default iPhone) that the newest iOS
    runtime runs, as ``(device type, runtime)``."""
    got = _cmd(["xcrun", "simctl", "list", "-j", "devicetypes", "runtimes"])
    if got.code != 0:
        raise DeviceUnavailable("this host has no iOS Simulator (Xcode with a simulator runtime is needed)")
    listing = json.loads(got.stdout)
    runtimes = [r for r in listing.get("runtimes", []) if r.get("isAvailable") and r.get("platform", "iOS") == "iOS"]
    if not runtimes:
        raise DeviceUnavailable("this host has no iOS Simulator runtime")
    want = _flag(args, "--device", "iPhone")
    runtime = runtimes[-1]
    # A model the runtime runs, the newest of them: the last matching name in the full list was an iPhone 6s Plus, which
    # iOS 26.5 refuses ("Incompatible device"), and the runtime's own list is not in age order either.
    supported = {str(t.get("identifier")) for t in runtime.get("supportedDeviceTypes") or []}
    types = [t for t in listing.get("devicetypes", []) if want.lower() in str(t.get("name", "")).lower()
             and (not supported or str(t.get("identifier")) in supported)]
    if not types:
        raise DeviceUnavailable(f"no simulator device type matching {want!r} runs on {runtime.get('name')}")
    newest = max(types, key=lambda t: (int(t.get("minRuntimeVersion") or 0), str(t.get("name"))))
    return str(newest["identifier"]), str(runtime["identifier"])


def _new_simulator(dtype: str, runtime: str) -> dict:
    made = _cmd(["xcrun", "simctl", "create", f"{POOL_PREFIX}{os.getpid()}-{secrets.token_hex(3)}", dtype, runtime])
    if made.code != 0:
        raise DeviceUnavailable(f"could not create a simulator: {made.stderr.strip()[:300]}")
    udid = made.stdout.strip()
    # Booted before it is handed over: `xcodebuild test` boots a simulator itself, but `flutter test -d` sees only one
    # that is running ("No supported devices found", the first Flutter run on iOS). bootstatus -b returns once the
    # simulator has finished booting.
    booted = _cmd(["xcrun", "simctl", "bootstatus", udid, "-b"])
    if booted.code != 0:
        _drop_simulator({"id": udid})
        raise DeviceUnavailable(f"the simulator did not boot: {(booted.stderr or booted.stdout).strip()[-300:]}")
    return {"id": udid}


def _simulator_booted(entry: dict) -> bool:
    got = _cmd(["xcrun", "simctl", "list", "-j", "devices"])
    try:
        devices = [d for ds in json.loads(got.stdout).get("devices", {}).values() for d in ds]
    except ValueError:
        return False
    return any(d.get("udid") == entry["id"] and d.get("state") == "Booted" for d in devices)


def _simulator_user_apps(udid: str) -> list[str]:
    """The bundle ids of the apps installed on the simulator (its system apps are elsewhere)."""
    import glob
    import plistlib
    root = os.path.expanduser(f"~/Library/Developer/CoreSimulator/Devices/{udid}/data/Containers/Bundle/Application")
    ids = []
    for info in glob.glob(os.path.join(root, "*", "*.app", "Info.plist")):
        try:
            with open(info, "rb") as fh:
                ids.append(str(plistlib.load(fh).get("CFBundleIdentifier") or ""))
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
    return sorted({i for i in ids if i})


def _wipe_simulator(entry: dict) -> bool:
    """The next job starts from what a fresh simulator has: no app of an earlier job, no permission it was given, no
    keychain item it stored. False when that cannot be made sure of: the simulator is thrown away instead."""
    udid = entry["id"]
    ok = all(_cmd(["xcrun", "simctl", "uninstall", udid, bundle]).code == 0 for bundle in _simulator_user_apps(udid))
    ok = ok and _cmd(["xcrun", "simctl", "privacy", udid, "reset", "all"]).code == 0
    ok = ok and _cmd(["xcrun", "simctl", "keychain", udid, "reset"]).code == 0
    return ok and not _simulator_user_apps(udid)


def _drop_simulator(entry: dict) -> None:
    _cmd(["xcrun", "simctl", "shutdown", entry["id"]])
    _cmd(["xcrun", "simctl", "delete", entry["id"]])


@contextlib.contextmanager
def _ios_simulator(args: list[str]):
    """A booted simulator for this job alone, warm from the pool when one is free: its UDID."""
    dtype, runtime = _ios_kind(args)
    key = ("ios", dtype, runtime)
    with _SLOTS["ios"]:
        entry = _take(key, _simulator_booted) or _new_simulator(dtype, runtime)
        try:
            yield entry["id"]
        finally:
            if _wipe_simulator(entry):
                _give(key, entry)
            else:
                _drop_simulator(entry)


def _ios(tree: str, args: list[str], env: dict) -> tuple[int, str, str]:
    scheme = _flag(args, "--scheme")
    if not scheme:
        return 2, "", "device ios: --scheme is required\n"
    try:
        with _ios_simulator(args) as udid:
            argv = ["xcodebuild", "test", "-scheme", scheme, "-destination", f"id={udid}",
                    "-derivedDataPath", _inside(tree, ".cc-cache/DerivedData")]
            for flag in ("--project", "--workspace"):
                if _flag(args, flag):
                    argv += [flag[1:], _inside(tree, _flag(args, flag))]
            if _flag(args, "--only-testing"):
                argv.append(f"-only-testing:{_flag(args, '--only-testing')}")
            r = _run(argv, tree, env, EXPECTED_S["ios"])
            return r.exit_code, r.stdout, r.stderr
    except DeviceUnavailable as e:
        return 1, "", f"device ios: {e}\n"


def _free_emulator_port() -> int:
    for port in range(5554, 5682, 2):  # an emulator takes a console port and the next one
        try:
            for p in (port, port + 1):
                with socket.socket() as s:
                    s.bind(("127.0.0.1", p))
            return port
        except OSError:
            continue
    raise RuntimeError("no free emulator port")


def _emulators_state() -> list[dict]:
    try:
        with open(EMULATORS_STATE, encoding="utf-8") as fh:
            return list(json.load(fh))
    except (OSError, ValueError):
        return []


def _save_emulators(entries: list[dict]) -> None:
    tmp = EMULATORS_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(entries, fh)
    os.replace(tmp, EMULATORS_STATE)


def _new_emulator(avd: str) -> dict:
    port = _free_emulator_port()
    serial = f"emulator-{port}"
    from common import check_execution
    emu = subprocess.Popen(["emulator", "-avd", avd, "-port", str(port), "-no-window", "-no-snapshot", "-no-audio",
                            "-read-only"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                           start_new_session=True, env=check_execution.inherited_environment())
    entry = {"id": serial, "pid": emu.pid, "proc": emu}
    with _POOL_LOCK:
        _save_emulators([e for e in _emulators_state() if e.get("pid") != emu.pid]
                        + [{"serial": serial, "pid": emu.pid, "owner": os.getpid()}])
    _cmd(["adb", "-s", serial, "wait-for-device"])
    _clear_forwards(serial)  # left by an earlier emulator on the same port
    while _cmd(["adb", "-s", serial, "shell", "getprop", "sys.boot_completed"]).stdout.strip() != "1":
        if emu.poll() is not None:
            _drop_emulator(entry)
            raise DeviceUnavailable(f"the emulator for {avd} exited (code {emu.returncode}) before it booted")
        time.sleep(1)
    return entry


def _clear_forwards(serial: str) -> None:
    """The adb server keeps port forwards per serial, past the emulator that made them: six stale ones for
    emulator-5554 made a Flutter test on it fail to start its Dart Development Service on alternate runs (2026-11-23)."""
    _cmd(["adb", "-s", serial, "forward", "--remove-all"])
    _cmd(["adb", "-s", serial, "reverse", "--remove-all"])


def _emulator_up(entry: dict) -> bool:
    proc = entry.get("proc")
    return (proc is None or proc.poll() is None) and \
        _cmd(["adb", "-s", entry["id"], "shell", "getprop", "sys.boot_completed"]).stdout.strip() == "1"


def _wipe_emulator(entry: dict) -> bool:
    """No app a job installed is left (the emulator is read-only: nothing it does reaches the virtual device)."""
    serial = entry["id"]
    _clear_forwards(serial)
    listed = _cmd(["adb", "-s", serial, "shell", "pm", "list", "packages", "-3"])
    if listed.code != 0:
        return False
    packages = [line.split(":", 1)[1].strip() for line in listed.stdout.splitlines() if line.startswith("package:")]
    return all(_cmd(["adb", "-s", serial, "uninstall", p]).code == 0 for p in packages)


def _drop_emulator(entry: dict) -> None:
    _cmd(["adb", "-s", entry["id"], "emu", "kill"])
    pid = int(entry.get("pid") or 0)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except OSError:
            break
        proc = entry.get("proc")
        if proc is not None:
            waited = 0
            while proc.poll() is None and waited < 50:  # a polling interval: five seconds for TERM, then KILL
                time.sleep(0.1)
                waited += 1
            if proc.poll() is not None:
                break
    with _POOL_LOCK:
        _save_emulators([e for e in _emulators_state() if e.get("pid") != pid])


_DROP = {"ios": _drop_simulator, "android": _drop_emulator}


@contextlib.contextmanager
def _android_emulator(args: list[str]):
    """A booted emulator for this job alone (``-read-only``, so several run at once), warm from the pool when one is
    free: its serial."""
    avd = _flag(args, "--avd") or next(iter(_cmd(["emulator", "-list-avds"]).stdout.split()), "")
    if not avd:
        raise DeviceUnavailable("this host has no Android virtual device (create one with avdmanager)")
    key = ("android", avd)
    with _SLOTS["android"]:
        entry = _take(key, _emulator_up) or _new_emulator(avd)
        try:
            yield entry["id"]
        finally:
            if _wipe_emulator(entry):
                _give(key, entry)
            else:
                _drop_emulator(entry)


def clear_orphans() -> list[str]:
    """Devices a service that is gone left behind: pooled simulators and emulators whose owning service no longer
    runs. A live service's devices (one being replaced finishes its jobs first) are left alone."""
    gone = []
    def dead(pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return False
        except OSError:
            return True
    got = _cmd(["xcrun", "simctl", "list", "-j", "devices"])
    try:
        devices = [d for ds in json.loads(got.stdout).get("devices", {}).values() for d in ds] if got.code == 0 else []
    except ValueError:
        devices = []
    for d in devices:
        name = str(d.get("name") or "")
        if name.startswith(POOL_PREFIX):
            owner = name[len(POOL_PREFIX):].split("-", 1)[0]
            if owner.isdigit() and int(owner) != os.getpid() and dead(int(owner)):
                _drop_simulator({"id": d.get("udid")})
                gone.append(name)
    for e in _emulators_state():
        if int(e.get("owner") or 0) != os.getpid() and dead(int(e.get("owner") or 0)):
            _drop_emulator({"id": e.get("serial"), "pid": e.get("pid")})
            gone.append(str(e.get("serial")))
    return gone


def _android(tree: str, args: list[str], env: dict) -> tuple[int, str, str]:
    module = _flag(args, "--module", "app")
    if not module.replace("-", "").replace("_", "").isalnum():
        return 2, "", f"device android: {module!r} is not a module name\n"
    # The Android project may live in a folder of the tree (`--dir android`); its gradlew is looked for before an
    # emulator boots. Run R303's app kept its project in android/ and every job booted an emulator, then failed
    # on the missing <tree>/gradlew.
    where = _flag(args, "--dir", ".")
    project = _inside(tree, where)
    gradlew = os.path.join(project, "gradlew")
    if not os.path.isfile(gradlew):
        return 1, "", (f"device android: no gradlew in {where!r}: name the Android project's folder with --dir "
                       "(the folder holding gradlew and settings.gradle)\n")
    try:
        with _android_emulator(args) as serial:
            # Through sh: gradlew is a shell script, and a tree may hold it without its executable bit (run R303
            # committed android/gradlew as 100644, and running it directly was "Permission denied").
            r = _run(["/bin/sh", gradlew, f":{module}:connectedDebugAndroidTest"], project, {**env, "ANDROID_SERIAL": serial},
                     EXPECTED_S["android"])
            return r.exit_code, r.stdout, r.stderr
    except DeviceUnavailable as e:
        return 1, "", f"device android: {e}\n"


def _flutter(tree: str, args: list[str], env: dict) -> tuple[int, str, str]:
    """A Flutter app's integration tests (``flutter test integration_test/…``) on a simulator or an emulator of the
    job's own. The Flutter pack named `device ios` / `device android` for this, but those run only native projects
    (xcodebuild, gradlew): a Flutter app's UI was never driven on a device."""
    platform = _flag(args, "--platform", "android")
    if platform not in ("ios", "android"):
        return 2, "", "device flutter: --platform is ios or android\n"
    where = _flag(args, "--dir", ".")  # the Flutter app's folder in the tree (its pubspec.yaml), like `device android`
    project = _inside(tree, where)
    if not os.path.isfile(os.path.join(project, "pubspec.yaml")):
        return 1, "", f"device flutter: no pubspec.yaml in {where!r}: name the Flutter app's folder with --dir\n"
    target = _flag(args, "--target", "integration_test")
    _inside(project, target)
    flutter = shutil.which("flutter")
    if not flutter:
        return 1, "", "device flutter: this host has no Flutter SDK\n"
    try:
        with (_ios_simulator(args) if platform == "ios" else _android_emulator(args)) as device:
            r = _run([flutter, "test", target, "-d", device], project, env, EXPECTED_S["flutter"])
            return r.exit_code, r.stdout, r.stderr
    except DeviceUnavailable as e:
        return 1, "", f"device flutter: {e}\n"


# Resolves every resolvable configuration of every project, without compiling anything: a fetch must not stop at the
# app's first compile error (run R303's tree failed in :alarmcore:compileKotlin, so nothing after it was fetched).
_RESOLVE_INIT = """def authFailure = { Throwable failure ->
    while (failure != null) {
        if ((failure.message ?: "") =~ /(?i)(status code (401|403)|401 unauthorized|403 forbidden|(username|password) must not be null)/) return true
        failure = failure.cause
    }
    return false
}
gradle.allprojects { p ->
    p.tasks.register("ccResolveDependencies") {
        notCompatibleWithConfigurationCache("reads every configuration of its project")
        doLast {
            (p.buildscript.configurations + p.configurations).findAll { it.canBeResolved }.each { c ->
                def failures
                try { failures = c.incoming.artifactView { it.lenient(true) }.artifacts.failures }
                catch (Exception e) {
                    if (!authFailure(e)) logger.lifecycle("ccResolveDependencies: ${p.path} ${c.name}: ${e.message}")
                    failures = [e]
                }
                if (failures.any(authFailure)) {
                    throw new GradleException("Repository authentication failed for ${p.path} ${c.name}. Check the worker's Gradle profile.")
                }
            }
        }
    }
}
"""
_TASK = re.compile(r"^:?[A-Za-z0-9_.-]+(:[A-Za-z0-9_.-]+)*$")
FETCH_STALL_S = 300  # the progress rule: a fetch with no output and next to no CPU for this long is stopped
_KEEP_OUTPUT = 20000  # the end of a fetch's output is what says what failed


def _fetch(argv: list[str], cwd: str, env: dict):
    """A dependency fetch has no expected duration (a cold cache downloads hundreds of megabytes): only the progress
    rule applies, as for a check."""
    from common import check_execution
    return check_execution.execute(argv, cwd=cwd, env=env, stall_after_s=FETCH_STALL_S)


def _gradle(tree: str, args: list[str], env: dict) -> tuple[int, str, str]:
    """``deps gradle [--dir D] [task ...]``: on the host, with the network and Gradle's home in the tree's cache, every
    project's dependencies are resolved, and the named tasks run (``--continue``) for what only running them fetches
    (an Android build's tools). An offline build then finds them all."""
    where = _flag(args, "--dir", ".")
    project = _inside(tree, where)
    tasks = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] != "--dir")]
    bad = [t for t in tasks if not _TASK.match(t)]
    if bad:
        return 2, "", f"deps gradle: {bad[0]!r} is not a task name (name tasks like :app:assembleDebug)\n"
    wrapper = os.path.join(project, "gradlew")
    gradle = ["/bin/sh", wrapper] if os.path.isfile(wrapper) else ([shutil.which("gradle")] if shutil.which("gradle") else [])
    if not gradle:
        return 1, "", f"deps gradle: no gradlew in {where!r} and no Gradle on this host\n"
    if not any(os.path.isfile(os.path.join(project, f)) for f in ("settings.gradle", "settings.gradle.kts",
                                                                   "build.gradle", "build.gradle.kts")):
        return 1, "", f"deps gradle: no Gradle project in {where!r}: name its folder with --dir\n"
    from common import jvm_profile
    home = jvm_profile.gradle_home(tree)
    init = os.path.join(tree, ".cc-cache", "deps-resolve.gradle")
    with open(init, "w", encoding="utf-8") as fh:
        fh.write(_RESOLVE_INIT)
    r = _fetch([*gradle, "--init-script", init, "ccResolveDependencies", *tasks, "--continue", "--no-daemon",
                "--console=plain"], project, {**env, "GRADLE_USER_HOME": home})
    return r.exit_code, (r.stdout or "")[-_KEEP_OUTPUT:], (r.stderr or "")[-_KEEP_OUTPUT:]


def _maven(tree: str, args: list[str], env: dict) -> tuple[int, str, str]:
    """``deps maven [--dir D]``: ``dependency:go-offline`` on the host, into the tree's Maven repository."""
    where = _flag(args, "--dir", ".")
    project = _inside(tree, where)
    if not os.path.isfile(os.path.join(project, "pom.xml")):
        return 1, "", f"deps maven: no pom.xml in {where!r}: name the project's folder with --dir\n"
    wrapper = os.path.join(project, "mvnw")
    mvn = ["/bin/sh", wrapper] if os.path.isfile(wrapper) else ([shutil.which("mvn")] if shutil.which("mvn") else [])
    if not mvn:
        return 1, "", f"deps maven: no mvnw in {where!r} and no Maven on this host\n"
    from common import jvm_profile
    r = _fetch([*mvn, "-B", "dependency:go-offline", f"-Dmaven.repo.local={os.path.join(tree, '.cc-cache', 'm2')}"],
               project, {**env, "MAVEN_OPTS": jvm_profile.maven_options(tree)})
    return r.exit_code, (r.stdout or "")[-_KEEP_OUTPUT:], (r.stderr or "")[-_KEEP_OUTPUT:]


def _electron(tree: str, args: list[str], env: dict) -> tuple[int, str, str]:
    positional = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or not args[i - 1].startswith("--"))]
    if not positional:
        return 2, "", "device electron: name the scenario script (.cc/checks/<name>.mjs)\n"
    from common import browser_service
    if not browser_service.ensure():
        return 1, "", "device electron: this host has no Playwright (node and npm are needed)\n"
    node = shutil.which("node") or "node"
    r = _run([node, _ELECTRON_RUNNER, _inside(tree, positional[0]), _inside(tree, _flag(args, "--main", "."))], tree,
             {**env, "PLAYWRIGHT_MODULE": browser_service.MODULE}, EXPECTED_S["electron"])
    return r.exit_code, r.stdout, r.stderr


def handle(job: dict, token: str, sent_token: str) -> dict:
    """One job: check it, run it, answer ``{exit, stdout, stderr}``."""
    driver, tree = str(job.get("driver") or ""), os.path.realpath(str(job.get("tree") or ""))
    restricted = str(sent_token or "").startswith(BUILD_TOKEN_PREFIX)
    if restricted:
        nonce = sent_token[len(BUILD_TOKEN_PREFIX):].partition(":")[0]
        if not token or not secrets.compare_digest(sent_token, build_token(token, tree, nonce)):
            return {"exit": 1, "stderr": "device: invalid build token or checkout\n"}
        if driver not in ("gradle", "maven"):
            reason = "device operation refused during a non-smoke build check"
            _record_failure(sent_token, reason)
            return {"exit": DEVICE_REFUSED, "stderr": reason + "\n"}
    elif not secrets.compare_digest(str(sent_token or ""), token):
        return {"exit": 1, "stderr": "device: refused (not this host's token)\n"}
    if driver not in DRIVERS:
        return {"exit": 2, "stderr": f"device: unknown driver {driver!r}\n"}
    if not os.path.isdir(os.path.join(tree, ".cc-cache")):
        return {"exit": 1, "stderr": "device: refused (not a harness tree)\n"}
    from common import check_execution
    env = check_execution.inherited_environment()
    try:
        if driver in ("android", "flutter"):
            from common import jvm_profile
            env.update(GRADLE_USER_HOME=jvm_profile.gradle_home(tree), MAVEN_OPTS=jvm_profile.maven_options(tree))
        code, out, err = {"ios": _ios, "android": _android, "flutter": _flutter, "electron": _electron,
                          "gradle": _gradle, "maven": _maven}[driver](
            tree, [str(a) for a in job.get("args") or []], env)
    except (OSError, ValueError, RuntimeError) as e:
        code, out, err = 1, "", f"device {driver}: {e}\n"
    if restricted and code:
        _record_failure(sent_token, f"{driver} dependency preparation failed (exit {code}). " + err[-600:])
    return {"exit": code, "stdout": out, "stderr": err}


def serve(token: str, sig: str = "") -> None:
    import threading
    from common import check_execution
    # The SDK's emulator and platform-tools on PATH, from ANDROID_SDK_ROOT, whoever started the service.
    check_execution.install_runtime_environment()
    busy, guard = [0], threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            try:
                job = json.loads(body or b"{}")
            except ValueError:
                job = {}
            with guard:
                busy[0] += 1
            try:
                answer = json.dumps(handle(job, token, self.headers.get("X-Device-Token"))).encode()
            finally:
                with guard:
                    busy[0] -= 1
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"pid": os.getpid(), "port": server.server_address[1], "token": token, "signature": sig,
                   "startedAt": time.time()}, fh)
    os.replace(tmp, STATE)

    def retire() -> None:
        # Replaced by a newer service (ensure): exit once no job of ours is running, throwing its warm devices away.
        while True:
            time.sleep(RETIRE_CHECK_S)
            if _read_state().get("pid") != os.getpid() and busy[0] == 0:
                drop_all()
                server.shutdown()
                return
    threading.Thread(target=retire, name="retire", daemon=True).start()
    # Devices a service that is gone left behind (it was killed before it could throw them away).
    threading.Thread(target=clear_orphans, name="clear-orphans", daemon=True).start()
    server.serve_forever()


if __name__ == "__main__" and len(sys.argv) in (3, 4) and sys.argv[1] == "serve":
    serve(sys.argv[2], sys.argv[3] if len(sys.argv) == 4 else "")

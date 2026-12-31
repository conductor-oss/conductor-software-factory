"""The tools a QA run's suites need (common/qa.py), installed by the harness into its own cache.

Nothing is installed system-wide, and nothing into the code under test. The npm tools go next to the harness's
Playwright (``browser_service.HOME``): axe-core (accessibility), pixelmatch and pngjs (visual comparison),
fast-check (property and sequence tests), autocannon (load). The kit that every test imports
(``qa_kit.mjs``, ``QA_KIT``) is installed beside the scenario helper, where an agent's sandbox can read it.

A suite whose tool cannot be had is not run, and ``ensure`` says why: the report names it. It is never
skipped quietly.
"""
from __future__ import annotations

import fcntl
import logging
import os
import shutil
import threading

from . import browser_service
from .exec import run

from common import csf_home

log = logging.getLogger("coding-harness.qa-tools")

KIT = os.path.join(browser_service.HOME, "qa_kit.mjs")
_KIT_SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qa_kit.mjs")
MODULES = os.path.join(browser_service.HOME, "node_modules")
# What each suite's tests import through the kit.
NPM = {"functional": ("fast-check",), "chaos": ("fast-check",), "a11y": ("axe-core",), "visual": ("pixelmatch", "pngjs"),
       "performance": ("autocannon",)}
NEEDS_NODE = ("browser", "visual", "a11y", "chaos", "performance")
# k6 for a host that has none: the release archive for this platform, checked against the checksum the
# release publishes, unpacked into the harness's own cache. Never installed system-wide.
TOOLS = csf_home.cache("tools")
K6_VERSION = "v2.4.0"
K6_ARCHIVES = {
    ("Darwin", "arm64"): ("macos-arm64.zip", "5715745adf4e5ebc92965b26b7785e54e685a370466448cb587b383330a24f20"),
    ("Darwin", "x86_64"): ("macos-amd64.zip", "e4ab42bf4546fb13d54008dee1d018a37ff74f74536da27496c12cc1dfedfd59"),
    ("Linux", "x86_64"): ("linux-amd64.tar.gz", "5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87"),
    ("Linux", "aarch64"): ("linux-arm64.tar.gz", "7bb415f59d81ad649a86f6da6b3e1bd2e4e64e84909deef13e9bca70608abccb"),
}
K6_ARCHIVES[("Linux", "arm64")] = K6_ARCHIVES[("Linux", "aarch64")]
NEEDS_BROWSER = ("browser", "visual", "a11y")


def _has(package: str) -> bool:
    return os.path.isfile(os.path.join(MODULES, package, "package.json"))


def install_kit() -> bool:
    """The kit beside the scenario helper, rewritten only when it changed."""
    try:
        if not browser_service.install_readiness(os.path.dirname(KIT)):
            return False
        with open(_KIT_SOURCE, encoding="utf-8") as fh:
            want = fh.read()
        try:
            with open(KIT, encoding="utf-8") as fh:
                if fh.read() == want:
                    return True
        except OSError:
            pass
        os.makedirs(os.path.dirname(KIT), exist_ok=True)
        # Per thread too: a build measurement's checks install it side by side in one worker (swarm/measure.py
        # run_one), and a shared name let one thread move or delete the file another was writing.
        tmp = f"{KIT}.{os.getpid()}.{threading.get_ident()}.tmp.mjs"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(want)
        # Every QA run in flight imports the installed kit. A kit that does not parse never replaces one that
        # does: an edit with an unescaped quote was installed by a test run and, for the minutes until it was
        # fixed, every test of a running QA run died on a SyntaxError (2026-11-19).
        from common import exec as execm
        checked = execm.run(["node", "--check", tmp], check=False)
        if checked.code != 0:
            os.remove(tmp)
            log.error("the QA kit at %s does not parse and was not installed: %s", _KIT_SOURCE, (checked.stderr or "")[-400:])
            return False
        os.replace(tmp, KIT)
        return True
    except OSError as e:
        log.error("the QA kit could not be installed at %s: %s", KIT, e)
        return False


def npm_install(packages: list[str]) -> list[str]:
    """Install the missing ones of ``packages`` next to the harness's Playwright; returns those still missing."""
    missing = [p for p in dict.fromkeys(packages) if not _has(p)]
    npm = shutil.which("npm")
    if not missing:
        return []
    if not npm:
        return missing
    os.makedirs(browser_service.HOME, exist_ok=True)
    with open(os.path.join(browser_service.HOME, ".lock"), "a+") as lock:  # the lock Playwright's own install takes
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        missing = [p for p in missing if not _has(p)]
        if missing:
            r = run([npm, "install", "--no-audit", "--no-fund", "--prefix", browser_service.HOME, *missing],
                    cwd=browser_service.HOME, check=False)
            if r.code != 0:
                log.error("npm install %s failed: %s", " ".join(missing), (r.stderr or r.stdout or "").strip()[-400:])
    return [p for p in missing if not _has(p)]


def k6_path() -> str:
    return os.path.join(TOOLS, f"k6-{K6_VERSION}", "k6")


def _download(url: str) -> bytes:
    """One release archive, fetched with curl through the harness's command runner: curl uses the system's
    certificates, which this Python may not have (its own download failed with CERTIFICATE_VERIFY_FAILED on a
    host whose Python was installed without them). No deadline, by policy."""
    import tempfile
    os.makedirs(TOOLS, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=TOOLS, prefix=".download-")
    os.close(fd)
    try:
        r = run(["curl", "-fsSL", "-o", tmp, url], check=False)
        if r.code != 0:
            raise OSError(f"curl exited {r.code}: {(r.stderr or '').strip()[-300:]}")
        with open(tmp, "rb") as fh:
            return fh.read()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def install_k6(*, fetch=None) -> str:
    """k6 in the harness's cache: its path, or "" when this platform has no release archive, the download
    failed, or the archive is not the one the release published (its checksum differs: nothing is unpacked)."""
    import hashlib
    import io
    import platform
    import tarfile
    import zipfile
    target = k6_path()
    if os.access(target, os.X_OK):
        return target
    entry = K6_ARCHIVES.get((platform.system(), platform.machine()))
    if not entry:
        log.error("no k6 %s release archive for %s %s", K6_VERSION, platform.system(), platform.machine())
        return ""
    name = f"k6-{K6_VERSION}-{entry[0]}"
    url = f"https://github.com/grafana/k6/releases/download/{K6_VERSION}/{name}"
    try:
        data = (fetch or _download)(url)
    except OSError as e:
        log.error("k6 was not downloaded from %s: %s", url, e)
        return ""
    digest = hashlib.sha256(data).hexdigest()
    if digest != entry[1]:
        log.error("%s has sha256 %s, and the release publishes %s: not installed", name, digest, entry[1])
        return ""
    binary = b""
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            member = next((m for m in archive.namelist() if os.path.basename(m) == "k6"), "")
            binary = archive.read(member) if member else b""
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            member = next((m for m in archive.getmembers() if os.path.basename(m.name) == "k6" and m.isfile()), None)
            binary = archive.extractfile(member).read() if member else b""
    if not binary:
        log.error("%s holds no k6 binary", name)
        return ""
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = f"{target}.{os.getpid()}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(binary)
    os.chmod(tmp, 0o755)
    os.replace(tmp, target)
    return target


def load_tools() -> dict[str, str]:
    """The load generators this host has, by name: k6 (the host's, else the harness's own copy) and wrk when
    installed, autocannon from the harness's cache."""
    found = {name: path for name in ("k6", "wrk") if (path := shutil.which(name))}
    if "k6" not in found and os.access(k6_path(), os.X_OK):
        found["k6"] = k6_path()
    if _has("autocannon"):
        found["autocannon"] = os.path.join(MODULES, "autocannon", "autocannon.js")
    return found


def env() -> dict[str, str]:
    """What a QA test's environment adds: the kit, the modules it imports, the load generators."""
    out = {"QA_MODULES": MODULES}
    if os.path.isfile(KIT):
        out["QA_KIT"] = KIT
    for name, path in load_tools().items():
        out[f"QA_{name.upper()}"] = path
    return out


def wrk_request() -> dict:
    """What an approver is asked when a QA plan names wrk and this host has none."""
    return {"kind": "decision", "target": "host setup: wrk (the load tool this QA run's plan names)",
            "why": "wrk needs a system build, which the harness does not do. Install it on the worker host (for "
                   "example `brew install wrk`), then grant this request; deny it and the load tests use k6."}


def ensure(suites: list[str], *, perf_tool: str = "auto", run: str = "", workdir: str = "", repo_path: str = "") -> dict:
    """Install what ``suites`` need. ``{"blocked": {suite: why}, "notes": [...], "loadTool": name}``: a blocked
    suite cannot run on this host, and ``why`` names the tool and what failed."""
    blocked: dict[str, str] = {}
    notes: list[str] = []
    node = shutil.which("node") and shutil.which("npm")
    if not node:
        for suite in suites:
            if suite in NEEDS_NODE:
                blocked[suite] = "node and npm are not on this machine, and its tools are installed with them"
        return {"blocked": blocked, "notes": notes, "loadTool": ""}
    if not install_kit():
        for suite in suites:
            if suite in NEEDS_NODE:
                blocked[suite] = f"the QA kit could not be written to {KIT}"
    for suite in suites:
        if suite in blocked:
            continue
        packages = list(NPM.get(suite, ()))
        if run and (any(not _has(p) for p in packages) or (suite in NEEDS_BROWSER and not _has("playwright"))):
            from . import capabilities
            try:
                capabilities.require_repositories(run, workdir, hosts={"registry.npmjs.org"}, repo=repo_path)
            except capabilities.RepositoryPermission as exc:
                if exc.pending:
                    raise
                blocked[suite] = str(exc)
                continue
        missing = npm_install(packages)
        if missing:
            blocked[suite] = f"npm could not install {', '.join(missing)} into the harness's cache"
    if any(s in NEEDS_BROWSER and s not in blocked for s in suites) and not browser_service.ensure():
        for suite in suites:
            if suite in NEEDS_BROWSER:
                blocked.setdefault(suite, "the harness's shared browser could not be installed or started")
    tool, ask = "", ""
    if "performance" in suites and "performance" not in blocked:
        have = load_tools()
        if "k6" not in have and perf_tool != "autocannon":
            if install_k6():
                notes.append(f"k6 {K6_VERSION} was not on this host: the harness installed it into its own cache")
                have = load_tools()
        wanted = [perf_tool] if perf_tool in ("k6", "wrk", "autocannon") else ["k6", "autocannon"]
        tool = next((t for t in wanted + ["k6", "autocannon"] if t in have), "")
        if not tool:
            blocked["performance"] = "no load generator: k6 could not be installed, wrk is not installed and autocannon could not be installed"
        elif perf_tool == "wrk" and tool != "wrk":
            ask = "wrk"  # wrk needs a system build: only a person can install it (swarm/qa.py asks an approver)
        elif perf_tool == "k6" and tool != "k6":
            notes.append(f"the plan named k6, which could not be installed on this host: the load tests use {tool}")
    return {"blocked": blocked, "notes": notes, "loadTool": tool, "ask": ask}

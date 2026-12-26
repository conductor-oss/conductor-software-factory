"""Native JVM tool profiles on dedicated workers, with disposable per-worktree dependency caches."""
import hashlib
import os
from pathlib import Path

from . import worker_domain

from common import csf_home


def uses_host_profile() -> bool:
    from common.worker_policy import policy
    return policy.use_host_credentials and worker_domain.enabled() and not worker_domain.drain_shared()


def gradle_home(tree: str, *, sandbox=False) -> str:
    cache = Path(tree).resolve() / ".cc-cache" / "gradle"
    profile = Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle").expanduser().resolve()
    configs = ("gradle.properties", "init.gradle", "init.gradle.kts", "init.d")
    if not uses_host_profile() or not any((profile / name).exists() for name in configs):
        configs = ()
        if not sandbox:
            return str(cache)

    # Gradle reads settings (including plugin credentials) before it evaluates project init hooks.
    # Put its native configuration links outside the checkout; docker build contexts and archives
    # of the project must never contain links to the worker account's credentials.
    key = hashlib.sha256(os.fsencode(str(cache)) + b"\0" + os.fsencode(str(profile))).hexdigest()
    links = {name: profile / name for name in configs}
    if sandbox:
        # Never install scripts through the host profile's init.d symlink. A distinct
        # home also keeps measurement and device checks on their native JVM settings.
        init = links.pop("init.d", None)
        if init and init.is_dir():
            links.update({f"init.d/{p.name}": p for p in init.iterdir()
                          if p.name.endswith((".gradle", ".gradle.kts"))})
        hook = Path(__file__).with_name("sandbox-tests.gradle").resolve()
        key = hashlib.sha256(repr((key, sorted(links.items()), hook)).encode()).hexdigest()
        links[f"init.d/csf-{key}.gradle"] = hook
    home = csf_home.home() / "cache" / "gradle-homes" / key
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    if sandbox:
        (home / "init.d").mkdir(exist_ok=True)
    for name in (*links, "caches", "daemon", "native", "wrapper", "jdks", "workers", ".tmp",
                 "notifications", "kotlin-profile", "android"):
        target = links.get(name, cache / name)
        if name not in links:
            target.mkdir(exist_ok=True)
        link = home / name
        try:
            link.symlink_to(target)
        except FileExistsError:
            if not link.is_symlink() or link.readlink() != target:
                raise ValueError(f"Unexpected Gradle profile entry: {link}")
    return str(home)


def maven_options(tree: str) -> str:
    cache = Path(tree).resolve() / ".cc-cache"
    options = [os.environ.get("MAVEN_OPTS", "")]
    if not uses_host_profile():
        # Maven reads settings.xml independently of maven.repo.local. A shared worker on
        # a developer's laptop must not automatically use the developer's servers or mirrors.
        home = cache / "maven-home"
        home.mkdir(parents=True, exist_ok=True)
        options.append(f"-Duser.home={home}")
    options.append(f"-Dmaven.repo.local={cache / 'm2'}")
    return " ".join(filter(None, options))


# The newest Java each Gradle runs on (Gradle's compatibility matrix, "running Gradle"): (since version, Java).
# From 9.1 on Gradle runs on Java 25, the newest this table knows; a newer Gradle is taken to run on the fleet's JDK.
_GRADLE_RUNS_ON = (((9, 1), None), ((8, 14), 24), ((8, 10), 23), ((8, 8), 22), ((8, 5), 21), ((8, 3), 20),
                   ((7, 6), 19), ((7, 5), 18), ((7, 3), 17), ((7, 0), 16), ((6, 7), 15), ((6, 3), 14), ((6, 0), 13),
                   ((5, 4), 12), ((5, 0), 11))
_RELEASE = (r"(?:source|target)Compatibility\s*=\s*(?:JavaVersion\.VERSION_)?['\"]?(\d+)",
            r"JavaLanguageVersion\.of\(\s*(\d+)\s*\)", r"options\.release(?:\.set\(|\s*=\s*)\s*(\d+)")


def _gradle_version(tree: str) -> tuple[int, int] | None:
    import re
    try:
        text = (Path(tree) / "gradle" / "wrapper" / "gradle-wrapper.properties").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"gradle-(\d+)\.(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _declared_release(tree: str) -> int | None:
    """The Java release the root build declares (`sourceCompatibility = 21`, a toolchain's `JavaLanguageVersion.of(21)`,
    `options.release = 21`); None when it declares none."""
    import re
    for name in ("build.gradle", "build.gradle.kts"):
        try:
            text = (Path(tree) / name).read_text(encoding="utf-8")
        except OSError:
            continue
        for pattern in _RELEASE:
            m = re.search(pattern, text)
            if m:
                return int(m.group(1))
    return None


def java_needed(tree: str) -> dict | None:
    """The JDK a Gradle tree needs when the fleet's cannot run its build, else None (every other tree runs as it did).
    The fleet runs every command on one JDK (25 here): java-sdk's PR #214 branch has Gradle 8.14.3, which runs on Java
    24 at most and failed on 25 with `Unsupported class file major version 69` in all 37 measurements of runs R198
    and R050; its build declares Java 21 (as its CI does), and on 21 the same check passes (replayed 2026-12-21).
    ``{"release", "gradle", "runsOn", "fleet", "home"}``: ``home`` is the installed JDK of that release, or "" when this
    host has none."""
    from .check_execution import java_major, resolve_java_home
    version = _gradle_version(tree)
    if not version:
        return None
    runs_on = next((java for since, java in _GRADLE_RUNS_ON if version >= since), 8)
    fleet_home = resolve_java_home()
    fleet = java_major(fleet_home) if fleet_home else None
    if runs_on is None or fleet is None or fleet <= runs_on:
        return None
    release = _declared_release(tree)
    release = release if release and release <= runs_on else runs_on
    return {"release": release, "gradle": ".".join(map(str, version)), "runsOn": runs_on, "fleet": fleet,
            "home": resolve_java_home(str(release)) or ""}


def java_env(tree: str) -> dict[str, str]:
    """The variables that put a tree's commands on the JDK its build needs (``java_needed``), when one is installed."""
    need = java_needed(tree)
    if not need or not need["home"]:
        return {}
    from .check_execution import JAVA_VERSION_VAR
    return {JAVA_VERSION_VAR: str(need["release"]), "JAVA_HOME": need["home"]}


def sandbox_proxy():
    """Build once outside the checkout. No proxy address or credentials go in the jar or command line."""
    import shutil
    import tempfile
    import zipfile
    from .exec import run

    source = Path(__file__).with_name("SandboxProxy.java")
    key = hashlib.sha256(source.read_bytes()).hexdigest()
    cache = Path(csf_home.cache("jvm"))
    jar = cache / f"proxy-{key}.jar"
    if not jar.exists():
        compiler = shutil.which("javac")
        if not compiler:
            return ""
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            if run([compiler, "--release", "8", "-d", tmp, str(source)], check=False).code:
                return ""
            staged = Path(tmp) / "proxy.jar"
            with zipfile.ZipFile(staged, "w") as archive:
                archive.writestr("META-INF/MANIFEST.MF", "Premain-Class: SandboxProxy\n\n")
                archive.write(Path(tmp) / "SandboxProxy.class", "SandboxProxy.class")
            staged.replace(jar)
    return f' "-javaagent:{jar}"'

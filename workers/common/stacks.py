"""Stack packs: what the harness knows about each kind of system it builds.

A swarm is generic: the lead picks the stack and agents use the host's tools. Each stack still needs the same few
things from the harness, and a missing one fails a run late and confusingly (no Xcode: half an hour in; a cache
outside the sandbox: every build "operation not permitted"; a package host the sandbox does not reach: every
install hangs). A pack declares them once:

* ``markers``  files that show a repository uses the stack (detection);
* ``tools``    the host commands it needs, each with the probe that proves it works (checked right after planning:
               a missing toolchain stops the run at once, with what to install);
* ``caches``   environment variables pointing its caches inside the tree (the sandbox writes only there);
* ``hosts``    the package hosts its installs reach (added to the sandbox's allowed hosts for this run only);
* ``ui``       the helper an acceptance check uses to drive its user interface, if any;
* ``smoke``    the default smoke check (run as each item lands);
* ``split``    how to split it so parallel agents never edit the same file;
* ``tests``    its test runners: ``(tool, first-run seconds, test words, match)`` where match is ``first`` (the first
               word is a test word: `dotnet test`), ``any`` (any word is: `xcodebuild ... test`) or ``all`` (every run
               of the tool is a test run: `rspec`). They get the wrappers of common/test_budget.py.

The packs a run uses are the lead's declaration (``stacks`` in the kickoff or plan) plus what the tree shows; the
harness records them in ``.cc/stacks.json``. Test commands of every pack run under the expected-duration rule
(common/test_budget.py).
"""
from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit
from dataclasses import dataclass, field

FILE = os.path.join(".cc", "stacks.json")


@dataclass(frozen=True)
class Pack:
    id: str
    title: str
    markers: tuple[str, ...] = ()
    tools: tuple[tuple[str, tuple[str, ...], str], ...] = ()  # (name, probe argv, how to get it)
    caches: dict = field(default_factory=dict)              # ENV -> sub-folder of .cc-cache
    hosts: tuple[str, ...] = ()
    ui: str = ""
    smoke: str = ""
    split: str = ""
    tests: tuple[tuple[str, int, tuple[str, ...], str], ...] = ()


PACKS: dict[str, Pack] = {p.id: p for p in [
    Pack("web", "Web front end (React, Vue, Svelte; Vite)", ("vite.config.*", "next.config.*", "svelte.config.*", "angular.json"),
         (("node", ("node", "--version"), "Node.js"),), {"npm_config_cache": "npm", "PNPM_HOME": "pnpm", "YARN_CACHE_FOLDER": "yarn"},
         ("registry.npmjs.org", "registry.yarnpkg.com", "nodejs.org"),
         "the browser: PLAYWRIGHT_SCENARIO (a shared Playwright browser)", "start the dev server, load the page, see one element",
         "one owner for package.json and the lockfile; pages and components each owned by one item"),
    Pack("node", "Node.js / TypeScript back end", ("package.json",), (("node", ("node", "--version"), "Node.js"),),
         {"npm_config_cache": "npm"}, ("registry.npmjs.org", "registry.yarnpkg.com", "nodejs.org"), "",
         "start the server, one request, one expected answer", "one owner for package.json, tsconfig and the lockfile"),
    Pack("jvm", "Java / Kotlin (Spring; Maven or Gradle)", ("pom.xml", "build.gradle", "build.gradle.kts"),
         (("java", ("java", "-version"), "a JDK"),), {"GRADLE_USER_HOME": "gradle"},
         ("repo.maven.apache.org", "repo1.maven.org", "plugins.gradle.org", "services.gradle.org",
          "plugins-artifacts.gradle.org", "repo.gradle.org", "downloads.gradle.org"), "",
         "start the service, one request", "one owner for pom.xml / build.gradle and settings.gradle; one package per subsystem; "
         "use normal online dependency resolution and request access for additional repository hosts"),
    Pack("go", "Go services and CLIs", ("go.mod",), (("go", ("go", "version"), "Go"),),
         {"GOCACHE": "go-build", "GOMODCACHE": "go-mod"}, ("proxy.golang.org", "sum.golang.org", "storage.googleapis.com"), "",
         "build and start the binary, one request", "one owner for go.mod; one package per subsystem; a registry of "
         "commands or routes is appended to through one function per package, never edited by two items"),
    Pack("python", "Python (FastAPI, Django, CLIs, data)", ("pyproject.toml", "requirements.txt", "setup.py", "Pipfile"),
         (("python3", ("python3", "--version"), "Python 3"),),
         {"PIP_CACHE_DIR": "pip", "UV_CACHE_DIR": "uv", "POETRY_CACHE_DIR": "poetry"}, ("pypi.org", "files.pythonhosted.org"),
         "the browser, for a web UI", "start the app, one request", "one owner for pyproject.toml and the lockfile"),
    Pack("rust", "Rust", ("Cargo.toml",), (("cargo", ("cargo", "--version"), "Rust (rustup)"),),
         {"CARGO_HOME": "cargo"}, ("crates.io", "static.crates.io", "index.crates.io"), "",
         "build and start the binary, one request", "one crate per subsystem in a workspace; one owner for the root Cargo.toml"),
    Pack("dotnet", ".NET (C#, ASP.NET)", ("*.csproj", "*.sln", "*.fsproj"), (("dotnet", ("dotnet", "--version"), "the .NET SDK"),),
         {"NUGET_PACKAGES": "nuget", "DOTNET_CLI_HOME": "dotnet"}, ("api.nuget.org", "www.nuget.org", "nuget.org"),
         "the browser, for an ASP.NET UI", "dotnet run, one request", "one project per subsystem; one owner for the .sln"),
    Pack("cpp", "C / C++ (CMake)", ("CMakeLists.txt",), (("cmake", ("cmake", "--version"), "CMake and a C/C++ compiler"),),
         {"CCACHE_DIR": "ccache"}, (), "", "build, run the binary once", "one owner for the top CMakeLists.txt; one target per subsystem"),
    Pack("ruby", "Ruby / Rails", ("Gemfile",), (("ruby", ("ruby", "-e", "exit(RUBY_VERSION >= '3.0' ? 0 : 1)"), "Ruby 3+"),),
         {"BUNDLE_PATH": "bundle"}, ("rubygems.org", "index.rubygems.org"),
         "the browser, for a Rails UI", "start the server, one request", "one owner for the Gemfile, routes.rb and db/migrate"),
    Pack("php", "PHP / Laravel", ("composer.json",), (("php", ("php", "--version"), "PHP"), ("composer", ("composer", "--version"), "Composer")),
         {"COMPOSER_HOME": "composer"}, ("repo.packagist.org", "packagist.org"), "the browser",
         "start the server, one request", "one owner for composer.json, routes and migrations"),
    Pack("elixir", "Elixir / Phoenix", ("mix.exs",), (("mix", ("mix", "--version"), "Elixir"),),
         {"MIX_HOME": "mix", "HEX_HOME": "hex"}, ("hex.pm", "repo.hex.pm", "builds.hex.pm"), "the browser",
         "start the endpoint, one request", "one owner for mix.exs and the router"),
    Pack("ios", "iOS / macOS apps (Swift, SwiftUI)", ("*.xcodeproj", "*.xcworkspace", "Package.swift", "project.yml", "Project.swift"),
         (("xcodebuild", ("xcodebuild", "-version"), "Xcode (the full app, not the Command Line Tools)"),
          ("simctl", ("xcrun", "simctl", "list", "runtimes"), "an iOS Simulator runtime (Xcode > Settings > Components)")),
         {"CP_HOME_DIR": "cocoapods"}, ("cdn.cocoapods.org", "github.com", "codeload.github.com", "objects.githubusercontent.com"),
         "`.cc-cache/bin/device ios --scheme <S> [--project <P>|--workspace <W>] [--only-testing <T>]`: the harness "
         "boots a simulator of the check's own on the host, runs the XCUITests, deletes it",
         "build for the simulator and launch the app once",
         "SwiftPM modules (or XcodeGen/Tuist project.yml), one module per subsystem: NEVER several items editing one "
         ".xcodeproj/project.pbxproj; build with -derivedDataPath .cc-cache/DerivedData"),
    Pack("android", "Android (Kotlin, Jetpack Compose)", ("AndroidManifest.xml", "app/build.gradle", "app/build.gradle.kts"),
         (("java", ("java", "-version"), "a JDK"), ("adb", ("adb", "version"), "the Android SDK platform-tools"),
          ("emulator", ("emulator", "-version"), "the Android emulator and a system image")),
         {"GRADLE_USER_HOME": "gradle", "ANDROID_USER_HOME": "android"}, ("dl.google.com", "maven.google.com",
                                                                          "repo.maven.apache.org", "plugins.gradle.org"),
         "`.cc-cache/bin/device android [--dir <project folder>] [--module app] [--avd <name>]`: the harness starts an emulator of the "
         "check's own on the host and runs the instrumented tests against it",
         "assemble the debug APK and install it once", "one Gradle module per feature; one owner for settings.gradle and the manifest; "
         "use normal online dependency resolution and request access for additional repository hosts"),
    Pack("flutter", "Flutter", ("pubspec.yaml",), (("flutter", ("flutter", "--version"), "the Flutter SDK"),),
         {"PUB_CACHE": "pub"},
         # pub and Flutter's engine; Gradle and the Android libraries an Android build fetches; CocoaPods' specs for iOS.
         ("pub.dev", "storage.googleapis.com", "services.gradle.org", "dl.google.com", "maven.google.com",
          "repo.maven.apache.org", "plugins.gradle.org", "cdn.cocoapods.org"),
         "`device flutter --platform ios|android [--dir <app folder>]` running integration_test (a web build is tested in the browser)", "flutter build, launch once",
         "one package per feature; one owner for pubspec.yaml"),
    Pack("react-native", "React Native", ("app.json", "metro.config.js"), (("node", ("node", "--version"), "Node.js"),),
         {"npm_config_cache": "npm"}, ("registry.npmjs.org",), "`device ios` / `device android` (instrumented tests)",
         "bundle the JS, launch once", "the ios and android packs' rules, plus one owner for package.json"),
    Pack("electron", "Desktop: Electron", (), (("node", ("node", "--version"), "Node.js"),), {"npm_config_cache": "npm",
                                                                                           "ELECTRON_CACHE": "electron"},
         ("registry.npmjs.org", "github.com", "objects.githubusercontent.com"),
         "`.cc-cache/bin/device electron .cc/checks/<name>.mjs [--main <entry>]`: the scenario's default export gets "
         "{app, page} (Playwright's Electron driver, first window)", "launch the app, see the first window",
         "one owner for the main-process entry and package.json"),
    Pack("tauri", "Desktop: Tauri", ("tauri.conf.json", "src-tauri/tauri.conf.json"),
         (("cargo", ("cargo", "--version"), "Rust"), ("node", ("node", "--version"), "Node.js")), {"CARGO_HOME": "cargo"},
         ("crates.io", "static.crates.io", "index.crates.io", "registry.npmjs.org"), "", "build and launch once",
         "the Rust and web packs' rules; one owner for tauri.conf.json"),
    Pack("iac", "Infrastructure as code (Terraform, Kubernetes)", ("*.tf", "Chart.yaml"),
         (("terraform", ("terraform", "version"), "Terraform"),), {"TF_PLUGIN_CACHE_DIR": "terraform"},
         ("registry.terraform.io", "releases.hashicorp.com"),
         "", "terraform validate (and plan against no real account); never apply to a real cloud account",
         "one module per subsystem; one owner for the backend and provider configuration"),
    # A Dockerfile or a compose file needs Docker, not Terraform: three app-template builds whose compose file only
    # starts PostgreSQL for local work waited three hours for an approver to install Terraform (runs R114, R284,
    # R221), on a host that has Docker.
    Pack("docker", "Containers (Docker, Compose)", ("Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yaml"),
         (("docker", ("docker", "--version"), "Docker"),), {},
         ("registry-1.docker.io", "auth.docker.io", "production.cloudflare.docker.com"),
         "", "docker compose config (and docker build) succeed",
         "one owner for the compose file and each Dockerfile"),
    Pack("data-ml", "Data / ML pipelines", ("dvc.yaml", "MLproject"), (("python3", ("python3", "--version"), "Python 3"),),
         {"HF_HOME": "huggingface", "TORCH_HOME": "torch", "PIP_CACHE_DIR": "pip"},
         ("pypi.org", "files.pythonhosted.org", "download.pytorch.org", "huggingface.co", "cdn-lfs.huggingface.co"), "",
         "run the pipeline on a small sample", "one owner for the data schema; one stage per item"),
]}


_TESTS = {
    "dotnet": (("dotnet", 300, ("test",), "first"),),
    "cpp": (("ctest", 300, (), "all"),),
    "ruby": (("rspec", 300, (), "all"), ("rails", 300, ("test",), "first"), ("rake", 300, ("test", "spec"), "first")),
    "php": (("phpunit", 300, (), "all"), ("pest", 300, (), "all")),
    "elixir": (("mix", 300, ("test",), "first"),),
    "ios": (("xcodebuild", 1200, ("test", "test-without-building"), "any"), ("swift", 600, ("test",), "first")),
    "android": (("adb", 900, ("instrument",), "any"),),
    "flutter": (("flutter", 600, ("test",), "first"),),
    "iac": (("terraform", 300, ("test", "validate"), "first"),),
}
PACKS = {pid: (Pack(**{**p.__dict__, "tests": _TESTS[pid]}) if pid in _TESTS else p) for pid, p in PACKS.items()}


def test_runners() -> dict[str, tuple[int, tuple[str, ...], str]]:
    """Every pack's test runners: ``{tool: (first-run seconds, test words, match)}``."""
    out = {}
    for p in PACKS.values():
        for tool, seconds, words, match in p.tests:
            out.setdefault(tool, (seconds, words, match))
    return out


def ids() -> list[str]:
    return list(PACKS)


def detect(work: str) -> list[str]:
    """Packs the tree shows, by their marker files (top two levels; never inside dependencies or caches)."""
    found = []
    for p in PACKS.values():
        for marker in p.markers:
            hits = glob.glob(os.path.join(work, marker)) + glob.glob(os.path.join(work, "*", marker))
            if any(".cc-cache" not in h and "node_modules" not in h for h in hits):
                found.append(p.id)
                break
    try:
        with open(os.path.join(work, "package.json"), encoding="utf-8") as fh:
            manifest = fh.read()
        for pid, dep in (("electron", '"electron"'), ("react-native", '"react-native"')):
            if dep in manifest and pid not in found:
                found.append(pid)
    except OSError:
        pass
    # an Electron or React Native app is that pack, not a Node back end too
    if "node" in found and {"electron", "react-native"} & set(found):
        found.remove("node")
    # a package.json next to a front-end config is the web pack, not a Node back end too
    if "web" in found and "node" in found and not glob.glob(os.path.join(work, "server*")):
        found.remove("node")
    return found


# Packs whose code does not build at all until the module file and the shared core types exist (go.mod and the core
# package, Cargo.toml and the core crate, ...). A new project on one of them starts with a `core` item (swarm/team.py).
COMPILED = frozenset({"jvm", "go", "rust", "dotnet", "cpp", "ios", "android", "flutter", "tauri"})


def needs_core(work: str, declared: list[str]) -> list[str]:
    """The compiled packs this plan declares whose module file the tree does not have yet."""
    present = set(detect(work)) if work and os.path.isdir(work) else set()
    return [p for p in dict.fromkeys(declared or []) if p in COMPILED and p not in present]


def has_screen(packs) -> bool:
    """Whether any of ``packs`` puts the app on a device or in a browser (its ``ui`` says how tests drive it). Only
    then can a check be a journey on a screen."""
    return any(PACKS[p].ui for p in packs or [] if p in PACKS)


def chosen(work: str) -> list[str]:
    try:
        with open(os.path.join(work, FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        return [s for s in data.get("stacks") or [] if s in PACKS]
    except (OSError, ValueError):
        return []


def record(work: str, declared: list[str]) -> list[str]:
    """The run's packs: the lead's declaration plus what the tree shows, written to ``.cc/stacks.json``."""
    packs = list(dict.fromkeys([s for s in (declared or []) if s in PACKS] + detect(work)))
    os.makedirs(os.path.dirname(os.path.join(work, FILE)), exist_ok=True)
    with open(os.path.join(work, FILE), "w", encoding="utf-8") as fh:
        json.dump({"stacks": packs}, fh, indent=1)
    return packs


# The build tool a JVM tree's own files call for, when no wrapper of the tree brings it: (marker, wrapper, tool).
_JVM_BUILDS = (("pom.xml", "mvnw", ("mvn", ("mvn", "-v"), "Maven (`mvn`): the tree has a pom.xml and no mvnw")),
               ("build.gradle", "gradlew", ("gradle", ("gradle", "--version"), "Gradle: the tree has a build.gradle and no gradlew")),
               ("build.gradle.kts", "gradlew", ("gradle", ("gradle", "--version"),
                                                "Gradle: the tree has a build.gradle.kts and no gradlew")))


def _build_tools(work: str) -> tuple:
    """The JVM build tools a tree needs from the host: Maven for a pom.xml, Gradle for a build file, at its root or in a
    folder of it, unless that folder or the root has the wrapper. The JVM pack asked only for `java`: run R121's
    template has `api/pom.xml` and no mvnw, the host check found nothing missing, and every round-1 implementer reported
    "mvn: not found" and left its code uncompiled; the tool was asked for, granted and installed eight hours later
    (2026-12-21)."""
    if not work or not os.path.isdir(work):
        return ()
    folders = [work] + sorted(os.path.join(work, d) for d in os.listdir(work)
                              if not d.startswith(".") and d != "node_modules" and os.path.isdir(os.path.join(work, d)))
    out = []
    for marker, wrapper, tool in _JVM_BUILDS:
        if tool not in out and any(os.path.isfile(os.path.join(f, marker)) and not os.path.isfile(os.path.join(f, wrapper))
                                   and not os.path.isfile(os.path.join(work, wrapper)) for f in folders):
            out.append(tool)
    return tuple(out)


def missing_tools(packs: list[str], env: dict | None = None, work: str = "") -> list[str]:
    return list(host_gaps(packs, env, work).values())


# Only package-backed prerequisites. Never derive an installer from a
# project-supplied string or confuse a simulator, SDK or daemon with a CLI.
HOST_INSTALLERS = frozenset({"node", "go", "python3", "cargo", "dotnet", "cmake", "ruby",
                             "php", "composer", "mix", "mvn", "gradle", "terraform", "docker"})


def host_gaps(packs: list[str], env: dict | None = None, work: str = "") -> dict[str, str]:
    from .check_execution import inherited_environment
    env = inherited_environment(env)
    out = {}
    for pid in packs:
        for name, probe, how in (PACKS[pid].tools + (_build_tools(work) if pid == "jvm" else ())) if pid in PACKS else ():
            ok = shutil.which(probe[0], path=(env or os.environ).get("PATH")) is not None
            if ok:
                from .exec import run
                try:
                    ok = run(list(probe), check=False, env=env).code == 0
                except OSError:
                    ok = False
            if not ok:
                out[name] = (f"{PACKS[pid].title}: needs {how} (`{' '.join(probe)}` did not work on this host)")
        if pid == "jvm" and work:
            from .jvm_profile import java_needed
            need = java_needed(work)
            if need and not need["home"]:
                out["jdk"] = (f"{PACKS[pid].title}: needs a JDK {need['release']} (the build declares Java "
                           f"{need['release']}; its Gradle {need['gradle']} runs on Java {need['runsOn']} at most, and "
                           f"this host's JDK is {need['fleet']}): Homebrew's openjdk@{need['release']}")
    return out


def cache_env(cache_root: str, packs: list[str]) -> dict[str, str]:
    """These packs' caches inside the tree (variables and empty folders), for every session and check run."""
    env = {}
    for p in (PACKS[x] for x in packs if x in PACKS):
        for var, sub in p.caches.items():
            env.setdefault(var, os.path.join(cache_root, sub))
    if "dotnet" in packs:
        env.update(DOTNET_NOLOGO="1", DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
    if "go" in packs:
        env.update(go_module_env())
    if "flutter" in packs:
        # Flutter's and Dart's telemetry log lives in ~/.dart-tool, which the sandbox refuses: found by the sandbox doctor
        # (common/sandbox_doctor.py) before any session hit it (2026-12-03).
        env.update(FLUTTER_SUPPRESS_ANALYTICS="true", DART_SUPPRESS_ANALYTICS="true", DART_DISABLE_TELEMETRY="1")
    for var, path in env.items():
        if var in {v for p in PACKS.values() for v in p.caches}:
            os.makedirs(path, exist_ok=True)
    return env


_HOST_GOMODCACHE: list = []


def host_go_modcache() -> str:
    """This host's own Go module cache (``go env GOMODCACHE``), read once."""
    if not _HOST_GOMODCACHE:
        path = ""
        try:
            from common import exec as ex
            res = ex.run(["go", "env", "GOMODCACHE"], check=False)
            path = res.stdout.strip() if res.code == 0 else ""
        except Exception:  # noqa: BLE001 - no Go on this host: nothing to read modules from
            path = ""
        _HOST_GOMODCACHE.append(path or os.path.expanduser("~/go/pkg/mod"))
    return _HOST_GOMODCACHE[0]


def go_module_env() -> dict[str, str]:
    """Go's modules in the tree's own cache (``GOMODCACHE``, set with the pack's caches), filled first from this host's
    module cache read as a file proxy, then from the network the session may reach. Go wrote module lookups to the
    host's cache in the home folder, which the sandbox refuses: every `go build` of run face0176's agents failed with
    "writing stat cache: operation not permitted", and items reopened attempt after attempt (2026-12-03).
    ``-modcacherw`` keeps the tree's copies writable, so the tree can be cleaned."""
    download = os.path.join(host_go_modcache(), "cache", "download")
    upstream = os.environ.get("GOPROXY") or "https://proxy.golang.org,direct"
    proxy = f"file://{download},{upstream}" if os.path.isdir(download) else upstream
    flags = " ".join(x for x in [os.environ.get("GOFLAGS", ""), "-modcacherw"] if x and "-modcacherw" not in x) \
        or "-modcacherw"
    return {"GOPROXY": proxy, "GOFLAGS": flags if "-modcacherw" in flags else f"{flags} -modcacherw".strip()}


def tree_bins(cache_root: str, packs: list[str]) -> list[str]:
    """Tool folders inside the tree that go first on a session's PATH, for packs whose toolchain must write where it is
    installed. The Flutter SDK rewrites its own cache files (bin/cache/engine.realm, a stamp, a lock) on every command,
    and the sandbox lets a session write only inside its tree: `flutter --version`, `pub get` and `test` all exited 1
    with the SDK folder read-only. A copy-on-write clone of the SDK in the tree (APFS `cp -c`: 3 s, no data copied)
    takes those writes instead."""
    if "flutter" not in packs:
        return []
    import fcntl
    import shutil
    found = shutil.which("flutter")
    if not found:
        return []
    root = os.path.dirname(os.path.dirname(os.path.realpath(found)))  # <root>/bin/flutter
    dst = os.path.join(cache_root, "flutter-sdk")
    if os.path.isfile(os.path.join(dst, "bin", "flutter")):
        return [os.path.join(dst, "bin")]
    os.makedirs(cache_root, exist_ok=True)
    with open(os.path.join(cache_root, ".flutter-sdk.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # teammates sharing one tree clone it once
        if not os.path.isfile(os.path.join(dst, "bin", "flutter")):
            from .exec import run
            tmp = f"{dst}.tmp-{os.getpid()}"
            if run(["cp", "-cR", root, tmp], check=False).code != 0:
                shutil.rmtree(tmp, ignore_errors=True)
                return []  # not an APFS volume: no clone; the session then sees the SDK's refusal and says so
            os.rename(tmp, dst)
    return [os.path.join(dst, "bin")]


def hosts(packs: list[str]) -> list[str]:
    return sorted({h for pid in packs if pid in PACKS for h in PACKS[pid].hosts})


# Direct checks can start before a new project has recorded its stacks.
_BUILD_TOOLS = {
    "node": ("node", "npm", "npx", "pnpm", "yarn", "bun"),
    "jvm": ("gradle", "gradlew", "mvn", "mvnw"),
    "python": ("python", "python3", "pip", "pip3", "uv", "poetry", "pipenv"),
    "go": ("go",), "rust": ("cargo", "rustup"), "ruby": ("gem", "bundle", "bundler"),
    "dotnet": ("dotnet", "nuget"), "php": ("composer",), "elixir": ("mix",),
    "ios": ("swift", "pod"), "flutter": ("flutter", "dart"), "iac": ("terraform", "helm"),
    "docker": ("docker",),
}

# Only repository declarations are permission targets. Never send a URL, token,
# arbitrary source link or a project's configuration contents to the board.
_REGISTRY_SETTINGS = {
    ".npmrc": r"^(?:@[\w.-]+:)?registry\s*=",
    ".yarnrc.yml": r"npmRegistryServer\s*:",
    ".cargo/config.toml": r"(?:index|registry)\s*=",
    ".cargo/config": r"(?:index|registry)\s*=",
    "Gemfile": r"^\s*source\s+",
    "requirements*.txt": r"^\s*(?:--(?:extra-)?index-url|-i)\b",
    "pip.conf": r"^\s*(?:extra-)?index-url\s*=",
    "pom.xml": r"<url>\s*",
    "build.gradle*": r"\burl\s*[=( ]",
    "settings.gradle*": r"\burl\s*[=( ]",
    "gradle/wrapper/gradle-wrapper.properties": r"^distributionUrl=",
    ".mvn/wrapper/maven-wrapper.properties": r"^distributionUrl=",
}


def repository_hosts(work, commands=()):
    """Stack defaults and concrete registry hosts for a build in this checkout."""
    packs = set(chosen(work)) | set(detect(work))
    sources = []
    for command in commands:
        words = command.split()
        if not words:
            continue
        launcher = Path(words[0]).name
        packs.update(pack for pack, tools in _BUILD_TOOLS.items() if launcher in tools)
        sources.extend(re.findall(r"--(?:registry|(?:extra-)?index-url|source)(?:=|\s+)(\S+)", command))
    root = Path(work).resolve()
    for pattern, setting in _REGISTRY_SETTINGS.items():
        for file in root.glob(pattern):
            if file.resolve() != file or not file.is_file() or file.stat().st_size > 1024 * 1024:
                continue
            content = file.read_text(errors="replace").replace(r"\:", ":")
            if file.name == "pom.xml":
                content = "\n".join(re.findall(r"<(?:pluginR|r)epository\b[^>]*>(.*?)</(?:pluginR|r)epository>", content, re.S))
            for line in content.splitlines():
                if not line.lstrip().startswith(("#", "//")) and (match := re.search(setting, line)):
                    sources.append(line[match.end():])
    result = set(hosts(packs))
    for source in sources:
        for url in re.findall(r"""https?://[^\s'"<>]+""", source):
            try:
                host = urlsplit(url).hostname
            except ValueError:
                continue
            if host and "." in host and host.rsplit(".", 1)[1].isalpha():
                result.add(host.rstrip("."))
    return result


MOBILE_FRAMEWORKS = ("flutter", "native")
MOBILE_PLATFORMS = ("ios", "android", "both")


def mobile_platform(chosen: str | None = None) -> str:
    """Which platform a mobile app is built for: the run's choice, else ``MOBILE_PLATFORM`` (`ios`, the default,
    `android` or `both`). Not both by default: every platform doubles the builds and device checks (the example app built
    and tested everything twice, run R303)."""
    for value in (chosen, os.environ.get("MOBILE_PLATFORM")):
        value = str(value or "").strip().lower()
        if value in MOBILE_PLATFORMS:
            return value
    return "ios"


def mobile_framework() -> str:
    """How this factory builds a new mobile app: ``MOBILE_FRAMEWORK`` (`flutter`, the default, or `native`)."""
    chosen = str(os.environ.get("MOBILE_FRAMEWORK") or "").strip().lower()
    return chosen if chosen in MOBILE_FRAMEWORKS else "flutter"


def mobile_rule(detected: list[str] | None = None, platform: str | None = None) -> str:
    """The preference as the product team and the lead read it. The example app's product team handed over separate Kotlin
    and Swift apps, and its builds wrote and tested everything twice (run R303)."""
    seen = set(detected or [])
    if mobile_framework() == "flutter":
        rule = ("MOBILE APPS. A new mobile app (phone or tablet) is ONE Flutter app (the `flutter` pack): one "
                "codebase whatever its platforms, its UI checked through `device flutter --platform <ios|android>`. "
                "Do not plan or write separate Kotlin and Swift apps. Exceptions: the request "
                "asks for native code, or the tree already holds a native mobile app, which keeps its stack unless the "
                "request asks to convert it.")
        if seen & {"android", "ios"} and "flutter" not in seen:
            rule += f" This tree holds a native app ({', '.join(sorted(seen & {'android', 'ios'}))}): keep it native."
    else:
        rule = ("MOBILE APPS. A new mobile app is native: Kotlin with Jetpack Compose for Android (the `android` pack) "
                "and Swift with SwiftUI for iOS (the `ios` pack), one app per platform sharing the spec, not code. "
                "Exceptions: the request asks for Flutter, or the tree already holds a Flutter app, which keeps its "
                "stack unless the request asks to convert it.")
        if "flutter" in seen:
            rule += " This tree holds a Flutter app: keep it Flutter."
    chosen = mobile_platform(platform)
    rule += {"ios": " PLATFORM: iOS only. Build, run and check it for iOS (on the iOS simulator); plan no Android target, "
                    "project or check.",
             "android": " PLATFORM: Android only. Build, run and check it for Android (on the Android emulator); plan no "
                        "iOS target, project or check.",
             "both": " PLATFORM: both iOS and Android, each built and checked on its own device."}[chosen]
    rule += (" A platform the app already supports stays supported; the other is added only when the request or this "
             "choice names it.")
    return rule + f" (This run's choice: platform {chosen}; the factory's preference: MOBILE_FRAMEWORK={mobile_framework()}.)"


MOBILE_PACKS = {"ios", "android", "flutter", "react-native"}
RULES_REL = ".cc-cache/stacks.md"


def guide(detected: list[str] | None = None, platform: str | None = None, only: list[str] | None = None) -> str:
    """The packs, as the product team and the lead read them when they decide what to build and how. ``only``: the
    stacks judged before planning (common/plan_effort.py); the rules of those and of what the tree shows are given,
    the rest by name, their rules in ``RULES_REL``, and the mobile rule only when a mobile pack is among them."""
    shown = None if only is None else [p for p in PACKS if p in set(only) | set(detected or [])]
    lines, others = [], []
    for p in PACKS.values():
        if shown is not None and p.id not in shown:
            others.append(p.id)
            continue
        lines.append(f"- `{p.id}` ({p.title}): split: {p.split}. Smoke check: {p.smoke}."
                     + (f" UI checks: {p.ui}." if p.ui else ""))
    if others:
        lines.append(f"- The other packs ({', '.join(others)}): declare one only when this request needs it; its "
                     f"rules are in `{RULES_REL}`.")
    mobile = mobile_rule(detected, platform) + "\n" if shown is None or MOBILE_PACKS & set(shown) else ""
    return ("STACKS. Declare in `stacks` the packs this request uses (the harness adds what the tree already shows): it "
            "sets their caches, allows their package hosts, checks their tools on this host before anyone builds, and "
            "limits their test runs. Declare docker only when the requested work needs containers; a scaffold Dockerfile or "
            "Compose file alone imposes no packaging or smoke check. Follow each declared pack's split rule, and name its smoke check."
            + (f" The tree already shows: {', '.join(detected)}." if detected else "") + "\n" + mobile
            + "\n".join(lines))

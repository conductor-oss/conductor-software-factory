"""Static checks for the factory's application scaffolds (docs/APP_LAUNCH.md)."""
from __future__ import annotations

import json
import os
import re
DEFAULTS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "defaults", "checks"))

# Ports a developer's machine is likely to have taken already: web dev servers, app servers, databases, brokers,
# monitoring. An app's default port is none of these; the band below is where the templates take theirs.
BUSY_PORTS = frozenset({
    80, 443, 1433, 1521, 2375, 2376, 2379, 2380, 3000, 3001, 3306, 3307, 4000, 4200, 4317, 4318, 4321, 5000, 5001,
    5173, 5174, 5432, 5433, 5601, 5672, 6006, 6379, 6380, 6443, 7000, 7001, 7002, 7474, 7687, 8000, 8001, 8008,
    8025, 8042, 8080, 8081, 8082, 8083, 8085, 8086, 8088, 8089, 8090, 8443, 8761, 8787, 8888, 8983, 9000, 9001,
    9042, 9090, 9091, 9092, 9093, 9094, 9100, 9200, 9229, 9300, 9411, 9418, 9443, 9999, 11211, 15672, 16686,
    26257, 27017, 50051})
PORT_BAND = (18000, 19999)   # where a default port is taken: nothing common listens there

LAUNCH_FILES = ("start.sh", "stop.sh")
_SKIP = {"node_modules", ".git", "dist", "build", "target", ".venv", "venv", ".dart_tool", "vendor", ".cc", ".cc-cache",
         ".cc-worktrees", ".app-template", ".ux-theme", "product", "design", ".run", "coverage", "__pycache__", ".next",
         ".nuxt", ".svelte-kit", ".gradle", ".idea"}
MANIFESTS = ("package.json", "pom.xml", "build.gradle", "build.gradle.kts", "go.mod", "pyproject.toml",
             "requirements.txt", "Cargo.toml", "pubspec.yaml", "Gemfile", "composer.json", "mix.exs")
FLUTTER_PLATFORMS = {"android", "ios", "macos", "linux", "windows", "web"}
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
_PORT_VAR = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*PORT)\s*=\s*\"?(\d{2,5})\"?\s*(?:#.*)?$", re.M)
_PORT_NEAR = re.compile(r"(?i)(?:\bport\b|_port\b|--port|-p)\s*[=:]?\s*[\"']?(\d{2,5})\b")
_HOST_PORT = re.compile(r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})\b")
_DEFAULT_IN_SH = re.compile(r"\$\{([A-Z][A-Z0-9_]*PORT):[-=](\d{2,5})\}")
_COMPOSE_PORT = re.compile(r"^\s*-\s*[\"']?(?:[\d.]+:)?(?:\$\{[A-Z0-9_]+:-)?(\d{2,5})\}?:(\d{2,5})(?:/\w+)?[\"']?\s*$", re.M)


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def app_type(work: str) -> str:
    """The kind of app: the template's type (``.app-template/template.json``), else what the lead declared
    (``.cc/app.json``), else "" (unknown: the contract applies)."""
    for rel in (os.path.join(".app-template", "template.json"), os.path.join(".cc", "app.json")):
        try:
            data = json.loads(_read(os.path.join(work, rel)) or "{}")
        except ValueError:
            data = {}
        if isinstance(data, dict) and str(data.get("type") or "").strip():
            return str(data["type"]).strip().lower()
    return ""


NO_SERVER = ("cli",)   # a command-line tool: a Dockerfile, but nothing to start and stop


def applies(work: str) -> bool:
    """Every build but a library's, once there is code to run."""
    if app_type(work) == "library" or not work or not os.path.isdir(work):
        return False
    return bool(components(work)) or any(os.path.exists(os.path.join(work, f)) for f in LAUNCH_FILES)


def components(work: str) -> list[str]:
    """The app's parts: each folder (the root included, as ".") holding a manifest of its own, two levels deep at most.
    A web front end and an API in one repository are two parts; a monorepo's workspace root is not a part of its own
    when its parts have manifests."""
    found = []
    for root, dirs, files in os.walk(work):
        rel = os.path.relpath(root, work)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP and not d.startswith("."))
        if rel != "." and rel.count(os.sep) >= 2:
            dirs[:] = []
        if any(m in files for m in MANIFESTS):
            found.append(rel)
        if "pubspec.yaml" in files:
            # A Flutter app is one part: its android/, ios/, web/ ... are the platforms' projects (android/ and
            # android/app have Gradle files of their own), not parts that each need a Dockerfile.
            dirs[:] = [d for d in dirs if d not in FLUTTER_PLATFORMS]
    if len(found) > 1 and "." in found:
        found.remove(".")   # the workspace root of a repository with parts of its own
    return found


def dockerfiles(work: str) -> list[str]:
    out = []
    for root, dirs, files in os.walk(work):
        dirs[:] = [d for d in dirs if d not in _SKIP and not d.startswith(".")]
        out += [os.path.relpath(os.path.join(root, f), work) for f in files if f == "Dockerfile" or f.endswith(".Dockerfile")]
    return sorted(out)


def port_defaults(work: str) -> dict[str, int]:
    """Each port variable and its default: from ``.env.example`` and ``${NAME_PORT:-1234}`` in start.sh."""
    out: dict[str, int] = {}
    for name, port in _PORT_VAR.findall(_read(os.path.join(work, ".env.example"))):
        out[name] = int(port)
    for name, port in _DEFAULT_IN_SH.findall(_read(os.path.join(work, "start.sh"))):
        out.setdefault(name, int(port))
    return out


def busy_defaults(work: str) -> list[str]:
    """Where a default port is one the busy list holds: the port variables, start.sh and stop.sh, compose's host
    ports, and the dev-server and app-server configs that pin a port."""
    hits = []
    for name, port in port_defaults(work).items():
        if port in BUSY_PORTS:
            hits.append(f"{name}={port} (in .env.example or start.sh)")
    for rel in LAUNCH_FILES:
        for port in set(_PORT_NEAR.findall(_read(os.path.join(work, rel))) + _HOST_PORT.findall(_read(os.path.join(work, rel)))):
            if int(port) in BUSY_PORTS:
                hits.append(f"{rel}: port {port}")
    for rel in COMPOSE_FILES:
        for host, _container in _COMPOSE_PORT.findall(_read(os.path.join(work, rel))):
            if int(host) in BUSY_PORTS:
                hits.append(f"{rel}: host port {host} (map a free host port, e.g. \"${{DB_PORT:-18432}}:5432\")")
    for root, dirs, files in os.walk(work):
        dirs[:] = [d for d in dirs if d not in _SKIP and not d.startswith(".")]
        for f in files:
            if not re.fullmatch(r"(vite|vitest|next|nuxt|svelte|astro|webpack)\.config\.\w+|application(-\w+)?\.(ya?ml|properties)"
                                r"|settings\.py|config\.(ya?ml|toml|json)|package\.json", f):
                continue
            rel = os.path.relpath(os.path.join(root, f), work)
            text = _read(os.path.join(root, f))
            for port in set(_PORT_NEAR.findall(text) + _HOST_PORT.findall(text)):
                if int(port) in BUSY_PORTS:
                    hits.append(f"{rel}: port {port}")
    return sorted(set(hits))


def check(work: str) -> dict:
    """``{"applies", "ok", "problems"}``: what of the launch contract the tree does not keep (files, modes, ports)."""
    if not applies(work):
        return {"applies": False, "ok": True, "problems": []}
    problems = []
    server = app_type(work) not in NO_SERVER
    for rel in (LAUNCH_FILES if server else ()):
        path = os.path.join(work, rel)
        if not os.path.isfile(path):
            problems.append(f"{rel} is missing: the repository root has an executable {rel} "
                            + ("that starts every part in the background on SQLite and prints `READY <part> <url>` for each"
                               if rel == "start.sh" else "that stops what start.sh started"))
        elif not os.access(path, os.X_OK):
            problems.append(f"{rel} is not executable: `chmod +x {rel}` (and commit the mode)")
        elif not _read(path).startswith("#!"):
            problems.append(f"{rel} has no `#!/usr/bin/env bash` line")
    parts = components(work)
    files = dockerfiles(work)
    kind = app_type(work)
    if not files and kind != "library":
        problems.append("no Dockerfile: every app has one (multi-stage, non-root), one per part when it has several")
    elif len(parts) > 1 and len(files) < len(parts):
        problems.append(f"{len(parts)} parts ({', '.join(parts)}) but {len(files)} Dockerfile(s) ({', '.join(files)}): "
                        "each part that runs has its own")
    if len(parts) > 1 and not any(os.path.isfile(os.path.join(work, f)) for f in COMPOSE_FILES):
        problems.append(f"{len(parts)} parts ({', '.join(parts)}) and no docker-compose.yml: compose runs every part "
                        "with its database, with no edits")
    ports = port_defaults(work)
    if server and os.path.isfile(os.path.join(work, "start.sh")):
        if not ports:
            problems.append("no port variable: each port the app listens on is a `<PART>_PORT` variable with a default, "
                            "listed in .env.example and read by start.sh (`${API_PORT:-18100}`)")
        start = _read(os.path.join(work, "start.sh"))
        unread = [n for n in ports if n not in start and ". ./.env" not in start and "source .env" not in start]
        if unread:
            problems.append("start.sh does not read " + ", ".join(sorted(unread)) + ": every port can be overridden")
    busy = busy_defaults(work)
    if busy:
        problems.append("default ports a developer's machine already uses (Grafana, Postgres, Tomcat, Prometheus and "
                        "the like): " + "; ".join(busy[:12]) + (" …" if len(busy) > 12 else ""))
    env = _read(os.path.join(work, ".env.example"))
    m = re.search(r"^[ \t]*DATABASE_URL[ \t]*=[ \t]*(\S*)", env, re.M)   # not across a line break
    if m and m.group(1) and not m.group(1).lower().startswith(("sqlite", "file:", "jdbc:sqlite")):
        problems.append(f"DATABASE_URL in .env.example is `{m.group(1)}`: the default is SQLite under $DATA_DIR "
                        "(no setup); Postgres is an override")
    return {"applies": True, "ok": not problems, "problems": problems, "parts": parts, "ports": ports}


def report(result: dict) -> str:
    if result.get("ok"):
        return (f"the app keeps the launch contract: start.sh, stop.sh, ports {', '.join(f'{k}={v}' for k, v in sorted((result.get('ports') or {}).items()))}"
                if result.get("applies") else "a library: no launch contract")
    return (f"{len(result['problems'])} thing(s) off the launch contract (docs/APP_LAUNCH.md in the harness; the rules "
            "are in AGENTS.md):\n" + "\n".join(f"- {p}" for p in result["problems"]))


def legacy_gate(check: dict) -> bool:
    """Recognize only the checks the factory injected before run 0a50b625. Projects can use the same names."""
    return (check.get("id"), check.get("command")) in {
        ("app-launch", "harness: the app keeps the launch contract (start.sh, stop.sh, Docker, ports)"),
        ("app-starts", "python3 .cc/checks/app_starts.py"),
    }

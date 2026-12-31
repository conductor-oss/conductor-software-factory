"""Whether each toolchain a run uses can work inside the agents' sandbox (the run's tree is the only writable place).

Each toolchain was made to work in the sandbox one failure at a time: Go's build cache (run R069), npm and pip
(R187), Maven (R031), then Go's module cache (run face0176: five items reopened on "writing stat cache:
operation not permitted", 2026-12-03). This runs each pack's tools for real, under the same OS sandbox the agents get
(``codex sandbox``, workspace-write, the network the session may reach), with the environment the sessions get, and
reports every write the sandbox refused outside the tree, with the command and the path. It runs when a run is set up,
so a gap is named once, before a session spends money on it, instead of being found by its agents round after round.
"""
from __future__ import annotations

import glob
import os
import re
import shutil

REFUSED = re.compile(r"(operation not permitted|permission denied|EPERM|EACCES|read-only file system|"
                     r"Access is denied|could not create|cannot create|failed to create)", re.I)
PATH = re.compile(r"(/[^\s'\"`:,()]+)")

# In 182286dc npm refused to print a protected cache value inside a run
# worktree. Use the path supplied by the session and exercise npm's real
# resolver without installing over a workstream's dependencies or lock.
NPM_PROBE = ("npm", "package.json",
             'printf "%s\\n" "$npm_config_cache"; npm install --dry-run --no-audit --no-fund --ignore-scripts >/dev/null')

# Per pack: the tool that must exist, and the commands that make it read and write its caches in this project. Each
# runs in the project's own folder (the run's tree); a command whose project file is missing is skipped.
PROBES: dict[str, list[tuple[str, str, str]]] = {
    # (tool on PATH, project file it needs ("" for none), shell command)
    "go": [("go", "go.mod", "go env GOMODCACHE GOCACHE; go list -m all >/dev/null; go build ./... >/dev/null")],
    "node": [NPM_PROBE],
    "web": [NPM_PROBE],
    "python": [("python3", "", "python3 -m pip cache dir; python3 -m pip download --no-deps --quiet "
                           "--dest .cc-cache/tmp/doctor-pip six"),
               ("uv", "", "uv cache dir; uv venv --clear --quiet .cc-cache/tmp/doctor-venv")],
    "rust": [("cargo", "Cargo.toml", "echo $CARGO_HOME; cargo fetch --quiet; cargo build --quiet")],
    "jvm": [("mvn", "pom.xml", "mvn -q -B help:evaluate -Dexpression=settings.localRepository -DforceStdout; mvn -q -B -o validate"),
            ("gradle", "build.gradle", '(cd "$GRADLE_USER_HOME/caches" && pwd -P); gradle --offline -q help')],
    "dotnet": [("dotnet", "", "dotnet nuget locals all --list")],
    "ruby": [("bundle", "Gemfile", "bundle config get path; bundle install --quiet")],
    "flutter": [("flutter", "pubspec.yaml", "flutter --version >/dev/null; flutter pub get >/dev/null")],
}


def codex_bin() -> str:
    found = glob.glob(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".venv", "lib",
                                   "python3*", "site-packages", "codex_cli_bin", "bin", "codex"))
    return found[0] if found else (shutil.which("codex") or "")


def refused(output: str, tree: str) -> list[dict]:
    """The writes the sandbox refused outside the tree: each line that says so, with the path it names."""
    tree = os.path.realpath(tree)
    out = []
    for line in str(output or "").splitlines():
        if not REFUSED.search(line):
            continue
        paths = [p for p in PATH.findall(line) if not os.path.realpath(p).startswith(tree)
                 and not p.startswith(("/dev/", "/tmp/", "/private/tmp/"))]
        out.append({"line": line.strip()[:400], "path": paths[0] if paths else ""})
    return out


def outside(output: str, tree: str) -> list[str]:
    """Cache folders a tool printed that are not in the tree (the first lines of each probe print them)."""
    tree = os.path.realpath(tree)
    return [ln.strip() for ln in str(output or "").splitlines()
            if ln.strip().startswith("/") and " " not in ln.strip() and not os.path.realpath(ln.strip()).startswith(tree)]


SKIP = {"node_modules", ".git", ".cc-cache", ".cc-worktrees", "vendor", "target", "build", "dist", ".venv"}


def project_dir(tree: str, needs: str, depth: int = 3) -> str:
    """The folder of the tree's first ``needs`` file (the root first, then up to ``depth`` levels down): a monorepo keeps
    its web app's package.json in a subfolder, and a probe of the root alone checked nothing (run face0176)."""
    if os.path.exists(os.path.join(tree, needs)):
        return tree
    for root, dirs, files in os.walk(tree):
        rel = os.path.relpath(root, tree)
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
        if rel != "." and rel.count(os.sep) >= depth:
            dirs[:] = []
            continue
        if needs in files:
            return root
    return ""


def examine(tree: str, packs: list[str], env: dict, *, runner=None, sandbox: str = "") -> dict:
    """Run each pack's probes in ``tree`` under the agents' sandbox with ``env``: ``{"ok", "checked", "problems"}``."""
    if runner is None:
        from common import exec as ex
        runner = ex.run
    sandbox = sandbox or codex_bin()
    problems, checked, skipped = [], [], []
    seen = set()
    for pack in packs:
        for tool, needs, command in PROBES.get(pack, []):
            if (tool, needs, command) in seen:
                continue
            seen.add((tool, needs, command))
            where = project_dir(tree, needs) if needs else tree
            if not sandbox or not where or not shutil.which(tool, path=env.get("PATH")):
                why = "no sandbox" if not sandbox else "no matching project" if not where else "tool unavailable"
                skipped.append({"pack": pack, "tool": tool, "reason": why})
                continue
            # From the tree's root, as an agent's session runs (its writable root is the tree), into the project.
            import shlex
            line = command if where == tree else f"cd {shlex.quote(os.path.relpath(where, tree))} && {{ {command}; }}"
            argv = [sandbox, "sandbox", "-c", 'sandbox_mode="workspace-write"', "-c",
                     "sandbox_workspace_write.network_access=true", "--", "sh", "-c", "set -e; " + line]
            res = runner(argv, cwd=tree, env=env, check=False)
            text = (res.stdout or "") + (res.stderr or "")
            checked.append({"pack": pack, "tool": tool, "command": command, "exitCode": res.code})
            if res.code:
                problems.append({"pack": pack, "tool": tool, "command": command,
                                 "line": f"probe exited {res.code}", "path": ""})
            for r in refused(text, tree):
                problems.append({"pack": pack, "tool": tool, "command": command, **r})
            for p in outside(text, tree):
                problems.append({"pack": pack, "tool": tool, "command": command, "line": f"{tool} writes to {p}",
                                 "path": p})
    return {"ok": bool(checked) and not problems and not any(s["reason"] != "no matching project" for s in skipped),
            "backend": "codex sandbox" if sandbox else "unavailable", "scope": "toolchain cache probes only",
            "skipped": skipped, "checked": checked, "problems": problems}


MARKER = os.path.join(".cc-cache", "sandbox-doctor.json")
_RUNNING: set = set()


def signature(packs: list[str], env: dict) -> str:
    """What the result depends on: the packs, the variables that place their caches, and these probes."""
    import hashlib
    import json
    from common import stacks
    keys = {v for p in stacks.PACKS.values() for v in p.caches} | {"GOPROXY", "GOFLAGS", "MAVEN_OPTS", "PATH",
                                                                   "FLUTTER_SUPPRESS_ANALYTICS", "DART_SUPPRESS_ANALYTICS"}
    blob = json.dumps([2, codex_bin(), sorted(packs), sorted((k, str(env.get(k))) for k in keys), sorted(PROBES.items())], default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def ensure(tree: str, run: str = "") -> dict | None:
    """Examine ``tree`` once for its environment (in the background): its result is kept in the tree, and anything the
    sandbox refused is posted to ``run``'s board as a harness escalation (the people following are told) and a lesson
    the agents read. Returns the kept result when there is one for this environment, else None (started)."""
    import json
    import threading
    import time
    from common import check_execution, coding_agent, stacks
    try:
        packs = stacks.chosen(tree) or stacks.detect(tree)
        env = check_execution.inherited_environment(coding_agent._tool_cache_env(tree, sandbox=True))
    except Exception:  # noqa: BLE001 - a tree the harness cannot read is reported by the session itself
        return None
    sig = signature(packs, env)
    path = os.path.join(tree, MARKER)
    try:
        with open(path, encoding="utf-8") as fh:
            kept = json.load(fh)
        if kept.get("signature") == sig and kept.get("ok") and not kept.get("skipped"):
            return kept
    except (OSError, ValueError):
        pass
    if (tree, sig) in _RUNNING:
        return None
    _RUNNING.add((tree, sig))

    def work() -> None:
        try:
            res = {**examine(tree, packs, env), "signature": sig, "ts": time.time(), "packs": packs}
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(res, fh)
            if res["problems"] and run:
                report(run, res)
        except Exception as e:  # noqa: BLE001 - the doctor must never stop a session
            import logging
            logging.getLogger("coding-harness.sandbox-doctor").warning("sandbox doctor on %s: %s", tree, e)
        finally:
            _RUNNING.discard((tree, sig))
    threading.Thread(target=work, name="sandbox-doctor", daemon=True).start()
    return None


def report(run: str, res: dict) -> None:
    from common import team_board
    lines = sorted({f"{p['tool']} ({p['pack']}): {p['line']}" for p in res["problems"]})
    team_board.post_exception(run, "harness:sandbox-doctor", "Toolchain probe failed", "harness",
                              f"{res['backend']} in this checkout. Check the affected command in its executing "
                              "backend before inferring a restriction. " + " | ".join(lines[:8]))

"""Autonomous coding agent — a faithful Python implementation of the reference
configuration in ``docs/CLAUDE_AGENT_SDK.md`` §17.

Where ``common/claude.py``'s ``run_agent`` uses ``acceptEdits`` and an open tool
surface, this module locks the agent down the way the doc recommends for an
UNATTENDED worker:

  * ``permission_mode="dontAsk"`` — anything not pre-approved is denied outright
    rather than hanging on a prompt that no human will answer (doc §5).
  * an explicit ``allowed_tools`` surface + bare-name ``disallowed_tools`` to keep
    the network and git-mutation tools out of the agent's context (doc §6).
  * a non-bypassable ``PreToolUse`` hook that denies any file write escaping the
    worktree — the ONLY check that runs on every tool call (doc §5, §7.1).
  * the ``claude_code`` system-prompt preset with ``exclude_dynamic_sections`` so a
    fleet of workers shares one prompt-cache entry (doc §12).
  * ``setting_sources`` pinned + auto-memory disabled for reproducibility (doc §10).
  * optional forced JSON via ``output_format`` (doc §11).
  * shared run spending and checkpointed continuation after approval.

``run_coding_agent`` returns a uniform dict:
    {ok, status, result, structured, session_id, num_turns, tokens, cost_usd,
     files_written, denials, turn_log, error}
"""

from __future__ import annotations

from common import turn_history

import asyncio
import contextvars
import logging
import os
import re
import time
from typing import Any

from common.tool_policy import DEFAULT_ALLOWED_TOOLS, DEFAULT_DISALLOWED_TOOLS

import claude_agent_sdk as sdk

from . import backend_auth, check_execution, local_model
from .cost import usage_tokens
from .exec import run

_CLI_CHOICE: list[str | None] = []


def _cli_version(path: str) -> tuple[int, ...]:
    import re
    try:
        out = run([path, "--version"], check=False).stdout
    except OSError:
        return ()
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out or "")
    return tuple(int(x) for x in m.groups()) if m else ()


def claude_cli() -> str | None:
    """The Claude Code CLI every session runs: ``CONDUCTOR_CLAUDE_CLI`` when set, else the newer of the
    one bundled with the agent SDK and the one installed on the host (None = the SDK's own choice, the
    bundled one). The bundled CLI was 2.1.208 while 2.1.322 was installed: every session ran a CLI 114
    releases old that could not run Opus 5.5 at all, so the planner was stuck on the slower Opus 4.8
    (2026-11-11). Chosen once per process."""
    if _CLI_CHOICE:
        return _CLI_CHOICE[0]
    import shutil
    from pathlib import Path
    chosen = os.environ.get("CONDUCTOR_CLAUDE_CLI") or None
    if not chosen:
        bundled = Path(sdk.__file__).parent / "_bundled" / "claude"
        host = shutil.which("claude")
        if host and (not bundled.exists() or _cli_version(host) > _cli_version(str(bundled))):
            chosen = host
    _CLI_CHOICE.append(chosen)
    return chosen

log = logging.getLogger("coding_agent")

# Directories never worth listing in the file-tree prime (noise + huge).
_TREE_SKIP_DIRS = {".git", ".cc-worktrees", ".cc-cache","node_modules", ".venv", "venv",
                   "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache",
                   "dist", "build", "target", ".idea", ".vscode", ".next", ".gradle"}


def _file_tree(root: str, *, max_files: int = 400, max_chars: int = 8000) -> str:
    """Cheap, bounded listing of the working directory to prime the agent so it
    doesn't spend its first turn on `ls -R` / `Glob **/*`. Prefers `git ls-files`
    (respects .gitignore, includes untracked-but-not-ignored); falls back to a
    filtered walk for non-git dirs. Bounded in count + chars so a big repo can't
    bloat the prompt — a trailing note tells the agent the list was truncated."""
    files: list[str] = []
    try:
        r = run(["git", "-C", root, "ls-files", "--cached", "--others", "--exclude-standard"],
                check=False)
        if r.code == 0:
            files = [f for f in r.stdout.splitlines() if f.strip()]
    except Exception:  # noqa: BLE001 — priming is best-effort, never fatal
        files = []
    if not files:  # non-git dir, or git unavailable — bounded walk
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in _TREE_SKIP_DIRS]
                for fn in filenames:
                    rel = os.path.relpath(os.path.join(dirpath, fn), root)
                    files.append(rel)
                    if len(files) > max_files * 2:  # cap the walk itself
                        break
                if len(files) > max_files * 2:
                    break
        except OSError:
            return ""
    files = sorted(set(files))
    total = len(files)
    if total == 0:
        return "(the working directory is currently empty)"
    shown = files[:max_files]
    text = "\n".join(shown)
    if len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0]
        shown = text.splitlines()
    remaining = total - len(shown)
    if remaining > 0:
        text += f"\n… and {remaining} more file(s) (list truncated — use Glob/Grep for the rest)"
    return text

# Availability trim (doc §6): only these built-ins exist in the agent's context at
# all. Everything else (AskUserQuestion, TaskCreate/Update, Monitor, Agent, Skill,
# WebSearch/WebFetch, NotebookEdit, ...) is removed — cheaper per request and no
# wasted turns attempting tools that would only be denied.
DEFAULT_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep", "Bash"]

# Read-only tool surface — used to derive the Codex sandbox (read-only vs write).
_READ_ONLY_TOOLS = {"Read", "Grep", "Glob"}
# Searching and reading the web writes nothing in the tree: a read-only lead that may search keeps the read-only
# sandbox. Off unless a step asks for it (``web``): builders and testers never reach the web; a product team does.
WEB_TOOLS = ["WebSearch", "WebFetch"]


def _infer_backend(backend: str | None, model: str | None, endpoint: str | None = None) -> str:
    """Explicit `backend` wins; else infer from the model id; default 'claude'.
    gpt-*/o[1-4]*/codex-* → codex; gemini-* → antigravity; claude-* → claude. A model served locally
    (common/local_model.py) is never read by its id: `gpt-oss:20b` runs under the agent its tier names, Claude's
    when it names none."""
    if backend:
        return backend.strip().lower()
    if local_model.is_local(endpoint):
        return "claude"
    m = (model or "").lower()
    if m.startswith(("gpt", "o1", "o3", "o4", "codex")):
        return "codex"
    if m.startswith("gemini"):
        return "antigravity"
    return "claude"


def _external_context_paths(worktree: str, context_paths: list[str]) -> list[str]:
    """Return grants that need an additional filesystem read root.

    A path beneath the agent's current working directory is already readable by
    every backend.  Treating it as an external mount both rejects normal
    in-repository design docs and unnecessarily couples them to Claude.
    """
    root = os.path.realpath(worktree)
    return [path for path in context_paths
            if path != root and not path.startswith(root + os.sep)]


def _is_write_surface(tools: list[str] | None) -> bool:
    """True unless the tool surface is restricted to read-only tools. Lets a
    read-only planner (tools=[Read,Grep,Glob]) map to Codex's read-only sandbox."""
    if tools is None:
        return True
    return not set(tools).issubset(_READ_ONLY_TOOLS | set(WEB_TOOLS))


def with_web(tools, allowed_tools, disallowed_tools):
    """The tool lists of a session that may search and read the web: the web tools available and allowed, and
    taken off the refused list (an empty or missing one means the defaults, which refuse them)."""
    from .tool_policy import DEFAULT_DISALLOWED_TOOLS as _refused
    add = lambda xs: [*xs, *[t for t in WEB_TOOLS if t not in xs]]  # noqa: E731
    return (add(list(DEFAULT_TOOLS if tools is None else tools)),
            add(list(DEFAULT_ALLOWED_TOOLS if allowed_tools is None else allowed_tools)),
            [t for t in (disallowed_tools if disallowed_tools is not None else _refused) if t not in WEB_TOOLS])

# The tool that starts a sub-agent (Claude Code named it Task before Agent). Off unless a required skill starts
# sub-agents (common/skills.py `subagents`): team-review's personas each review in a sub-agent of their own.
SUBAGENT_TOOLS = ["Agent", "Task"]


def with_subagents(tools, allowed_tools, disallowed_tools):
    """The tool lists of a session whose required skill starts sub-agents: the sub-agent tool available, allowed, and
    off the refused list. A missing list is the default one, so the tool is added to what the session would have had."""
    def add(xs):
        return [*xs, *[t for t in SUBAGENT_TOOLS if t not in xs]]
    return (add(list(tools) if tools else DEFAULT_TOOLS), add(list(allowed_tools) if allowed_tools else DEFAULT_ALLOWED_TOOLS),
            [t for t in (disallowed_tools if disallowed_tools is not None else DEFAULT_DISALLOWED_TOOLS)
             if t not in SUBAGENT_TOOLS])


WORKER_SYSTEM_APPEND = (
    "You are an unattended conductor-code worker. There is no human to answer "
    "prompts. Work only inside the current working directory. You may create, edit, "
    "move, and delete files within it (use `git mv`/`git rm`/`mv`/`rm` for moves and "
    "deletions). Do not commit or push — the harness owns git — and do not run "
    "system-destructive commands (`rm -rf`, `sudo`). Finish the task in as few tool "
    "calls as possible.\n\n"
    "Every command is stopped after 2 minutes, and nothing keeps running in the background."
)
# The preset tells every agent to use a changed screen in a browser before it is done.
NO_BROWSER_TESTS = "\n\nThis build has no browser tests. Do not open the product in a browser, even if it says so above."

# This is appended to every backend's user prompt as well as the Claude system
# prompt.  Codex and Gemini do not consume Claude's system-prompt configuration,
# so keeping the boundary here makes it non-optional across all coding workers.
VERIFICATION_BOUNDARY = (
    "\n\n## Verification boundary (non-negotiable)\n"
    "Search the repository only. " + (BROWSER_RULE := "For browser work use the harness browser service via PLAYWRIGHT_SCENARIO. ") +
    "Request a missing tool by its executable name. Resolve dependencies normally using the project's "
    "build tool and configured repositories. If repository access is blocked, request network permission "
    "for the exact hostname. Report other session restrictions as kind sandbox. "
    "Preserve every acceptance check for the harness even when this session cannot run it. "
    "Run only build/test commands evidenced by the repository. If such a command "
    "fails because this execution sandbox denies sockets, file locks, "
    "or other OS facilities (for example 'Operation not permitted'), that is not "
    "a project-code failure. Report the exact command and blocker, then stop. Do "
    "not try to bypass the sandbox or change Gradle's daemon, cache, wrapper, "
    "file-lock listener, environment, or project configuration; do not create or "
    "commit cache artifacts. The independent verification worker runs approved "
    "commands in its disposable worktree."
)

# For every backend, when the session can run commands. An agent read a start script, ran it anyway as `./start.sh | tail`, and waited 6 minutes
# while the script printed the same error over and over. SESSION_COMMAND_ENV is the backstop.
WAITING_RULE = (
    "\n\n## Before you wait for a process\n"
    "This holds for everything that takes time or keeps running: servers, builds, test suites, installs, "
    "databases, containers.\n"
    "- Before you wait for it, you must know how to check its status: how you see that it is ready, that it is "
    "still working, and that it has failed. Find that out from the script, its help, its log or its status command.\n"
    "- Start whatever keeps running, and whatever you do not know, from a small program that writes the output to a "
    "file and checks the status every second. Stop waiting as soon as it is ready, has ended or reports an error.\n"
    "- Never wait for a command whose output you cannot see, for example behind `| tail`.\n"
    "- If you cannot find out how to check the status, do not wait for it. Find another way to run it.\n"
    "- Run a long build or test suite in parts. When something hangs or was stopped, read its output and find the "
    "cause. Never just wait longer or run it again unchanged."
)

# Same unconditional treatment as VERIFICATION_BOUNDARY, appended right after it
# (below) so neither a repo guide nor a caller-supplied promptTemplate can
# displace it. Grounded in an observed failure: a candidate that touched
# .github/workflows/*.yml got pushed, GitHub rejected the push because the
# harness's credential lacks the OAuth `workflow` scope, and the PR never
# opened at all -- an unrequested workflow-file edit silently blocks delivery.
SCOPE_BOUNDARY = (
    "\n\n## Change scope boundary (non-negotiable)\n"
    "Do not create or modify anything under .github/workflows/, or other CI/CD "
    "pipeline definitions, unless the task explicitly asks for a CI/workflow "
    "change. These files run with elevated privileges on GitHub and commonly "
    "need a credential scope the harness does not have; an unrequested edit "
    "here does not fail loudly -- it silently blocks the push and the pull "
    "request never opens."
)


TOOL_CACHE_DIR = ".cc-cache"

# The package registries and tool downloads a build needs. Claude's OS sandbox allows NO egress
# unless a session names domains, so every `npm install` an implementer ran answered 403 from the
# sandbox proxy and the build shipped untested while the prompt told it to install first (run
# R132: ten turns fighting the registry). Codex's workspace-write sandbox has network on.
from .allowed_domains import DEFAULT_ALLOWED_DOMAINS  # noqa: E402  (the one list; the console reads it too)


# Every Claude session's commands: 2 minutes, never in the background. An agent cannot ask for more. One gave a start
# script that hung 580 seconds. Of 2,861 commands three ran past 2 minutes, and all three hung. WORKER_SYSTEM_APPEND
# tells the agent about the limit, WAITING_RULE how to work with it.
SESSION_COMMAND_ENV = {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1", "BASH_DEFAULT_TIMEOUT_MS": "120000",
                       "BASH_MAX_TIMEOUT_MS": "120000"}


# The Claude models whose thinking can be returned summarized (adaptive thinking).
THINKING_SUMMARIZED = ("claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8", "claude-opus-5", "claude-sonnet-4-6",
                       "claude-sonnet-5", "claude-fable", "claude-mythos", "claude-haiku-5")


def java_tmpdir(options: str, folder: str) -> str:
    """JAVA_TOOL_OPTIONS with java.io.tmpdir set to `folder`, replacing any earlier setting of it."""
    kept = [o for o in options.split() if not o.startswith("-Djava.io.tmpdir=")]
    return " ".join([*kept, f"-Djava.io.tmpdir={folder}"])


def _tool_cache_env(worktree_abs: str, *, sandbox=False) -> dict[str, str]:
    """Build caches the sandboxed Bash can write. The OS sandbox allows writes only inside the worktree,
    so Go's default build cache (~/Library/Caches/go-build) made every `go build/vet/test` fail with
    'operation not permitted' and implementers shipped Go code they could never compile (run R069).
    The cache lives in the worktree under a git-excluded directory, so it is never committed."""
    from . import git
    cache = os.path.join(worktree_abs, TOOL_CACHE_DIR)
    # npm and pip too: `npm install` died on EPERM opening ~/.npm/_cacache from the sandbox, so a React
    # team's first three implementers could neither test nor build (run R187).
    # Maven and Gradle too: the sandbox denied writes to ~/.m2, so no backend agent could build or
    # verify a Spring Boot service (run R031).
    for sub in ("go-build", "tmp", "npm", "pip", "m2", "gradle"):
        os.makedirs(os.path.join(cache, sub), exist_ok=True)
    git.exclude_path(worktree_abs, f"/{TOOL_CACHE_DIR}/")
    git.exclude_generated(worktree_abs)
    # The browser is a host service over loopback (common/browser_service): the sandbox cannot launch
    # one, so a scenario connects to it instead and the implementer runs the check itself.
    from . import browser_service, device_service, jvm_profile, stacks, team_channel
    team_channel.install_client(worktree_abs)
    # A build agent never runs the acceptance checks: the round's measurement measures what the round did, once. Its
    # `run-check` made every agent re-run its part's checks, which the measurement then ran again (run R250). A
    # client left in a tree from before would wait forever for a harness that no longer serves it.
    try:
        os.remove(os.path.join(worktree_abs, ".cc-cache", "bin", "run-check"))
    except OSError:
        pass
    # Each platform pack's caches (common/stacks.py) for the packs this run uses: the sandbox writes only in the tree.
    # An app checked on a device (iOS simulator, Android emulator, Electron) gets the host's device service.
    packs = stacks.chosen(worktree_abs) or stacks.detect(worktree_abs)
    pack_env = {**stacks.cache_env(cache, packs), **device_service.ensure(worktree_abs, packs),
                # A build the fleet's JDK cannot run, on the JDK it declares when this host has it (R198).
                **(jvm_profile.java_env(worktree_abs) if "jvm" in packs else {})}
    # A QA run's tree (common/qa.py): its testers and the harness import the same kit and use the same load tools.
    if os.path.isfile(os.path.join(worktree_abs, ".cc", "qa", "app.json")):
        from . import qa_tools
        pack_env.update(qa_tools.env())
        # An agent's `qa-run --shared` asks the harness to start the run's shared instance, outside the sandbox
        # (common/qa_run.asks_harness); the harness's own runs are marked QA_RUN_BY=harness and start it themselves.
        pack_env["QA_SHARED_BY_HARNESS"] = "1"
    return {**pack_env, "CSF_PORT_CACHE": cache,
            "GOCACHE": os.path.join(cache, "go-build"), "GOTMPDIR": os.path.join(cache, "tmp"),
            "npm_config_cache": os.path.join(cache, "npm"), "PIP_CACHE_DIR": os.path.join(cache, "pip"),
            "PYTHONDONTWRITEBYTECODE": "1", "CI": "1",
            "MAVEN_OPTS": jvm_profile.maven_options(worktree_abs),
            "GRADLE_USER_HOME": jvm_profile.gradle_home(worktree_abs, sandbox=sandbox) if {"jvm", "android", "flutter", "react-native"} & set(packs) else os.path.join(cache, "gradle"),
            # A JVM on macOS takes its temporary folder from the OS (/var/folders/.../T), not from TMPDIR, and the
            # sandbox refuses writes there: a tester's own copy of a Spring Boot app could not make Tomcat's work
            # folder and exited 69 (QA run R056, 2026-12-04). Every JVM the session starts uses the tree's.
            "JAVA_TOOL_OPTIONS": java_tmpdir(os.environ.get("JAVA_TOOL_OPTIONS", ""), os.path.join(cache, "tmp")),
            # The tree's own tool bin first: `npm` there serializes installs across the teammates
            # sharing this tree (three concurrent installs left node_modules without jsdom, run R224).
            "CONDUCTOR_PATH_PREPEND": os.pathsep.join([os.path.join(cache, "bin"), *stacks.tree_bins(cache, packs)]),
            **browser_service.ensure(),
            # Everything this session starts carries its launch marker, so what it leaves running is
            # stopped when the session ends (run_coding_agent; check_execution.reap_marked).
            **({check_execution.LAUNCH_MARKER: m} if (m := _SESSION_MARKER.get()) else {})}


def _session_tool_env(worktree_abs: str, feedback, write: bool = True, measure_only: bool = False) -> dict[str, str]:
    """An agent session's tool environment, PATH included. The SDK merges ``env`` over the worker's own environment,
    and only check_execution.install_runtime_environment reads CONDUCTOR_PATH_PREPEND, so the tree's bin never came
    first on a Claude session's PATH: its `docker` was the real one, refused the socket (live proof, 2026-11-30), and
    the test-runner and npm wrappers (common/test_budget.py) never ran in a Claude session. Codex builds its
    environment with inherited_environment and always had them."""
    tools = {**_tool_cache_env(worktree_abs, sandbox=True), **_docker_ask(feedback)} if write else {}
    if measure_only:
        tools["CSF_MEASURE_ONLY"] = "1"
    # Restrict agent searches only. Measurement also uses _tool_cache_env.
    guard = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_bin")
    tools["CONDUCTOR_PATH_PREPEND"] = os.pathsep.join(filter(None, [guard, tools.get("CONDUCTOR_PATH_PREPEND")]))
    from . import capabilities
    return {**capabilities.agent_environment(worktree_abs), **tools,
            "PATH": check_execution.inherited_environment(tools)["PATH"]}


def _docker_ask(feedback=None) -> dict[str, str]:
    """A sandboxed session's `docker` and `with-docker` ask the harness to run the command outside the sandbox
    (common/docker_relay.py). Every session serves its own tree's asks (run_coding_agent, _serve_docker), so every
    sandboxed session asks: run R142's verifiers, which have no board watcher, were refused the socket while
    its build items ran Docker through the harness."""
    from . import docker_relay
    return {docker_relay.ASK_ENV: "1"}


_SESSION_MARKER: contextvars.ContextVar[str] = contextvars.ContextVar("conductor_session_marker", default="")
# A build without browser tests: its sessions are not told to use the browser. They can still reach it.
_BROWSER_TESTS: contextvars.ContextVar[bool] = contextvars.ContextVar("conductor_browser_tests", default=True)


# No agent waits by sleeping. QA testers ran their test in the background and slept 90 to 150 seconds before reading
# its output, where the run itself took 11 to 17: 25 minutes of sleep in QA run R165, 48 in R242 (2026-12-04,
# the person: "QA MUST not have such long sleeps"). A command runs in the foreground and the tool returns when it
# ends (two minutes by default, ten with `timeout`); a short pause in a retry loop is allowed.
MAX_SLEEP_S = 10
_SLEEP = re.compile(r"(?<![\w.-])sleep\s+(\d+(?:\.\d+)?)([smh]?)\b")
SLEEP_REFUSAL = ("Refused: `sleep {seconds:.0f}`. Do not wait by sleeping. Run the command in the FOREGROUND and read "
                 "its output when it returns: the tool waits for it (2 minutes by default; pass `timeout` up to 600000 "
                 "ms for longer). Never start it in the background to poll it: `.cc-cache/bin/qa-run` returns when its "
                 "test ends, and prints why when it has to wait (a start-up, the app's turn). A pause of at most "
                 f"{MAX_SLEEP_S} s inside a retry loop is fine.")


_QA_RUN_IN_BACKGROUND = re.compile(r"qa-run\b(?:[^;|\n&]|(?<=[<>])&|&(?=>))*(?<![&<>])&(?![&>])")   # not `2>&1`, not `&&`
QA_RUN_REFUSAL = ("Refused: `qa-run` started in the background. Run it in the FOREGROUND and read its output when it "
                  "returns: it returns when the test ends (seconds), and prints why when it waits (the shared instance "
                  "starting, the app's turn). Background polling wastes turns and can miss the final output.")


_QA_RUN_CUT_SHORT = re.compile(r"(?<![\w-])g?timeout\s[^;|&\n]*?\bqa-run\b")   # `timeout [opts] N ... qa-run`
QA_RUN_CUT_SHORT_REFUSAL = ("Refused: `timeout` around `qa-run`. Run it as it is: it ends when the test ends, and while it waits "
                          "(the shared instance starting, a build, the app's turn) it says so every 15 seconds. "
                          "An external deadline can stop a shared build before the test even starts.")


def refused_command(command: str, *, measure_root: str = "") -> str:
    """Preflight explicit commands, including an absolute find outside PATH."""
    import shlex
    if "find" in command:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        searching = False
        try:
            for token in lexer:
                if token in (";", "&&", "||", "|", "&"):
                    searching = False
                elif os.path.basename(token) == "find":
                    searching = True
                elif searching and token.startswith("/") and os.path.realpath(token) == "/":
                    return "Refused filesystem-wide find. Search the repository instead."
        except ValueError:
            return "Cannot parse the search command. Use an explicit repository path."

    if measure_root:
        from . import test_budget
        if test_budget.reserved_invocation(measure_root, command):
            return test_budget.RESERVED
    waited = long_sleep(command)
    if waited:
        return SLEEP_REFUSAL.format(seconds=waited)
    if _QA_RUN_IN_BACKGROUND.search(command or ""):
        return QA_RUN_REFUSAL
    if _QA_RUN_CUT_SHORT.search(command or ""):
        return QA_RUN_CUT_SHORT_REFUSAL
    return ""


def long_sleep(command: str) -> float:
    """The longest `sleep` in a shell command, in seconds, when it is over ``MAX_SLEEP_S``; else 0."""
    worst = 0.0
    for n, unit in _SLEEP.findall(command or ""):
        worst = max(worst, float(n) * {"": 1, "s": 1, "m": 60, "h": 3600}[unit])
    return worst if worst > MAX_SLEEP_S else 0.0


def _worktree_guard(worktree_abs: str, write_roots: list[str] | None = None, *, measure_only=False, readiness=None) -> sdk.HookMatcher:
    """Guard Bash commands and deny Write/Edit escaping the worktree.

    This is the inner-layer guard the doc calls the only check that runs on EVERY
    tool call. It denies refused commands and out-of-scope writes, passing other calls through
    ({} == no decision) so the permission flow (dontAsk + allowed_tools) decides.
    """
    root = os.path.realpath(worktree_abs)
    # This can only tighten the normal worktree boundary.  Absolute paths and
    # ``..`` escapes are rejected; an empty/omitted list preserves the existing
    # whole-worktree contract for every current workflow.
    allowed: list[str] = []
    for value in write_roots or []:
        candidate = os.path.realpath(os.path.join(root, str(value)))
        if candidate == root or candidate.startswith(root + os.sep):
            allowed.append(candidate)

    async def guard(input_data, tool_use_id, context):  # noqa: ANN001
        try:
            tool_input = input_data.get("tool_input") or {}
            refused = (refused_command(str(tool_input.get("command") or ""), measure_root=root if measure_only else "")
                       if input_data.get("tool_name") == "Bash" else "")
            if refused:
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": refused,
                    }
                }
            path = tool_input.get("file_path") or tool_input.get("notebook_path")
            if path:
                target = os.path.realpath(path if os.path.isabs(path)
                                          else os.path.join(root, path))
                from . import permissions
                rule = permissions.policy("write", target, root)
                if rule and rule[0] == "deny":
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": (
                                f"Write to {target} refused ({rule[1]}). "
                                "stay inside your working directory."
                            ),
                        }
                    }
                if write_roots and not any(target == base or target.startswith(base + os.sep)
                                       for base in allowed):
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "deny",
                            "permissionDecisionReason": (
                                f"Write to {target} is outside this task's allowed write roots: "
                                + ", ".join(allowed)
                            ),
                        }
                    }
                if rule is None:
                    if not readiness:
                        raise PermissionError("An approver must authorize changes to agent settings")
                    await asyncio.to_thread(readiness.authorize_write, target)
                    if os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path)) != target:
                        raise PermissionError("Write target changed during approval")
        except PermissionError as e:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": str(e)}}
        except Exception as e:  # noqa: BLE001 — a hook must never crash the agent
            log.warning("worktree guard error (denying): %s", e)
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": "Could not validate the tool call."}}
        return {}

    return sdk.HookMatcher(matcher="Bash|Write|Edit|NotebookEdit", hooks=[guard])


def _feedback_hook(watcher) -> sdk.HookMatcher:
    """PostToolUse hook: after every tool call, hand the watcher a turn boundary (off the event loop —
    it reads the board and may snapshot git). Never raises into the agent: a board read failure costs
    one missed poll, not the session."""
    async def on_post_tool(input_data, tool_use_id, context):  # noqa: ARG001
        if (input_data or {}).get("agent_id"):
            return {}  # a subagent's tool call; the top-level session owns feedback
        data = input_data or {}
        tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        target = (tool_input.get("file_path") or tool_input.get("command") or tool_input.get("pattern")
                  or tool_input.get("path") or "")
        tool = f"{data.get('tool_name') or 'tool'} {str(target)[:160]}".strip()
        try:
            if data.get("tool_name") == "Bash" and hasattr(watcher, "record_command"):
                watcher.record_command(tool_input, data.get("tool_response"))
            return await asyncio.to_thread(watcher.on_tool_call, tool)
        except Exception as e:  # noqa: BLE001
            log.warning("feedback hook failed (poll skipped): %s", e)
            return {}
    return sdk.HookMatcher(matcher=None, hooks=[on_post_tool])


def _feedback_stop_hook(watcher) -> sdk.HookMatcher:
    """Stop hook: one last board poll when the agent tries to finish, so feedback that arrived during its
    final tool-free turn is not lost (it either continues the session or marks it interrupted)."""
    async def on_stop(input_data, tool_use_id, context):  # noqa: ARG001
        try:
            return await asyncio.to_thread(watcher.on_stop)
        except Exception as e:  # noqa: BLE001
            log.warning("feedback stop hook failed (poll skipped): %s", e)
            return {}
    return sdk.HookMatcher(matcher=None, hooks=[on_stop])


def _summarize_tool(block: sdk.ToolUseBlock) -> str:
    """Human-readable one-liner for a single tool call, surfacing the salient arg.

    Bash → the command; file tools → the path; search tools → the pattern; anything
    else → a compact JSON of its input. This is what shows up in each turn's
    ``commands`` list."""
    import json as _json

    name = block.name
    inp = block.input if isinstance(block.input, dict) else {}
    if name == "Bash":
        return f"$ {inp.get('command', '')}".rstrip()
    if name in ("Write", "Edit", "MultiEdit", "NotebookEdit", "Read"):
        return f"{name} {inp.get('file_path') or inp.get('notebook_path') or ''}".rstrip()
    if name in ("Glob", "Grep"):
        return f"{name} {inp.get('pattern', '')}".rstrip()
    if name == "Agent":
        return f"Agent {inp.get('subagent_type', '')}: {inp.get('description', '')}".rstrip()
    # Fallback: tool name + compact input (capped so a huge arg can't bloat output).
    blob = _json.dumps(inp, ensure_ascii=False)
    if len(blob) > 300:
        blob = blob[:300] + "…"
    return f"{name} {blob}".rstrip()


async def _drive(prompt: str, options: sdk.ClaudeAgentOptions,
                 on_turn=None, *, pause_network=False, meter=None, offset=None, recovery_schema=None) -> dict[str, Any]:
    """Iterate the query to completion, collecting turns, denials and the result.

    Drains the stream fully rather than breaking on ResultMessage — trailing system
    events can arrive after it (doc §3, gotcha #20).
    """
    result: sdk.ResultMessage | None = None
    session_id: str | None = None
    turns: list[dict[str, Any]] = []      # structured per-turn record (the output array)
    turn_log: list[str] = []              # one-line strings for the Conductor logs tab
    command_times: list = []              # [seconds since the session started, command]
    started_at = time.monotonic()
    denials: list[str] = []
    # Every StructuredOutput payload the agent submitted, in full (the turn log caps each command at
    # 300 chars). The validator rejects a payload the model mangled — the retrospective of run R182
    # put its 'learnings' array inside the 'summary' string as tagged text, 8 attempts out of 9 — and
    # the agent then sent a placeholder to get past it. The consumer salvages the real payload from here.
    structured_attempts: list[dict[str, Any]] = []
    turn = 0

    bash_calls = set()
    trace_calls = {}
    stream_error: str | None = None
    # A session ends when it has handed in its result: once the StructuredOutput tool accepted the agent's answer,
    # the harness waits a short grace for the CLI's own end, then closes the stream. The CLI otherwise waits for any
    # command it moved to the background (run R202: a `go vet` past its timeout kept a finished item alive
    # ~30 min); run_coding_agent's cleanup then stops what the session left running.
    done = {"at": None, "payload": None, "ids": set(), "cost": {}}
    try:
        async for msg in _until_result(sdk.query(prompt=prompt, options=options), done):
            if isinstance(msg, sdk.SystemMessage):
                # session_id is nested in SystemMessage.data in Python (doc §10).
                if msg.subtype == "init":
                    session_id = (msg.data or {}).get("session_id")
                    turn_history.session_started(on_turn, session_id)
            elif isinstance(msg, sdk.AssistantMessage):
                turn += 1
                blocks = msg.content or []
                tool_blocks = [b for b in blocks if isinstance(b, sdk.ToolUseBlock)]
                turn_history.event(turn)
                for b in tool_blocks:
                    if b.name == "Bash":
                        bash_calls.add(b.id)
                    if turn_history.recorder():
                        path = b.input.get("file_path") if b.name in {"Read", "Edit", "Write"} and isinstance(b.input, dict) else ""
                        turn_history.event(turn, b.name, "started", call_id=b.id, path=path)
                        trace_calls[b.id] = (turn, b.name)
                    if b.name == "StructuredOutput" and isinstance(b.input, dict):
                        structured_attempts.append(b.input)
                        del structured_attempts[:-3]
                        done["ids"].add(getattr(b, "id", None))
                        done["candidate"] = b.input
                        done["candidate_id"] = b.id
                if getattr(msg, "usage", None):
                    # priced per message (the CLI's final cost never arrives when the stream is closed early)
                    message_id = getattr(msg, "message_id", None) or getattr(msg, "id", None) or turn
                    done["cost"][message_id] = (getattr(msg, "model", None) or options.model or "Unknown", msg.usage)
                if meter and tool_blocks and any(b.name != "StructuredOutput" for b in tool_blocks):
                    from common.cost import price_usage
                    usd = sum(price_usage(u, m) for m, u in done["cost"].values())
                    tokens = sum(usage_tokens(u) for _, u in done["cost"].values())
                    if not await meter.observe(usd + (offset or {}).get("cost_usd", 0),
                                               tokens + (offset or {}).get("tokens", 0)):
                        done["pause"] = True
                commands = [("Tool unavailable: " if b.name == "Bash" and "Bash" not in (options.tools or []) else "")
                            + _summarize_tool(b) for b in tool_blocks]
                # A short slice of the assistant's prose that accompanied the tool calls,
                # so a turn with no commands (thinking / final summary) still says something.
                text = " ".join(
                    b.text.strip() for b in blocks if isinstance(b, sdk.TextBlock) and b.text.strip()
                )
                # The model's thinking is a turn of its own, and its text is left out unless it is asked for summarized.
                thoughts = [b.thinking.strip() for b in blocks if isinstance(b, sdk.ThinkingBlock)]
                if thoughts and not text and not tool_blocks:
                    text = "Thinking" + (": " + " ".join(t for t in thoughts if t) if any(thoughts) else "")
                tok = usage_tokens(msg.usage) if msg.usage else 0
                turns.append({
                    "turn": turn,
                    "commands": commands,
                    "tools": [b.name for b in tool_blocks],
                    "text": (text[:300] + "…") if len(text) > 300 else text,
                    "tokens": tok,
                })
                turn_log.append(f"turn={turn} commands={commands or '[]'} tokens={tok}")
                command_times.extend([round(time.monotonic() - started_at, 1), str(c)[:200]] for c in commands or [])
                if on_turn is not None:
                    # Interim snapshot for progress reporting. Cost isn't known until
                    # the ResultMessage, so report the running token sum meanwhile.
                    try:
                        on_turn({
                            "status": "IN_PROGRESS",
                            "turns": list(turns),
                            "numTurns": turn,
                            "tokenUsed": sum(t["tokens"] for t in turns),
                            "sessionId": session_id or "",
                        })
                    except Exception:  # noqa: BLE001 — never let reporting break the loop
                        pass
            elif isinstance(msg, sdk.ResultMessage):
                result = msg
            elif isinstance(msg, getattr(sdk, "UserMessage", ())):
                for b in (msg.content if isinstance(msg.content, list) else []):
                    from .capabilities import violations, denied_host
                    for denial in violations(getattr(b, "content", "")):
                        if denial not in denials:
                            denials.append(denial)
                        if pause_network and getattr(b, "tool_use_id", "") in bash_calls:
                            if host := denied_host(denial):
                                done["blocked"] = host
                    receipt = trace_calls.pop(getattr(b, "tool_use_id", ""), None)
                    if receipt:
                        turn_history.event(*receipt, "failed" if getattr(b, "is_error", False) else "completed", call_id=b.tool_use_id)
                    # A QA planner can put the remaining JSON fields inside its summary.
                    # Recover only the rejected handoff itself. Missing or invalid fields
                    # still need the planner, and a tool denial can never submit an answer.
                    if (recovery_schema and getattr(b, "is_error", False) and getattr(b, "tool_use_id", None)
                            and b.tool_use_id == done.get("candidate_id")
                            and str(b.content).startswith("Output does not match required schema:")):
                        from .structured_output import salvage
                        fixed = salvage([done["candidate"]], recovery_schema)
                        if fixed and fixed != done["candidate"]:
                            done["payload"] = fixed
                            done["salvaged"] = True
                            turn_log.append("Recovered rejected QA handoff and validated all fields against the task schema")
                    if (getattr(b, "tool_use_id", None) in done["ids"] and not getattr(b, "is_error", False)
                            and "successfully" in str(getattr(b, "content", ""))):
                        done["payload"], done["at"] = done.get("candidate"), time.monotonic()
    except Exception as e:  # noqa: BLE001
        # SDK doc gotcha #19: on an error result (error_max_budget_usd)
        # the CLI exits nonzero and the stream raises AFTER yielding the ResultMessage —
        # as a bare Exception("Claude Code returned an error result: ..."), not a
        # ClaudeSDKError (see _internal/query.py receive_messages). Keep everything we
        # collected — losing session_id here would break retry-as-resume exactly when
        # it's needed. Re-raise only if we truly got nothing (a genuine
        # startup/connection failure).
        if result is None and session_id is None:
            raise
        stream_error = f"{type(e).__name__}: {e}"

    if result is None:
        from .cost import price_usage
        models = {}
        for model, counts in done["cost"].values():
            entry = models.setdefault(model, {"basis": "estimated", "costUSD": 0})
            for output, source in (("inputTokens", "input_tokens"), ("outputTokens", "output_tokens"),
                                   ("cacheReadInputTokens", "cache_read_input_tokens"),
                                   ("cacheCreationInputTokens", "cache_creation_input_tokens")):
                entry[output] = entry.get(output, 0) + int(counts.get(source) or 0)
            entry["costUSD"] += price_usage(counts, model)
        metered = {"model_usage": models, "tokens": sum(usage_tokens(counts) for _, counts in done["cost"].values()),
                   "cost_usd": round(sum(entry["costUSD"] for entry in models.values()), 6)}
    if result is None and done["payload"] is not None:
        return {"ok": True, "status": "success", "result": "", "structured": done["payload"],
                "structured_salvaged": bool(done.get("salvaged")),
                "structured_attempts": structured_attempts, "session_id": session_id, "num_turns": turn,
                "turns": turns, **metered,
                "denials": denials, "denied_writes": [],
                "turn_log": turn_log + ["ended by the harness: the result was handed in; the session was not waited on"],
                "error": None}
    if result is None:
        return {"ok": False, "status": "budget_pause" if done.get("pause") else "network_blocked" if done.get("blocked") else "no_result",
                "blockedHost": done.get("blocked"), "result": "", "structured": None,
                "structured_attempts": structured_attempts,
                "session_id": session_id, "num_turns": turn, "turns": turns, **metered,
                "denials": denials, "denied_writes": [], "turn_log": turn_log,
                "error": stream_error or "no ResultMessage from agent"}

    refused = [d if isinstance(d, dict) else {} for d in (getattr(result, "permission_denials", None) or [])]
    denials += [f"{d.get('tool_name', '?')}: {d.get('tool_input', '')}" for d in refused]
    # The files the worktree guard refused to let the agent write, kept structured (not only as the
    # log line above) so the Lead can act on them: an implementer denied a file outside its write
    # roots is the signal that its scope was sliced too narrowly (st-lru / store.go, run face0287).
    denied_writes = []
    for d in refused:
        if d.get("tool_name") not in ("Write", "Edit", "NotebookEdit"):
            continue
        inp = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        if path and path not in denied_writes:
            denied_writes.append(path)
    from .usage import token_parts
    model_usage, cost = getattr(result, "model_usage", None) or {}, result.total_cost_usd or 0.0
    if options.resume and result.usage:
        # A resumed session reports the cost of everything it ever did, so a second pass of $0.18 was charged as
        # $0.66. Its token counts are this pass's own: price those.
        from .cost import price_usage
        model = next((name for name, _ in reversed(done["cost"].values())), options.model or "Unknown")
        cost = price_usage(result.usage, model)
        model_usage = {model: {**token_parts(result.usage), "costUSD": cost, "basis": "estimated"}}
    return {
        "token_parts": token_parts(result.usage or {}),
        "ok": not result.is_error,
        "status": result.subtype,
        "result": result.result or "",
        "structured": result.structured_output,
        "structured_attempts": structured_attempts,
        "session_id": result.session_id or session_id,
        "num_turns": result.num_turns,
        "turns": turns,
        "tokens": usage_tokens(result.usage),
        "model_usage": model_usage,
        "reported_cost": result.total_cost_usd is not None,
        "cost_usd": cost,
        "denials": denials,
        "denied_writes": denied_writes,
        "turn_log": turn_log,
        "command_times": command_times,
        "error": ("; ".join(result.errors) if getattr(result, "errors", None) else None)
                 or stream_error,
    }


def _combine_sessions(first, more, note):
    cost = (first.get("cost_usd") or 0.0) + (more.get("cost_usd") or 0.0)
    merged = {}
    for part in (first, more):
        for name, data in (part.get("model_usage") or {}).items():
            entry = merged.setdefault(name, {})
            if data.get("basis") == "estimated":
                entry["basis"] = "estimated"
            for key in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens", "costUSD"):
                entry[key] = entry.get(key, 0) + (data.get(key) or 0)
    return {**more, "cost_usd": cost, "model_usage": merged,
            "num_turns": (first.get("num_turns") or 0) + (more.get("num_turns") or 0),
            "tokens": (first.get("tokens") or 0) + (more.get("tokens") or 0),
            "turns": (first.get("turns") or []) + (more.get("turns") or []),
            "turn_log": (first.get("turn_log") or []) + [note]
                        + (more.get("turn_log") or [])}


RESULT_GRACE_S = 20.0
async def _until_result(stream, done: dict):
    """The session's messages until it ends, or until ``RESULT_GRACE_S`` after its result was accepted."""
    it = stream.__aiter__()
    try:
        while True:
            wait = None if done["at"] is None else max(RESULT_GRACE_S - (time.monotonic() - done["at"]), 0.0)
            try:
                msg = await (asyncio.wait_for(it.__anext__(), wait) if wait is not None else it.__anext__())
            except StopAsyncIteration:
                return
            except asyncio.TimeoutError:
                log.info("session handed in its result %.0f s ago and is still running: ending it", RESULT_GRACE_S)
                return
            yield msg
            if done.get("blocked") or done.get("pause") or done.get("salvaged"):
                return
    finally:
        aclose = getattr(it, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:  # noqa: BLE001 - closing a finished session never fails the result
                pass


RUN_WATCH_INTERVAL_S = 15.0
# The largest single message a Claude session may send back (see _run_session): far above any image the API accepts.
SESSION_MESSAGE_BUFFER_BYTES = 64 * 1024 * 1024
# How often a session's requests to the harness (a check, the shared QA instance) are looked for: a polling interval
# (AGENTS.md, Conductor Timeout Policy), the most an agent waits before the harness starts what it asked for.
SERVE_INTERVAL_S = 2.0


async def _serve_docker(worktree: str, session: "asyncio.Future", readiness) -> None:
    """Run what the session asks to run with Docker (common/docker_relay.py) while it waits for the answer: every
    session, with a board watcher or without (a verifier, a reviewer, a lead)."""
    from . import docker_relay
    tree = os.path.realpath(worktree)
    while not session.done():
        await asyncio.sleep(SERVE_INTERVAL_S)
        try:
            await asyncio.to_thread(docker_relay.serve, tree, readiness)
        except Exception:  # noqa: BLE001 - the next tick tries again
            log.warning("serving the session's docker requests failed", exc_info=True)


async def _serve_requests(feedback, session: "asyncio.Future") -> None:
    """Start what the session asks the harness for while it waits for the answer (feedback.serve)."""
    while not session.done():
        await asyncio.sleep(SERVE_INTERVAL_S)
        try:
            await asyncio.to_thread(feedback.serve)
        except Exception:  # noqa: BLE001 - the next tick, or the session's next tool call, tries again
            log.warning("serving the session's requests failed", exc_info=True)


async def _stop_with_run(feedback, session: "asyncio.Future") -> bool:
    """Cancel ``session`` the moment its run is no longer running, whatever the session is doing (a turn with no
    tool call never reaches the board watcher's stop). True when it did."""
    while not session.done():
        await asyncio.sleep(RUN_WATCH_INTERVAL_S)
        status = await asyncio.to_thread(feedback._run_status)
        if status and status not in ("RUNNING", "PAUSED"):
            feedback.interrupted_by = {"key": feedback.RUN_STOP_KEY, "text": f"the run is {status.lower()}",
                                       "by": "harness"}
            session.cancel()
            return True
    return False


async def run_coding_agent(*args, **kwargs) -> dict:
    """Re-enter the same provider session after funding, with a fresh usage interval."""
    from common import run_budget
    kwargs.pop("max_budget_usd", None)  # Legacy task and Python inputs cannot cap a session.
    inputs = kwargs.get("session_inputs") or {}
    run = kwargs.get("usage_run") or inputs.get("spendRunId") or getattr(kwargs.get("feedback"), "run", "")
    author = kwargs.pop("spend_author", None) or inputs.get("spendAuthor")
    prior = None
    while True:
        meter = await asyncio.to_thread(run_budget.Meter, run, author, kwargs.get("model"),
                                        local=local_model.is_local(kwargs.get("endpoint")))
        try:
            await meter.ready(kwargs.get("permission_ended"), kwargs.get("on_turn"))
            result = await _attempt(*args, **kwargs, meter=meter)
        except run_budget.Denied as exc:
            return {**(prior or {}), "ok": False, "status": "budget_denied", "error": str(exc),
                    "tokens": (prior or {}).get("tokens", 0), "cost_usd": (prior or {}).get("cost_usd", 0),
                    "num_turns": (prior or {}).get("num_turns", 0), "turns": (prior or {}).get("turns", []),
                    "denials": [], "result": "", "structured": None, "turn_log": []}
        if prior:
            result = _combine_sessions(prior, result, "Run budget increased")
        if result.get("status") != "budget_pause" or not result.get("session_id"):
            return result
        prior = result
        kwargs["resume_session_id"] = result["session_id"]
        args = ()
        kwargs["prompt"] = "The run budget is available again. Continue the interrupted assignment from your last action."


async def _attempt(*args, **kwargs) -> dict:
    """Run one agent session (``_run_session``), then stop anything it left running: an app or server
    an agent started in the background outlives its shell, and a Codex session's `start.sh` held the
    app's ports for the rest of run R067. The session is over, so this is cleanup, not a deadline."""
    from . import launch_guard
    marker = check_execution.new_launch_marker()
    guard = launch_guard.Guard(marker)
    try:
        return await _guarded_attempt(marker, *args, **kwargs)
    finally:
        await asyncio.to_thread(guard.close)


async def _guarded_attempt(marker, *args, **kwargs):
    kwargs.pop("max_turns", None)  # Pre-upgrade Python callers may still supply the retired option.
    feedback = kwargs.get("feedback")
    usage_run = kwargs.pop("usage_run", "") or getattr(feedback, "run", "") or ""
    trace_run = await asyncio.to_thread(turn_history.current_run)
    worktree = kwargs.get("worktree") or (args[1] if len(args) > 1 else "")
    endpoint = kwargs.get("endpoint")
    backend_name = _infer_backend(kwargs.get("backend"), kwargs.get("model"), endpoint)
    # Chore, sizing and architect decisions can enter without the coding_agent task.
    # Resolve at the last shared boundary. A deliberately empty list stays closed.
    from . import capabilities
    inputs = kwargs.pop("session_inputs", {})
    if inputs.get("templateKey") in ("qa_plan", "qa_evaluate"):
        kwargs["recover_handoff"] = True
    run = inputs.get("feedbackRunId") or inputs.get("spendRunId") or inputs.get("runId") or usage_run
    if kwargs.get("allowed_domains") is None:
        domains, roots = await asyncio.to_thread(capabilities.session, {**inputs, "feedbackRunId": run}, worktree)
        kwargs["allowed_domains"] = domains
        kwargs.setdefault("granted_roots", roots)
        if inputs.get("allowedDomains") != []:
            kwargs["permission_run"] = run
    token = _SESSION_MARKER.set(marker)
    browser = _BROWSER_TESTS.set(str(inputs.get("browserTests")).lower() != "false")
    with turn_history.session(trace_run, backend_name, worktree), local_model.priced(endpoint, kwargs.get("model")):
        readiness = capabilities.Readiness(run, worktree, marker)
        session = asyncio.ensure_future(_run_session(*args, **kwargs, readiness=readiness))
    watchdog = asyncio.ensure_future(_stop_with_run(feedback, session)) \
        if feedback is not None and getattr(feedback, "run", "") else None
    server = asyncio.ensure_future(_serve_requests(feedback, session)) if hasattr(feedback, "serve") else None
    docker = asyncio.ensure_future(_serve_docker(worktree, session, readiness)) if worktree else None
    try:
        result = await session
        await asyncio.to_thread(kwargs["meter"].finish, result)
        if readiness.blocked:
            await asyncio.to_thread(readiness.finish, result, inputs)
        result["domainCount"] = len(kwargs["allowed_domains"])
        result["grantedRootCount"] = len(kwargs.get("granted_roots") or [])
        from common import usage
        await asyncio.to_thread(usage.record, marker, kwargs["meter"].run or usage_run, backend_name, kwargs.get("model"), result)
        return result
    except asyncio.CancelledError:
        if watchdog is None or not watchdog.done() or not watchdog.result():
            raise
        # The run was stopped while this session was in a long turn with no tool call to stop it at (two of run
        # R157's sessions kept generating for minutes after the run was stopped).
        return {"result": "", "structured": None, "num_turns": 0, "turns": [], "tokens": 0, "cost_usd": 0.0,
                "denials": [], "turn_log": ["stopped: the run is no longer running"], "status": "interrupted",
                "error": "the run was stopped", "session_id": None,
                **(feedback.report() if hasattr(feedback, "report") else {})}
    finally:
        if watchdog is not None:
            watchdog.cancel()
        if server is not None:
            server.cancel()
        readiness.closed.set()
        if docker is not None:
            docker.cancel()
        _SESSION_MARKER.reset(token)
        _BROWSER_TESTS.reset(browser)
        reaped = await asyncio.to_thread(check_execution.reap_marked, marker)
        if reaped:
            log.info("stopped %d process(es) an agent session left running", reaped)


async def _run_session(
    prompt: str,
    *,
    worktree: str,
    model: str | None = None,
    fallback_model: str | None = None,
    effort: str | None = None,
    meter=None,
    resume_session_id: str | None = None,
    output_schema: dict | None = None,
    tools: list[str] | None = None,
    allowed_tools: list[str] | None = None,
    disallowed_tools: list[str] | None = None,
    setting_sources: list[str] | None = None,
    sandbox_enabled: bool = True,
    planning: bool = False,
    measure_only: bool = False,
    recover_handoff: bool = False,
    allowed_domains: list[str] | None = None,
    permission_run: str = "",
    permission_ended=None,
    readiness=None,
    session_store: Any = None,
    on_turn=None,
    include_file_tree: bool = True,
    include_repo_guide: bool = True,
    backend: str | None = None,
    write_roots: list[str] | None = None,
    context_paths: list[str] | None = None,
    feedback: Any = None,
    granted_roots: list[str] | None = None,
    skills: Any = None,
    skills_found: list | None = None,
    web: bool = False,
    skill_role: str | None = None,
    endpoint: str | None = None,
    host: str | None = None,
) -> dict[str, Any]:
    """Run one locked-down autonomous coding session to completion (async).

    ``endpoint="local"`` runs ``model`` at the local model server (common/local_model.py) under the same ``backend``
    SDK: the session's tools, sandbox and result are unchanged, its model requests go to the server ``host`` names
    (the tier's; this machine's when it names none), and it costs nothing.

    ``skills`` picks the skills the session may use, the same way for every backend (common/skills.py):
    ``"all"``, ``"none"`` or names; unset is the worker's ``CONDUCTOR_SKILLS``, else all. The chosen ones
    are listed in the prompt and their copied folder made readable; each CLI's own listing is off. The
    result names them (``skills``) and any name asked for that no folder has (``skillsMissing``). ``skill_role`` picks
    the run's skills for that role; a skill the run requires of it is an instruction in the prompt and a part of the
    answer (``skillFindings``), and the result names those the answer left out (``skillsUnapplied``). A required skill
    that starts sub-agents makes the sub-agent tool available. ``skills_found``: the installed skills, when the caller
    has looked already (the worker task does, to choose the backend), so a session looks once.

    ``feedback`` (a ``common.feedback.FeedbackWatcher``) makes the session take team feedback while it
    works (roadmap H11): after every tool call a PostToolUse hook injects new board directives for this
    item into the running session, stops it on blocking feedback, and snapshots the worktree every N
    calls (H17). A session that starts on a clean worktree with a matching checkpoint restores it.

    Runs directly on the caller's event loop — under conductor-python's
    AsyncTaskRunner every concurrent coding_agent task shares ONE loop, so the
    blocking pieces (Codex subprocess, git file-tree listing) are pushed to
    threads via ``asyncio.to_thread`` and everything else awaits natively.

    ``worktree`` is both the working directory AND the write boundary enforced by
    the guard hook. Runtime limits are owned by the Conductor task definition;
    this worker does not impose a separate wall-clock deadline.
    ``resume_session_id`` MUST be paired with the same ``worktree`` it
    was created in, or the resume silently starts fresh (doc §10 #1 bug).

    ``sandbox_enabled`` (default True) wraps every Bash command in the OS sandbox
    (Seatbelt on macOS, bubblewrap on Linux): writes confined to the workspace and
    network restricted to the hosts resolved at session entry. This closes the
    interpreter-escape hole the guard hook can't see — ``python -c`` writing outside
    the tree or opening sockets fails at the OS level, not by convention.
    ``fallback_model`` picks up when the primary model is overloaded.

    ``setting_sources`` controls which filesystem config loads (doc §10). Default
    ``["project"]`` loads the repo's CLAUDE.md conventions — but ALSO its
    ``.claude/settings.json`` hooks/allow-rules, a repo-controlled injection vector.
    For untrusted repos pass ``[]`` (operators can flip the default via the
    ``CODING_AGENT_SETTING_SOURCES`` env in the worker task).

    ``session_store`` (a SessionStore adapter, e.g. ``FileSessionStore`` on a shared
    volume) mirrors transcripts so a DIFFERENT worker host can resume this session;
    without it, sessions are host-local and cross-host ``resume_session_id`` starts
    fresh (doc §10). Returns ``stderr`` (tail of the subprocess's stderr) for
    diagnosability when a run fails opaquely.

    ``on_turn(snapshot)`` is invoked after each turn with a partial-output dict
    ({status, turns, numTurns, tokenUsed, sessionId}) so a caller can stream progress
    (the worker uses it to push interim IN_PROGRESS updates to Conductor).

    ``include_file_tree`` (default True) prepends a bounded listing of the working
    directory to the prompt so the agent skips the reflexive first-turn `ls`/`Glob`
    — saving a model round-trip and its tokens. Skipped on resume (the session
    already has the tree).
    """
    import collections
    from . import capabilities
    if planning:
        setting_sources = []
        write_roots = write_roots or ["design", ".cc"]
        tools = [t for t in capabilities.PLANNING_TOOLS if tools is None or t in tools]
        allowed_tools = [t for t in tools if allowed_tools is None or t in allowed_tools]
    if web and tools != []:
        tools, allowed_tools, disallowed_tools = with_web(tools, allowed_tools, disallowed_tools)
    # realpath canonicalizes symlinks (on macOS /tmp -> /private/tmp) so the guard
    # hook compares like-for-like paths. Create the working dir if missing — a
    # greenfield "write an app here" task shouldn't require the caller to mkdir first;
    # the write-boundary guard still confines the agent to this tree.
    worktree_abs = os.path.realpath(worktree)
    context_paths = [os.path.realpath(path) for path in (context_paths or [])]
    try:
        os.makedirs(worktree_abs, exist_ok=True)
    except OSError as e:
        return {"ok": False, "status": "bad_worktree", "result": "", "structured": None,
                "session_id": None, "num_turns": 0, "tokens": 0, "cost_usd": 0.0,
                "denials": [], "turn_log": [], "error": f"cannot create worktree {worktree_abs}: {e}"}

    # Prime the prompt with the current file listing so the agent doesn't burn its
    # first turn discovering the directory structure. Only on a cold start — a
    # resumed session already knows the tree.
    restored = None
    if feedback is not None and getattr(feedback, "worktree", "") and getattr(feedback, "checkpoint_every", 0):
        from .feedback import restore as _restore_checkpoint
        restored = await asyncio.to_thread(_restore_checkpoint, feedback.worktree)
        if restored:
            prompt = (f"PROGRESS RESTORED: a previous session on this task was lost; its work in progress "
                      f"({', '.join(restored['files']) or 'no files'}) has been restored into the working "
                      f"tree from checkpoint {restored['sha'][:12]}. Continue from it rather than starting "
                      f"over.\n\n{prompt}")

    if include_file_tree and not resume_session_id:
        # `git ls-files` can take seconds on a big repo — off the shared loop.
        tree = await asyncio.to_thread(_file_tree, worktree_abs)
        if tree:
            prompt = (f"Files currently in the working directory (relative paths):\n"
                      f"{tree}\n\n{prompt}")

    # Backend dispatch: everything above is engine-agnostic (worktree prep + file-tree
    # prime). Codex and Gemini are driven via their CLIs (common/codex.py,
    # common/antigravity.py) and return the same result dict; Claude-only options below
    # (system prompt, hooks, session store, effort, allowed_domains, tool allow/deny
    # lists) don't apply to them — see the parity matrix in docs/CODING_AGENT_WORKER.md.
    # Both are blocking subprocess drivers (can run for minutes) — a worker thread,
    # not the shared event loop. Conductor task definitions own runtime limits.
    local = local_model.is_local(endpoint)
    be = _infer_backend(backend, model, endpoint)
    if local:
        # Asked before any session starts: a server that is down or does not have the model is said in words a
        # person can act on, not as the SDK's connection error after its own retries.
        why = ("a session at the local model server names its model" if not model
               else await asyncio.to_thread(local_model.unavailable, model, host))
        if why:
            return {"ok": False, "status": "local_model_unavailable", "result": "", "structured": None,
                    "session_id": None, "num_turns": 0, "tokens": 0, "cost_usd": 0.0, "denials": [],
                    "turn_log": [], "error": why, "endpoint": local_model.LOCAL, "model": model or ""}
    external_context_paths = _external_context_paths(worktree_abs, context_paths)
    if external_context_paths and be != "claude":
        # Codex/Gemini's current SDK/CLI sandboxes expose no equivalent to
        # Claude's explicit additional *read* roots.  Do not silently hand a
        # user-supplied host path to a backend whose write boundary we cannot
        # prove; callers can select Claude or keep contextPaths inside repoPath.
        return {"ok": False, "status": "unsupported_context_paths", "result": "",
                "structured": None, "session_id": None, "num_turns": 0,
                "tokens": 0, "cost_usd": 0.0, "denials": [], "turn_log": [],
                "error": "external contextPaths require the Claude backend on this worker"}
    # Cross-backend model guard: an explicit `agent` often arrives with another
    # backend's model id (e.g. a claude-* model with agent="antigravity") — the engine
    # would 404 on it. Fall back to the
    # chosen backend's own default model instead of failing the task.
    # Never for a local model: its id says nothing about the SDK (`qwen3.8:27b` under Codex or Antigravity read as
    # another backend's model here, and the session would have run that backend's cloud default instead).
    if model and not local and _infer_backend(None, model) != be:
        log.warning("model %r belongs to a different backend than %r — using %s's default model",
                    model, be, be)
        model = None

    # Repo "agent guide" prime (AGENTS.md → AGENT.md → CLAUDE.md): how to build/test/review this
    # repo, injected into the prompt for ALL backends and the read-only review step. Cold start
    # only (a resumed session already saw it). should_inject_guide skips CLAUDE.md for Claude when
    # it already loads it via setting_sources (avoids a double-load); AGENTS.md always injects.
    if include_repo_guide and not resume_session_id:
        from .templating import read_repo_guide, should_inject_guide
        guide = await asyncio.to_thread(read_repo_guide, worktree_abs)
        if guide and should_inject_guide(be, setting_sources, guide[0]):
            name, text = guide
            prompt = (f"Repository guide ({name}) — authoritative conventions for building, "
                      f"testing, and reviewing this repository; follow it:\n\n{text}\n\n---\n\n{prompt}")

    # The run's skills, listed the same way for every backend; the repository's own skills only when its
    # project settings load (an untrusted repo's skills are as repo-controlled as its settings).
    from . import skills as _skills
    kit = await asyncio.to_thread(_skills.prepare, worktree_abs, skills,
                                  repo="project" in (setting_sources if setting_sources is not None else ["project"]),
                                  role=skill_role, found=skills_found)
    # Antigravity's runtime lists the skills it is given itself (`skills_paths`): the catalog text would list them twice.
    if kit["text"] and not resume_session_id and be != "antigravity":
        prompt += "\n\n" + kit["text"]
    skill_dirs = [kit["dir"]] if kit["dir"] else []
    # A skill the run requires of this role: a step of the task, on every backend, and a part of the answer. A resumed
    # session applied it when it started (a pull request review's follow-up questions resume the review).
    required = [] if resume_session_id else kit["required"]
    if required:
        prompt += "\n\n" + kit["requiredText"]
    output_schema = _skills.with_findings(output_schema, required)
    if not planning and _skills.needs_subagents(kit["required"]):
        tools, allowed_tools, disallowed_tools = with_subagents(tools, allowed_tools, disallowed_tools)

    def _with_skills(res: dict[str, Any]) -> dict[str, Any]:
        if local:
            res["endpoint"] = local_model.LOCAL   # where the model ran: the usage ledger's provider, the task's output
        res["skills"] = kit["names"]
        if required:
            res["skillsRequired"] = [e["name"] for e in required]
            res["skillsUnapplied"] = _skills.unapplied(res.get("structured"), required)
        if kit["missing"] or kit["skipped"]:
            res["skillsMissing"] = kit["missing"] + kit["skipped"]
            res.setdefault("turn_log", []).append(
                "skills not available on this worker: " + ", ".join(kit["missing"] + kit["skipped"]))
        return res

    # Keep the boundary after repo-provided guidance and caller templates so it
    # cannot be displaced by either.  It prevents agents from burning turns on
    # futile sandbox workarounds such as disabling Gradle's cache-lock listener.
    prompt += (VERIFICATION_BOUNDARY if _BROWSER_TESTS.get() else VERIFICATION_BOUNDARY.replace(BROWSER_RULE, "")) + SCOPE_BOUNDARY
    if tools is None or "Bash" in tools:
        prompt += WAITING_RULE
    if not planning and (tools is None or "Bash" in tools):
        prompt += ("\nFor a missing executable run require-tool NAME once and wait for its result. "
                   "This requests installation on the worker. Never try to bypass a denial.")
        # Native Codex networking and the Antigravity relay do not emit Claude's
        # per-host sandbox events. Resolve repository permissions before a build.
        if permission_run and be in ("codex", "antigravity") and _is_write_surface(tools):
            from . import stacks
            required = await asyncio.to_thread(stacks.repository_hosts, worktree_abs)
            for hostname in sorted(required.difference(allowed_domains or [])):
                if not await capabilities.request_network(permission_run, worktree_abs, hostname, on_turn, permission_ended):
                    return {"ok": False, "status": "network_blocked", "error": f"Network permission denied for {hostname}",
                            "result": "", "structured": None, "session_id": None, "num_turns": 0, "tokens": 0,
                            "cost_usd": 0.0, "denials": [], "turn_log": []}
            if be == "antigravity":
                prompt += "\nUse .cc-cache/bin/with-network for dependency downloads through the worker."
    if measure_only:
        prompt += ("\nMeasurement owns every declared command and fixCommand in .cc/checks.json. "
                   "Read those scripts but never execute them. Use a different, focused development probe if needed.")

    on_command = getattr(feedback, "record_completed_command", None) if tools is None or "Bash" in tools else None
    if be == "codex":
        from .codex import run_codex_agent
        # 182286dc posted eight Codex warnings on a Claude build. Only the
        # resolved backend knows which sandbox will actually run commands.
        # A read-only or response-only session must never start a build probe.
        if not planning and _is_write_surface(tools) and (tools is None or "Bash" in tools):
            from . import sandbox_doctor
            await asyncio.to_thread(sandbox_doctor.ensure, worktree_abs, getattr(readiness, "run", ""))
        # Native async (openai-codex SDK; internally falls back to the CLI on a
        # worker thread). Passes `effort` through — honored by the SDK driver.
        res = await run_codex_agent(
            prompt, worktree=worktree_abs, model=model,
            on_command=on_command, response_only=tools == [], planning=planning,
            disable_subagents=any(t in (disallowed_tools or ()) for t in SUBAGENT_TOOLS),
            write=_is_write_surface(tools), effort=effort,
            output_schema=output_schema, resume_session_id=resume_session_id,
            on_turn=on_turn,
            extra_env=await asyncio.to_thread(_session_tool_env, worktree_abs, feedback, _is_write_surface(tools) and not planning, measure_only),
            steer=(feedback.poll_text if feedback is not None and getattr(feedback, "active", False) else None),
            meter=meter, granted_roots=granted_roots, web=web, endpoint=endpoint, host=host,
        )
        if feedback is not None:
            # The same provenance the Claude path records: what the board delivered into the session.
            res.update(feedback.report())
            if feedback.interrupted_by:
                res["status"] = "interrupted"
        return _with_skills(res)
    if be == "antigravity":
        from .antigravity import run_antigravity_agent
        res = await run_antigravity_agent(
            prompt, worktree=worktree_abs, model=model,
            on_command=on_command, response_only=tools == [], planning=planning, write=_is_write_surface(tools), effort=effort,
            output_schema=output_schema, resume_session_id=resume_session_id, on_turn=on_turn,
            extra_env=await asyncio.to_thread(_session_tool_env, worktree_abs, feedback, _is_write_surface(tools) and not planning, measure_only),
            meter=meter, granted_roots=granted_roots, web=web, skill_dirs=skill_dirs, readiness=readiness, write_roots=write_roots,
            endpoint=endpoint, host=host,
        )
        if feedback is not None:
            res.update(feedback.report())
            if feedback.interrupted_by:
                res["status"] = "interrupted"
        return _with_skills(res)

    system_prompt: dict[str, Any] = {
        "type": "preset",
        "preset": "claude_code",
        "append": WORKER_SYSTEM_APPEND + ("" if _BROWSER_TESTS.get() else NO_BROWSER_TESTS),
        "exclude_dynamic_sections": True,
    }

    # Bounded stderr capture — a ring buffer so a chatty subprocess can't grow
    # memory without bound; only the tail is ever useful for diagnosis.
    stderr_lines: collections.deque[str] = collections.deque(maxlen=200)
    # Asks the server for the model's context window: off the shared loop.
    local_env = await asyncio.to_thread(local_model.claude_env, model, host, effort) if local else {}

    opts: dict[str, Any] = {
        "cwd": worktree_abs,
        # Claude's SDK needs explicit additional roots to make user-supplied
        # references visible.  They are never write roots; the file-tool hook and
        # the OS sandbox continue to limit writes to ``worktree_abs``.
        "add_dirs": [worktree_abs, *context_paths, *skill_dirs],
        "system_prompt": system_prompt,
        "setting_sources": setting_sources if setting_sources is not None else ["project"],
        # env MERGES on top of the inherited env in Python (doc gotcha #17), so this
        # keeps ANTHROPIC_API_KEY/PATH while disabling auto-memory for reproducibility.
        "env": {**capabilities.agent_environment(), "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                # No claude.ai connector is ever loaded. On a claude.ai login the CLI loads the operator
                # account's claude.ai MCP connectors (Gmail, Slack, HubSpot, Google Drive/Docs/Sheets/...)
                # into every session after its first tool call — ~250k cache-write tokens/call for tools the
                # agents cannot use (allowed_tools is Read/Write/Edit/Glob/Grep/Bash/TodoWrite). setting_sources
                # and mcp_servers={} do not suppress them (Agent SDK docs, "What settingSources does not
                # control"); only this env var does. The harness sets it per session, so an operator cannot
                # re-enable it via .env. Run R064 spent $88.45 and added 26 lines because every session hit
                # its cap on that context (issue #3).
                "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
                # 5-minute prompt cache, not the 1-hour one a claude.ai login gets: a 1-hour write costs 2x the input
                # rate, a 5-minute write 1.25x, and a session's calls are seconds apart (3 of 575 gaps over 5 min,
                # max 611 s, across 5 runs). Replayed on those runs' transcripts, input-side cost drops 26%, the
                # rewrites after the long gaps included.
                "FORCE_PROMPT_CACHING_5M": "1",
                # No command outlives its limit and nothing goes to the background: the CLI used to move a command
                # past 2 minutes into the background and the session then sat waiting on it (run R046: a verifier's
                # socket script hung 95 minutes; run R202: a `go vet` held lua-core 30 minutes). Now a command past
                # its limit is stopped and its agent gets the error and moves on.
                **SESSION_COMMAND_ENV,
                # The claude.ai login or the API key, as CLAUDE_AUTH decides (common/backend_auth):
                # in login mode the key is blanked so the CLI signs in with the stored login.
                **backend_auth.overrides("claude"),
                # After the credential: a local session's requests go to the local server with its own token, and
                # the API key is blank whatever CLAUDE_AUTH decided (common/local_model.py).
                **local_env,
                **(await asyncio.to_thread(_session_tool_env, worktree_abs, feedback, not planning, measure_only) if sandbox_enabled else {})},
        "permission_mode": "dontAsk",
        "cli_path": claude_cli(),
        # Availability trim: only these built-ins exist in context (doc §6).
        "tools": tools if tools is not None else DEFAULT_TOOLS,
        "allowed_tools": allowed_tools if allowed_tools is not None else DEFAULT_ALLOWED_TOOLS,
        "disallowed_tools": disallowed_tools if disallowed_tools is not None else DEFAULT_DISALLOWED_TOOLS,
        "hooks": {"PreToolUse": [_worktree_guard(worktree_abs, write_roots, measure_only=measure_only, readiness=readiness)],
                  **({"PostToolUse": [_feedback_hook(feedback)], "Stop": [_feedback_stop_hook(feedback)]}
                     if feedback is not None and feedback.active else {})},
        "stderr": stderr_lines.append,
        # Claude's own skill listing (and its Skill tool) off: the run's skills are listed in the prompt
        # for every backend and read from their folder (common/skills.py).
        "skills": [],
    }
    if session_store is not None:
        opts["session_store"] = session_store
    if sandbox_enabled:
        # OS-level containment for Bash (doc §14). Both bypass valves are shut:
        # the model cannot run a command unsandboxed (dangerouslyDisableSandbox is
        # refused) and sandboxing does NOT auto-approve Bash — the explicit
        # allowlist above still gates which commands run at all.
        if "JAVA_TOOL_OPTIONS" in opts["env"] and "Bash" in opts["tools"]:
            from . import jvm_profile, stacks
            packs = set(stacks.chosen(worktree_abs) or stacks.detect(worktree_abs))
            if packs & {"jvm", "android", "flutter", "react-native"} or os.path.isfile(os.path.join(worktree_abs, "gradlew")):
                opts["env"]["JAVA_TOOL_OPTIONS"] += await asyncio.to_thread(jvm_profile.sandbox_proxy)
        opts["sandbox"] = {
            "enabled": True,
            "autoAllowBashIfSandboxed": False,
            "allowUnsandboxedCommands": False,
            # allowLocalBinding: a test that binds a loopback server (e.g.
            # HTTPServer(("127.0.0.1", 0), ...)) is a routine, same-machine
            # test fixture, not an egress path -- confirmed live, this exact
            # sandbox denial surfaced as a false test failure, not a
            # project-code one. allowedDomains (egress to named remote hosts)
            # is unrelated and stays caller-controlled.
            "network": {"allowedDomains": allowed_domains or [], "allowLocalBinding": True},
        }
    if model:
        opts["model"] = model
    if fallback_model and not local:   # a cloud model's id means nothing to a local server
        opts["fallback_model"] = fallback_model
    if effort:
        opts["effort"] = effort
    # The model's thinking is left out of the session unless asked for, so a long think showed as a turn without text
    # (a plan thought 8 minutes before its first step). A summary costs nothing more. Older models have no such thinking.
    if not local and model and model.startswith(THINKING_SUMMARIZED):
        opts["thinking"] = {"type": "adaptive", "display": "summarized"}
    # The CLI stops a session at ITS price for the model, and for one it does not know that is a guess: a local
    # session costs nothing and is given no cap.
    if resume_session_id:
        opts["resume"] = resume_session_id
    if output_schema:
        opts["output_format"] = {"type": "json_schema", "schema": output_schema}

    # One message from the session is read as one JSON line, and the SDK drops the session when a line is over its
    # buffer (1 MB by default). A screenshot the agent reads is one such line: QA testers reading 393-502 KB page
    # screenshots sent 1.05-1.34 MB lines, and the work and review sessions of one charter died on each retry (QA run
    # R257). The buffer bounds memory, not time.
    opts["max_buffer_size"] = SESSION_MESSAGE_BUFFER_BYTES
    options = sdk.ClaudeAgentOptions(**opts)

    def _attach(d: dict[str, Any]) -> dict[str, Any]:
        _with_skills(d)
        if local:
            local_model.free(d)
        # Tail of subprocess stderr, capped, for diagnosing opaque failures.
        d["stderr"] = "".join(stderr_lines)[-4000:]
        d.setdefault("model", model or "")
        if feedback is not None:
            d.update(feedback.report())
            d["restoredCheckpoint"] = restored
            if feedback.interrupted_by:
                d["status"] = "interrupted"
        return d

    err_base = {"result": "", "structured": None, "num_turns": 0, "turns": [],
                "tokens": 0, "cost_usd": 0.0, "denials": [], "turn_log": []}
    try:
        recovery_schema = output_schema if recover_handoff else None
        res = await _drive(prompt, options, on_turn=on_turn, pause_network=bool(permission_run), meter=meter,
                           recovery_schema=recovery_schema)
        # A sandbox's domain list is fixed at launch. Close the denied session before
        # waiting, then resume the same transcript under the same run budget.
        while res.get("blockedHost"):
            import dataclasses
            host = res["blockedHost"]
            if host in (allowed_domains or []):
                res["error"] = f"Sandbox refused already permitted host {host}. Check worker networking."
                return _attach(res)
            if host in DEFAULT_ALLOWED_DOMAINS and not await asyncio.to_thread(
                    capabilities.network_approval_required, permission_run, host):
                res["error"] = f"Task network policy excludes {host}"
                return _attach(res)
            granted = await capabilities.request_network(permission_run, worktree_abs, host, on_turn, permission_ended)
            if not granted:
                res["error"] = f"Network permission denied for {host}"
                return _attach(res)
            await asyncio.to_thread(meter.update, res["cost_usd"], res["tokens"])
            await meter.ready(permission_ended, on_turn)
            if not res["session_id"]:
                res["error"] = f"Access granted for {host}, but the SDK supplied no session ID to resume"
                return _attach(res)
            allowed_domains.append(host)
            options = dataclasses.replace(options, resume=res["session_id"],
                                          sandbox={**options.sandbox, "network": {"allowedDomains": allowed_domains,
                                                                                  "allowLocalBinding": True}})
            more = await _drive(f"Network access to {host} was granted. Retry the blocked operation and continue.",
                                options, on_turn=on_turn, pause_network=True, meter=meter, offset=res,
                                recovery_schema=recovery_schema)
            res = _combine_sessions(res, more, f"Network permission granted for {host}")

        if output_schema and res.get("status") == "error_max_structured_output_retries":
            # The agent wrote its answer; the CLI's validator rejected the mangled tool input (the
            # payload as tagged text inside one string, or raw input it could not parse — runs
            # R182, R185). Keep the answer instead of failing the task.
            import json as _json
            from .structured_output import salvage
            fixed = salvage(res.get("structured_attempts") or [], output_schema)
            if fixed is not None:
                res.update({"ok": True, "status": "success", "structured": fixed, "error": None,
                            "result": _json.dumps(fixed), "structured_salvaged": True})
                res.setdefault("turn_log", []).append(
                    "structured output salvaged from a payload the validator rejected")
        elif output_schema and res.get("status") == "success" and isinstance(res.get("structured"), dict):
            # The validator accepted a placeholder the agent sent after it rejected the real answer
            # (the program planner's six-subsystem plan, twice as tagged text; then one "test" item —
            # built and reported delivered, run R207). Keep the answer the agent wrote.
            import json as _json
            from .structured_output import prefer_substantive
            better = prefer_substantive(res["structured"], res.get("structured_attempts") or [], output_schema)
            if better is not None:
                res.update({"structured": better, "result": _json.dumps(better),
                            "structured_salvaged": "placeholder"})
                res.setdefault("turn_log", []).append(
                    "structured output: the validator-accepted placeholder was replaced by the substantive "
                    "payload the validator had rejected")
        return _attach(res)
    except sdk.ClaudeSDKError as e:
        return _attach({"ok": False, "status": "sdk_error", "session_id": resume_session_id,
                        "error": f"{type(e).__name__}: {e}", **err_base})

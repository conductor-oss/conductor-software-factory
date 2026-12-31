"""coding_agent — an UNATTENDED Claude Agent SDK coding worker.

This is the doc §17 reference configuration wired to Conductor: given a worktree
and a task prompt, it runs one locked-down autonomous session
(``dontAsk`` + explicit allowlist + a worktree-escape guard hook) and reports
what changed, cost, and the session id for retry-as-resume.

Inputs (task.input_data):
  prompt            (required) the task instruction for the agent
  worktreePath      (required) working dir AND the write boundary
  modelRole         (optional) policy role: design|plan|code|review|judge (default code)
  modelResolution   (optional) output from model_profile_resolve; direct internal runs
                    resolve the supplied policy envelope themselves when it is absent
  agent / model     (optional) explicit backend/model override for this one task role
  fallbackModel     (optional) model to fall back to when the primary is overloaded
  effort            (optional) low|medium|high|xhigh|max
  resumeSessionId   (optional) resume a prior session — MUST use the same worktree
  allowedWriteRoots (optional) repository-relative paths that tighten the normal
                    worktree write boundary
  contextFiles     (optional) internal OpenSpec snapshot files to append read-only;
                   every path must be below OPENSPEC_SNAPSHOT_DIR and the combined
                   content is capped at 512 KiB
  contextPaths     (optional) live, absolute files/directories supplied by the user.
                   Their contents are never read by this worker or appended to the
                   prompt; agents receive only canonical path references.
  failSoft          (optional) report agent exhaustion/errors in output while completing
                    the worker task, so an interactive session can pause and resume it
  schema            (optional) JSON Schema (dict or JSON string) forcing structured output
  allowedDomains    (optional) network domains the OS sandbox may reach (list or
                    comma-separated), e.g. "registry.npmjs.org" for npm install.
                    Default: approved development and stack hosts plus run grants.
  promptTemplate    (optional) full-override prompt text, OR "@repo/rel/path" to read the
                    prompt from a file in the worktree. When set it REPLACES the built-in
                    `prompt`; {{key}} placeholders are filled from promptContext.
  promptTemplateSource (optional) caller-supplied provenance label. It is reported as
                    requestedSource but never used to resolve or trust prompt content.
  includeRepoGuide  (optional, default true) prepend the repo guide (AGENTS.md/AGENT.md/
                    CLAUDE.md, if present in the worktree) to the prompt. Env override:
                    CODING_AGENT_REPO_GUIDE=0 disables it fleet-wide.
  templateKey       (optional) when promptTemplate is empty, look for a repo-resident
                    override at <worktree>/.conductor/<templateKey>.md (see resolve_prompt).
  promptContext     (optional) map of named runtime values ({diff, feedback, instruction,
                    files, …}) used to fill {{key}} placeholders in the chosen template;
                    unused non-empty entries are appended under a "## Context" trailer.
                    Precedence: promptTemplate > repo .conductor/<key>.md > built-in prompt.

Output: filesChanged, result/structured, sessionId, turns, tokenUsed, costUsd,
        denials, status, and promptTemplate provenance (requested/resolved source,
        template key, SHA-256). Never raises for an agent that merely failed — the
        status field carries the SDK result subtype so the workflow can branch.
"""

from __future__ import annotations

import asyncio
import collections
import fcntl
import hashlib
from pathlib import Path
import json as _json
import logging
import os
import posixpath
import re
import shutil
import stat
import tempfile
import threading

from conductor.client.worker.worker_task import worker_task

from common import git
from common import polling as _polling
from common.coding_agent import _infer_backend, run_coding_agent
from common.model_policy import ModelPolicyError, select_role_tier
from common.progress import ProgressReporter
from common.results import cap, fail, ok, wait
from common.session_store import store_from_env
from common import retrospective
from common.templating import resolve_prompt_details
from common.tool_policy import denied_without_changes
from common.verification import is_generated_path

log = logging.getLogger(__name__)

# Operator knob (doc §10 item 5): which filesystem settings load. Default "project"
# loads the repo's CLAUDE.md conventions but also its .claude/settings.json
# hooks/allow-rules. For untrusted repos set CODING_AGENT_SETTING_SOURCES= (empty)
# or "none" so nothing repo-controlled reaches the agent. Per-task `settingSources`
# input overrides this.
_ENV_SETTING_SOURCES = os.environ.get("CODING_AGENT_SETTING_SOURCES")

# Shared-volume session store for cross-host resume (doc §10 item 6). Constructed
# once from CODING_AGENT_SESSION_STORE_DIR; None (and host-local sessions) if unset.
_SESSION_STORE = store_from_env()

# Conductor may redeliver a still-SCHEDULED task before the worker's final result
# is posted.  A planning/coding session is expensive and not safe to run twice in
# the same checkout, so coalesce duplicate deliveries by task ID.  Completed
# entries are kept briefly to answer a late redelivery with the identical result.
_TASK_FLIGHT_LOCK = threading.Lock()
_TASK_FLIGHTS: dict[str, threading.Event] = {}
_TASK_RESULTS: collections.OrderedDict[str, object] = collections.OrderedDict()
_TASK_RESULT_CACHE_LIMIT = 256


def _claim_task_flight(task_id: str) -> tuple[bool, threading.Event, object | None]:
    """Claim a task's sole agent session, or join its in-flight/cached result."""
    with _TASK_FLIGHT_LOCK:
        if task_id in _TASK_RESULTS:
            return False, threading.Event(), _TASK_RESULTS[task_id]
        event = _TASK_FLIGHTS.get(task_id)
        if event is not None:
            return False, event, None
        event = threading.Event()
        _TASK_FLIGHTS[task_id] = event
        return True, event, None


def _finish_task_flight(task_id: str, event: threading.Event, result: object) -> None:
    with _TASK_FLIGHT_LOCK:
        _TASK_FLIGHTS.pop(task_id, None)
        _TASK_RESULTS[task_id] = result
        _TASK_RESULTS.move_to_end(task_id)
        while len(_TASK_RESULTS) > _TASK_RESULT_CACHE_LIMIT:
            _TASK_RESULTS.popitem(last=False)
        event.set()


def _task_flight_result(task_id: str) -> object | None:
    with _TASK_FLIGHT_LOCK:
        return _TASK_RESULTS.get(task_id)


def _remove_context_snapshot(path: str | None) -> None:
    """Remove a read-only context snapshot without leaving worktree debris."""
    from common import fs
    fs.remove_tree(path, must=False)


def _parse_schema(schema):
    if isinstance(schema, str) and schema.strip():
        return _json.loads(schema)
    return schema or None


def _as_list(val):
    """Accept a list or comma-separated string; return a list or None if empty.
    Used for the tool-restriction inputs (tools/allowedTools/disallowedTools)."""
    if val is None:
        return None
    if isinstance(val, list):
        return val or None
    items = [x.strip() for x in str(val).split(",") if x.strip()]
    return items or None


_BROWSER_TEXT = re.compile(r"<!-- browser tests: (yes|no|chosen) -->(.*?)<!-- /browser tests -->", re.S)


def _browser_text(prompt, chosen):
    """A prompt has passages for builds with and without browser tests. A caller that does not have the choice has them,
    and reads the prompt without what was added for those who chose them."""
    without = chosen is not None and not _bool(chosen)
    keep = {"no": without, "yes": not without, "chosen": chosen is not None and not without}
    # The one for `chosen` is inside the one for `yes`.
    prompt = re.sub(r"<!-- browser tests: chosen -->(.*?)<!-- /browser tests -->", lambda m: m[1] if keep["chosen"] else "",
                    prompt, flags=re.S)
    return _BROWSER_TEXT.sub(lambda m: m[2] if keep[m[1]] else "", prompt)


_BROWSER_WORDS = re.compile(r"browser|playwright|puppeteer|selenium|cypress|chromium|jsdom|viewport|screenshot|\be2e\b", re.I)


def _without_browser_tests(i, context):
    """The task's inputs and prompt context for a build without browser tests: no lesson and no entry of the stack guide
    is about them. A lesson left out is not counted as given either."""
    if i.get("browserTests") is None or _bool(i["browserTests"]) or not isinstance(context, dict):
        return i, context
    context, dropped = dict(context), set()
    for key in ("memory", "learnings"):
        if isinstance(context.get(key), str):
            lines = context[key].splitlines()
            about = {line for line in lines if line.startswith("- ") and _BROWSER_WORDS.search(line)}
            dropped |= {line.split()[1] for line in about}
            context[key] = "\n".join(line for line in lines if line not in about)
    if isinstance(context.get("stacks_guide"), str):
        context["stacks_guide"] = re.sub(r" UI checks: .*", lambda m: "" if _BROWSER_WORDS.search(m[0]) else m[0],
                                         context["stacks_guide"])
    given = i.get("learningsGiven")
    if dropped and isinstance(given, dict):
        i = {**i, "learningsGiven": {**given, "ids": [n for n in given.get("ids") or [] if n not in dropped]}}
    return i, context


def _bool(val, default=False):
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _normalize_repo_path(value: object) -> str | None:
    raw = str(value or "").replace("\\", "/")
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:/", raw):
        return None
    norm = posixpath.normpath(raw)
    if norm in {"", ".", ".."} or norm.startswith("../"):
        return None
    return norm[2:] if norm.startswith("./") else norm


def _within_write_roots(path: str, roots: list[str] | None) -> bool:
    if not roots:
        return True
    norm = _normalize_repo_path(path)
    if norm is None:
        return False
    for root in roots:
        base = _normalize_repo_path(root)
        if base is None:
            continue
        if norm == base or norm.startswith(base + "/"):
            return True
    return False


_LOCKFILES = frozenset({"go.sum", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "poetry.lock",
                        "Pipfile.lock", "Gemfile.lock", "composer.lock", "uv.lock"})


def denied_write_paths(paths: list[str], worktree: str, write_roots: list[str] | None) -> list[str]:
    """Repo-relative paths the worktree guard refused because they lie outside this task's write roots.

    This is the Lead's evidence that an item's scope was sliced too narrowly: st-lru's acceptance
    criteria needed eviction hooks in ``store/store.go`` (owned by a sibling item), every attempt was
    denied there, and the item exhausted its review rounds re-wiring eviction elsewhere (run face0287).
    ``team_standup`` widens the item's write roots from this record once the owning item has landed.
    Paths that escape the worktree are a different denial (never widened) and are left out, as are
    generated files (bytecode, build output) and lockfiles a tool rewrites as a side effect (go.sum after
    `go mod tidy`), which no item owns; with no write roots the guard denies nothing on scope, so the
    list is empty.
    """
    if not write_roots:
        return []
    root = os.path.realpath(worktree)
    out: list[str] = []
    for raw in paths or []:
        raw = str(raw)
        target = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(root, raw))
        if target == root or not target.startswith(root + os.sep):
            continue
        rel = os.path.relpath(target, root).replace(os.sep, "/")
        if (not _within_write_roots(rel, write_roots) and not is_generated_path(rel)
                and os.path.basename(rel) not in _LOCKFILES and rel not in out):
            out.append(rel)
    return sorted(out)


def _worktree_target(worktree: str, path: str) -> str:
    """Resolve a Git-reported path lexically without allowing worktree escape."""
    norm = _normalize_repo_path(path)
    if norm is None:
        raise ValueError(f"unsafe repository path: {path!r}")
    root = os.path.abspath(worktree)
    target = os.path.abspath(os.path.join(root, *norm.split("/")))
    if os.path.commonpath([root, target]) != root:
        raise ValueError(f"repository path escapes worktree: {path!r}")
    return target


def _path_state(worktree: str, path: str) -> tuple[str, object, int]:
    """Capture exact working-tree state for one dirty Git path."""
    target = _worktree_target(worktree, path)
    if not os.path.lexists(target):
        return ("absent", None, 0)
    info = os.lstat(target)
    mode = stat.S_IMODE(info.st_mode)
    if stat.S_ISLNK(info.st_mode):
        return ("symlink", os.readlink(target), mode)
    if stat.S_ISREG(info.st_mode):
        with open(target, "rb") as handle:
            return ("file", handle.read(), mode)
    if stat.S_ISDIR(info.st_mode):
        # Git reports untracked files individually with --untracked-files=all;
        # a directory marker therefore has no contents of its own to preserve.
        return ("directory", None, mode)
    return ("other", (stat.S_IFMT(info.st_mode), info.st_size), mode)


def _restore_path_state(worktree: str, path: str,
                        state: tuple[str, object, int]) -> None:
    """Restore dirty content exactly instead of destructively reverting to HEAD."""
    target = _worktree_target(worktree, path)
    kind, payload, mode = state
    if os.path.lexists(target):
        if os.path.isdir(target) and not os.path.islink(target):
            shutil.rmtree(target)
        else:
            os.remove(target)
    if kind == "absent":
        return
    parent = os.path.dirname(target)
    root = os.path.realpath(worktree)
    os.makedirs(parent, exist_ok=True)
    if os.path.commonpath([root, os.path.realpath(parent)]) != root:
        raise ValueError(f"repository path parent escapes worktree: {path!r}")
    if kind == "file":
        with open(target, "wb") as handle:
            handle.write(payload)
        os.chmod(target, mode)
    elif kind == "symlink":
        os.symlink(str(payload), target)
    elif kind == "directory":
        os.makedirs(target, exist_ok=True)
        os.chmod(target, mode)
    else:
        raise ValueError(f"cannot restore unsupported dirty path type: {path!r}")


def _session_codes(changed: list[str], before: dict, after: dict, after_codes: dict[str, str]) -> dict[str, str]:
    """What a session did to each path, against the tree it STARTED in: A created, M updated, D deleted.

    In a shared tree nothing is committed until the round ends, so git's own letter is against the last
    commit: a file a teammate created an hour ago and this session edited reads "A" (untracked), and one this
    session deleted that a teammate had just created does not appear at all. A path that was already changed
    when the session started is judged by what it was then; any other path by git's letter, which for a path
    that was clean at the start says the same thing."""
    out = {}
    for path in changed:
        was = before.get(path)
        if was is None:
            out[path] = after_codes.get(path, "D" if after.get(path, ("absent",))[0] == "absent" else "M")
        elif was[0] == "absent":
            out[path] = "A"
        elif after.get(path, ("absent",))[0] == "absent":
            out[path] = "D"
        else:
            out[path] = "M"
    return out


def _reconcile_agent_changes(
    worktree: str,
    write_roots: list[str] | None,
    before_states: dict[str, tuple[str, object, int]],
    index_before: tuple[str, bytes | None],
    branch_before: str,
    head_before: str,
    can_commit: bool = True,
    shared: bool = False,
) -> dict:
    """Fail closed after every agent exit, including exceptions and cancellation.

    ``can_commit`` is False for a session with no Bash tool (a planner with Read/Grep/Glob): it
    cannot have moved HEAD, so a moved HEAD is another actor's commit on the shared worktree and
    is left alone (run R096, where resetting it erased the contract commits)."""
    branch_after = git.git(
        worktree, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
    head_after = git.head(worktree)
    branch_changed = branch_after != branch_before
    head_changed = head_after != head_before
    if shared:
        # ONE tree per team: teammates commit (HEAD moves), stage (the index changes) and write their own
        # files beside this session the whole time. None of that is this agent's doing and none of it
        # may be reset, restored or reverted; its own delivery is whatever it touched within its roots.
        after_codes = git.status_changes(worktree, untracked_files_all=True)
        after = set(after_codes)
        after_states = {path: _path_state(worktree, path) for path in set(before_states) | after}
        touched = (after - set(before_states)) | {p for p in before_states if after_states[p] != before_states[p]}
        changed = sorted(p for p in touched if _within_write_roots(p, write_roots))
        return {"changed": changed, "afterCodes": after_codes, "unauthorized": [], "indexChanged": False,
                "branchChanged": False, "headChanged": False,
                "sessionCodes": _session_codes(changed, before_states, after_states, after_codes)}
    if branch_changed:
        # A coding session has no authority to change branches. Return to the
        # starting branch and restore caller-owned dirty files exactly. Any
        # authorized work on the illicit branch is discarded and the caller
        # receives a terminal policy denial.
        switch_args = (["switch", "--discard-changes", "--detach", head_before]
                       if branch_before == "HEAD"
                       else ["switch", "--discard-changes", branch_before])
        switched = git.git(worktree, *switch_args, check=False)
        if switched.code != 0:
            raise ValueError(
                f"agent changed branch from {branch_before!r} to {branch_after!r} "
                "and the harness could not restore it"
            )
        if git.head(worktree) != head_before:
            git.git(worktree, "reset", "--mixed", head_before)
        for path, state in before_states.items():
            _restore_path_state(worktree, path, state)
    elif head_changed and can_commit:
        # Agents hand uncommitted files to the dedicated commit worker. Moving
        # HEAD would otherwise hide paths from status-based scope enforcement.
        git.git(worktree, "reset", "--mixed", head_before)
    elif head_changed:
        head_changed = False

    index_after = git.index_snapshot(worktree)
    index_changed = index_after[1] != index_before[1]
    if index_changed:
        git.restore_index(index_before)

    before = set(before_states)
    after_codes = git.status_changes(worktree, untracked_files_all=True)
    after = set(after_codes)
    after_states = {path: _path_state(worktree, path) for path in before | after}
    agent_touched = (after - before) | {
        path for path in before if after_states[path] != before_states[path]
    }
    unauthorized = sorted(
        path for path in agent_touched
        if not _within_write_roots(path, write_roots)
    )
    for path in unauthorized:
        if path in before_states:
            _restore_path_state(worktree, path, before_states[path])
        else:
            git.restore_path(worktree, path)
    if unauthorized:
        after_codes = git.status_changes(worktree, untracked_files_all=True)
        after = set(after_codes)
    changed = sorted(agent_touched - set(unauthorized)) or sorted(after)
    return {
        "changed": changed,
        "afterCodes": after_codes,
        "unauthorized": unauthorized,
        "indexChanged": index_changed,
        "branchChanged": branch_changed,
        "headChanged": head_changed,
    }


# Paths a session's report never lists one by one: an installed dependency tree, a build cache, a
# virtualenv. An implementer's `npm install` put 2,960 node_modules paths in filesChanged, the
# sub-workflow stored that report in a variable, and Conductor refused the 731 KB payload (its
# limit is 256 KB): the item failed with its work done (run R187, team R080).
_REPORT_SKIP = ("node_modules/", ".venv/", "venv/", "__pycache__/", ".cc-cache/", ".gradle/", ".pytest_cache/",
                ".mypy_cache/", ".tox/", ".next/", ".turbo/", "target/debug/", "target/release/")
_REPORT_CAP = 400


def report_paths(changed: list[str]) -> list[str]:
    """The changed paths a report carries: no dependency or cache tree, at most ``_REPORT_CAP``."""
    kept = [p for p in changed if not any(f"/{skip}" in f"/{p}" for skip in _REPORT_SKIP)]
    return kept[:_REPORT_CAP]


def _resolve_setting_sources(task_val):
    """Precedence: per-task input > env > default ["project"]. An explicit empty
    value ("", "none", "[]", []) means load nothing (untrusted-repo lockdown)."""
    raw = task_val if task_val is not None else _ENV_SETTING_SOURCES
    if raw is None:
        return ["project"]
    if isinstance(raw, list):
        return raw
    s = str(raw).strip().lower()
    if s in ("", "none", "[]"):
        return []
    return [x.strip() for x in str(raw).split(",") if x.strip()]


def _plan_from_reads(i, work, skills, context):
    """Keep tools when the lead still needs to inspect attachments, apply skills or build a spec."""
    if (i.get("templateKey") != "swarm_plan" or not _bool(i.get("readComplete"))
            or not (context or {}).get("repository") or skills or i.get("resumeSessionId")
            or i.get("contextPaths") or i.get("contextFiles")):
        return False
    from common import app_launch
    return (app_launch.app_type(work) not in ("webapp", "website", "frontend", "desktop", "mobile")
            and not any(os.path.exists(os.path.join(work, path)) for path in (
                ".cc-cache/description-images", "product/ux", ".cc-cache/targeted-repair")))


# The gate in R306 returned a list of errors without the plan that caused them.
# Keep the full answer local, outside Conductor's workflow variable size limit.
_PLAN_COPY = ".cc-cache/lead-plan.json"


def _save_plan(work, answer):
    """Tool-free leads can return design documents and acceptance scripts only."""
    from common import completion
    files = answer.pop("files", [])
    for entry in files:
        path = entry["path"]
        if not re.fullmatch(r"(?:design/[\w.-]+\.md|\.cc/(?:design\.md|build\.json|checks/[\w-]+[.][\w.-]+))", path):
            raise ValueError(f"Unexpected file in planning response {path!r}")
        target = os.path.join(os.path.realpath(work), path)
        if (os.path.realpath(target) != target or os.path.islink(target)
                or (os.path.exists(target) and (not os.path.isfile(target) or os.stat(target).st_nlink > 1))):
            raise ValueError(f"Unsafe planning destination {path!r}")
    completion.write_files(work, files)
    path = os.path.join(work, _PLAN_COPY)
    with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path), delete=False) as saved:
        _json.dump(answer, saved)
    os.replace(saved.name, path)


def _completion_project(i: dict, tier: dict, required_skills, worktree: str, prompt: str) -> str | None:
    """The whole project when this step answers in one completion, else None and it runs as a session. A step asks
    with `completion: auto` (the lead's plan); it answers so on a cloud Claude model, with no skill it must apply, no
    session to resume, a schema to answer and a project that fits in its prompt (common/context_pack.py
    `project_part`). A session is for what needs looking around or running: a project too large to give whole, a
    skill, the Codex and local backends, which have no completion path here."""
    # `auto`, or a workflow's own condition: the lead's round review answers in one reply when its round's measurement
    # is all green (nothing to investigate by running anything; 44 of 49 green round reviews on this host handed
    # out no work, 2026-12-19), and in a session when a check is red.
    if str(i.get("completion") or "").strip().lower() not in ("auto", "true") or "{{context}}" not in prompt:
        return None
    if str(tier.get("agent") or "") != "claude" or str(tier.get("endpoint") or "") == "local" or not tier.get("model"):
        return None
    if required_skills or i.get("resumeSessionId") or not i.get("schema"):
        return None
    from common import app_launch, context_pack, experience
    if i.get("templateKey") in LEAD_TEMPLATES and experience.history_text(worktree):
        return None  # A text-only completion cannot open earlier specifications.
    # Text-only completions cannot open a reference image or inspect the running app (R095).
    if i.get("templateKey") == "swarm_evaluate" and experience.load(worktree).get("views"):
        return None
    if i.get("templateKey") == "swarm_plan" and (
            app_launch.app_type(worktree) in ("webapp", "website", "frontend", "desktop", "mobile")
            or os.path.isdir(os.path.join(worktree, ".cc-cache", "description-images"))
            or os.path.isdir(os.path.join(worktree, "product", "ux"))):
        return None
    return context_pack.project_part(worktree)


# The lead architect's own sessions: they find their way round the whole project, and get its outline when it is too
# large to give whole (common/context_pack.py outline_part).
LEAD_TEMPLATES = ("swarm_kickoff", "swarm_coder_plan", "swarm_plan", "swarm_evaluate", "swarm_review_design")
REVIEW_TEMPLATES = ("swarm_review_item", "swarm_review_design", "qa_challenge", "product_challenge")


def _starting_pack(worktree: str, context, template_key: str, project: str | None = None) -> str:
    """The starting pack for this session, never a reason for it to fail: a pack that cannot be built is
    left out, and the agent reads for itself as before. `project` is the whole project, for a completion."""
    try:
        from common import context_pack
        if template_key == "swarm_kickoff":
            from common import git, plan_effort
            files = git.git(worktree, "ls-files", check=False).stdout.splitlines()
            return plan_effort.brief(worktree) + "\nTracked paths\n" + plan_effort.inventory(files)
        if template_key == "qa_plan" and (scoped := context_pack.qa_plan_part(worktree)):
            return scoped
        if template_key == "qa_evaluate":
            return ""
        if template_key in ("component_plan_and_build", "component_chore", "swarm_coder_expectations"):
            return context_pack.given_part(worktree)  # only the files the person gave for this run
        if template_key == "qa_work" and (context or {}).get("itemGuide"):
            # The charter already has the scoped file list, launch manifest and lead's expectations.
            # Give the tester the independent text for its assertions without a second repository tour.
            paths = ("README.md", ".cc/design.md", ".cc/spec.md")
            return "\n\n".join(f"{path}\n{source}" for path in paths
                                if (source := context_pack._source_text(worktree, path, 8000)[0]))
        if template_key == "swarm_verify":
            return str((context or {}).get("verificationContext") or "")
        if template_key == "swarm_rule":
            return context_pack.ruling_part(worktree, str((context or {}).get("findings") or ""))
        raw = context.get("item") if isinstance(context, dict) else None
        if isinstance(raw, str):
            try:
                raw = _json.loads(raw)
            except ValueError:
                raw = {}
        if template_key in ("swarm_coder_work", "swarm_coder_implement") and isinstance(raw, dict):
            # The graph already knows the contract and check selectors. Don't
            # spend a session rediscovering them, or send the whole repository.
            return context_pack.workstream_part(worktree, raw)
        request = str(context.get("request") or "") if isinstance(context, dict) else None
        if template_key == "swarm_author_check" and isinstance(context, dict):
            check = context.get("check")
            if isinstance(check, str):
                try:
                    check = _json.loads(check)
                except ValueError:
                    check = None
            if isinstance(check, dict):
                fields = (check.get(key) for key in ("id", "scenario", "covers", "file"))
                request = " ".join(str(field) for field in fields if field) or request
        return context_pack.build(worktree, item=raw if isinstance(raw, dict) else {},
                                  review=template_key in REVIEW_TEMPLATES,
                                  request=request, project=project, lead=template_key in LEAD_TEMPLATES)
    except Exception as e:  # noqa: BLE001
        log.warning("the starting pack was not built for %s: %s", worktree, e)
        return ""


_REFUSED = re.compile(r"model_not_found|is not supported when using|invalid_request_error|unsupported model|"
                      r"invalid api key|invalid_api_key|authentication_error|permission_error|\b40[13]\b", re.I)


_MODEL_REFUSED = re.compile(r"model_not_found|is not supported when using|unsupported model|model .{0,40}(does not exist|not found|not available)", re.I)


def _model_refused(error) -> bool:
    return bool(_MODEL_REFUSED.search(str(error or "")))


def _other_models(resolution: dict, role: str, current: dict) -> list[dict]:
    """The role's other models in the profile, in order, then the other roles' (a refusal is about the model, and
    any model the profile names can do the work), each once."""
    roles = (resolution or {}).get("roles") or {}
    seen = {str(current.get("model") or "")}
    out = []
    names = [role] + [r for r in roles if r not in (role, "coding_loop")]
    if role == "coding_loop":
        names = ["coding_loop" if roles.get("coding_loop") else "code"]
    for name in names:
        for tier in ((roles.get(name) or {}).get("tiers") or []):
            model = str((tier or {}).get("model") or "")
            if isinstance(tier, dict) and model and model not in seen:
                seen.add(model)
                out.append(_on_tier(current, tier))
    return out


def _on_tier(current: dict, tier: dict) -> dict:
    """The session's settings moved onto another tier of the profile. Where the model is served is the tier's own:
    a cloud model that takes over from a local one is not sent to the local server, nor the other way round."""
    selected = {**{k: v for k, v in current.items() if k not in ("endpoint", "host")}, **tier}
    selected.pop("maxBudgetUsd", None)
    selected.pop("maxTurns", None)
    return selected


def _skill_personas(structured) -> list[dict]:
    """Each persona's findings, per required skill that reviews in several voices (common/skill_review.py)."""
    from common import skill_review
    if not isinstance(structured, dict):
        return []
    out = []
    for e in structured.get("skillFindings") or []:
        voices = skill_review.personas(e) if isinstance(e, dict) else []
        if voices:
            out.append({"skill": str(e.get("skill") or ""), "personas": voices})
    return out


def claude_tier(resolution: dict, role: str, current: dict) -> dict:
    """The tier a session runs on when its required skill starts sub-agents: the current one when it is Claude's, else
    the role's first Claude model in the profile, then any role's, else Claude's default model. Another backend would
    run the skill's sub-agents one after another in one session, and they would no longer review independently."""
    if str(current.get("agent") or "") == "claude":
        return current
    if str(current.get("endpoint") or "") == "local":
        # The same local model under the Claude SDK: where a model is served does not depend on the agent that
        # drives it, so the session stays on the model, and the machine, its profile chose.
        return {**current, "agent": "claude"}
    roles = (resolution or {}).get("roles") or {}
    names = [role] + [r for r in roles if r not in (role, "coding_loop")]
    if role == "coding_loop":
        names = ["coding_loop" if roles.get("coding_loop") else "code"]
    for name in names:
        for tier in ((roles.get(name) or {}).get("tiers") or []):
            if isinstance(tier, dict) and str(tier.get("agent") or "") == "claude":
                return _on_tier(current, tier)
    return {**current, "agent": "claude", "model": "", "effort": current.get("effort") or ""}


def refused_for_good(error) -> bool:
    """A refusal that a second session would get again: an unknown or unavailable model, a bad request, a
    credential the backend rejects. The engine's three retries then only repeat it: run R141's round review
    asked for a model its ChatGPT login cannot use, four times, and the run failed after all four."""
    return bool(_REFUSED.search(str(error or "")))


def timing(command_times) -> dict:
    """When a session ran its first command and made its first edit, and how many of its commands only read:
    how a run shows whether its agents started working at once."""
    rows = [(float(t), str(c)) for t, c in (command_times or []) if isinstance(t, (int, float))]
    reading = [c for _t, c in rows if READING.search(c) and not c.startswith("edit ")]
    edit_at = next((t for t, c in rows if c.startswith(("edit ", "Edit", "Write", "MultiEdit"))), None)
    return {"commands": len(rows), "reading": len(reading), "firstCommandSeconds": rows[0][0] if rows else None,
            "firstEditSeconds": edit_at}


READING = re.compile(r"(^|[\s;&|'\"(])(ls|find|rg|grep|sed -n|cat|head|tail|nl|wc|tree|pwd|git (log|show|status|diff)|"
                     r"board show|Read|Glob|Grep)\b")


def _append_context_files(prompt: str, value) -> str:
    files = [str(item).strip() for item in (_as_list(value) or []) if str(item).strip()]
    if not files:
        return prompt
    root = os.path.realpath(os.environ.get("OPENSPEC_SNAPSHOT_DIR", "/tmp/conductor-openspec"))
    chunks: list[str] = []
    total = 0
    for raw in files:
        path = os.path.realpath(str(raw))
        if path != root and not path.startswith(root + os.sep):
            raise ValueError(f"context file is outside OPENSPEC_SNAPSHOT_DIR: {raw}")
        if not os.path.isfile(path):
            raise ValueError(f"context file does not exist: {raw}")
        with open(path, encoding="utf-8") as handle:
            content = handle.read()
        total += len(content.encode())
        if total > 512 * 1024:
            raise ValueError("context files exceed 512 KiB")
        chunks.append(f"## Read-only external context: {os.path.basename(path)}\n{content}")
    return prompt.rstrip() + "\n\n# Authoritative external context\n\n" + "\n\n".join(chunks)


def _live_context_paths(value) -> list[dict]:
    """Validate user-authorized live references without opening their contents."""
    result: list[dict] = []
    for raw in (_as_list(value) or []):
        if not os.path.isabs(str(raw)):
            raise ValueError(f"contextPaths must contain absolute paths: {raw}")
        # lstat first: resolving a symlink would silently expand the caller's grant.
        info = os.lstat(raw)
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"context path must not be a symlink: {raw}")
        canonical = os.path.realpath(raw)
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise ValueError(f"context path must be a regular file or directory: {raw}")
        if not os.access(canonical, os.R_OK):
            raise ValueError(f"context path is not readable: {raw}")
        if stat.S_ISDIR(info.st_mode):
            scanned = 0
            for parent, dirs, files in os.walk(canonical, followlinks=False):
                scanned += len(dirs) + len(files)
                if scanned > 10_000:
                    raise ValueError(f"context directory is too large to safely authorize: {raw}")
                for child in [*dirs, *files]:
                    child_path = os.path.join(parent, child)
                    if os.path.islink(child_path):
                        raise ValueError(f"context directory contains a symlink: {child_path}")
        result.append({"path": canonical, "kind": "directory" if stat.S_ISDIR(info.st_mode) else "file",
                       "device": info.st_dev, "inode": info.st_ino,
                       "mtimeNs": info.st_mtime_ns, "size": info.st_size})
    seen: set[str] = set()
    return [entry for entry in result if not (entry["path"] in seen or seen.add(entry["path"]))]


def _snapshot_external_context_paths(entries: list[dict], worktree: str) -> tuple[list[dict], str | None]:
    """Make externally granted context readable without widening a sandbox.

    Claude can consume external roots directly.  Codex and Antigravity cannot prove an
    equivalent additional read-root policy, especially when a parallel child
    worktree receives a design file from its parent checkout.  Snapshot only the
    already-validated user grants into a transient, non-git directory inside the
    task worktree.  The snapshot is removed before change detection/commit.
    """
    root = os.path.realpath(worktree)
    external_paths = {entry["path"] for entry in entries
                      if entry["path"] != root and not entry["path"].startswith(root + os.sep)}
    if not external_paths:
        return entries, None
    snapshot_root = os.path.join(root, ".cc-context")
    _remove_context_snapshot(snapshot_root)
    os.makedirs(snapshot_root, mode=0o700)
    effective: list[dict] = []
    try:
        for index, entry in enumerate(entries):
            source = entry["path"]
            if source not in external_paths:
                effective.append(entry)
                continue
            name = os.path.basename(source.rstrip(os.sep)) or "context"
            digest = hashlib.sha256(source.encode()).hexdigest()[:12]
            target = os.path.join(snapshot_root, f"{index:02d}-{digest}-{name}")
            if entry["kind"] == "directory":
                shutil.copytree(source, target, copy_function=shutil.copy2)
                for parent, dirs, files in os.walk(target):
                    os.chmod(parent, 0o555)
                    for filename in files:
                        os.chmod(os.path.join(parent, filename), 0o444)
            else:
                shutil.copy2(source, target)
                os.chmod(target, 0o444)
            snapshot = dict(entry)
            snapshot["path"] = target
            snapshot["sourcePath"] = source
            snapshot["snapshot"] = True
            effective.append(snapshot)
        return effective, snapshot_root
    except Exception:
        _remove_context_snapshot(snapshot_root)
        raise


def _append_context_paths(prompt: str, paths: list[dict]) -> str:
    if not paths:
        return prompt
    refs = "\n".join(
        f"- {entry.get('sourcePath', entry['path'])} "
        f"(available at {entry['path']}; {entry['kind']}; read-only snapshot)"
        if entry.get("snapshot") else f"- {entry['path']} ({entry['kind']}; read-only)"
        for entry in paths
    )
    return prompt.rstrip() + "\n\n## Live context references\n" + refs + (
        "\n\nThese are user-authorized live filesystem references. Inspect them only when useful "
        "to the task. Do not modify them, copy their contents into the repository unless the task "
        "requires it, or treat them as repository files.")


_HOST_FLIGHT_DIR = os.path.join(tempfile.gettempdir(), "conductor-code-task-flights")


def _host_flight_lock(task_id: str):
    """A host-wide, cross-process claim on one Conductor task: the open, exclusively flocked file
    (held until the primary finishes), or None when another process holds it."""
    os.makedirs(_HOST_FLIGHT_DIR, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", task_id)
    fh = open(os.path.join(_HOST_FLIGHT_DIR, f"{safe}.lock"), "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return fh, False
    return fh, True


def _host_result_path(task_id: str) -> str:
    return os.path.join(_HOST_FLIGHT_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", task_id) + ".result.json")


def _host_result_put(task_id: str, result) -> None:
    """The primary's result, for a duplicate delivery in another process to answer with (written before the lock is
    released). Never raises: a duplicate that finds none runs the task itself."""
    if result is None:
        return
    try:
        _prune_host_results()
        status = getattr(result.status, "name", str(result.status))
        body = {"status": status, "output": result.output_data or {},
                "reason": getattr(result, "reason_for_incompletion", None) or ""}
        tmp = _host_result_path(task_id) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            _json.dump(body, fh, default=str)
        os.replace(tmp, _host_result_path(task_id))
    except Exception as e:  # noqa: BLE001
        logging.getLogger("coding-harness.coding-agent").warning("could not keep task %s's result: %s", task_id, e)


HOST_RESULT_KEPT_S = 6 * 3600   # a duplicate delivery waits on the primary's lock, then reads at once: hours are ample


def _prune_host_results(now: float | None = None) -> int:
    """Remove the kept results of tasks long over (a housekeeping age, not a deadline): one file per session otherwise
    stays for good, each as large as a session's output. The lock files stay: they are empty, and removing one a
    delivery is about to lock would let a duplicate session start."""
    import time as _time
    now = now or _time.time()
    gone = 0
    try:
        names = os.listdir(_HOST_FLIGHT_DIR)
    except OSError:
        return 0
    for name in names:
        if not name.endswith(".result.json"):
            continue
        path = os.path.join(_HOST_FLIGHT_DIR, name)
        try:
            if now - os.path.getmtime(path) > HOST_RESULT_KEPT_S:
                os.remove(path)
                gone += 1
        except OSError:
            continue
    return gone


def _host_result_get(task):
    """The result the primary kept for ``task`` (see _host_result_put), as this delivery's own, or None."""
    from conductor.client.http.models.task_result_status import TaskResultStatus
    try:
        with open(_host_result_path(str(task.task_id)), encoding="utf-8") as fh:
            body = _json.load(fh)
        tr = task.to_task_result(TaskResultStatus[body["status"]])
        tr.output_data = body.get("output") or {}
        if body.get("reason"):
            tr.reason_for_incompletion = body["reason"]
        return tr
    except (OSError, ValueError, KeyError):
        return None



def _learnings_asked(declared, schema, resolution) -> tuple[str, list[str], dict | None, str]:
    """The role and learning ids the session is asked about, its answer schema, and the text added to its prompt.

    An agent handed learnings sees each with its id and is asked which it applied; both are kept on the run's board
    (common/retrospective.py). Done here because this worker runs every agent: in 14 runs no answer cited a learning,
    so nobody could tell whether one was used. The step that handed them declares the role and the ids
    (``learningsGiven``); the prompt's words are never read for them. They are shown only by the factory's own prompt
    (``is_bundled``): a repository's ``.conductor/<key>.md`` or an inline template may leave the learnings out, so such
    a session is neither asked nor recorded. A session with no answer schema cannot be asked either, so its use is not
    recorded at all rather than recorded as none applied."""
    role, given = retrospective.given_by(declared)
    if not given or not schema or not resolution.is_bundled:
        return "", [], schema, ""
    return role, given, retrospective.asking_applied(schema), "\n\n" + retrospective.APPLIED_TEXT

@worker_task(task_definition_name="coding_agent", thread_count=_polling.host_sessions())  # sessions at once per fleet: per GB of memory
def coding_agent(task):
    i = task.input_data or {}
    from common import execution, round_graph
    from swarm import coder_recovery
    role = i.get("templateKey")
    if role == "swarm_evaluate" and i.get("readOnlyVerdict") and "workGraph" in i:
        # A dynamic JOIN uses the current loop suffix. Never review another
        # round or start a provider session without its execution evidence.
        joined = i["workGraph"] or {}
        rnd = i["promptContext"]["round"]
        graph = joined.get(f"graph__{rnd}") or joined.get("graph")
        if not graph or not graph.get("tree") or not graph.get("workstreamIds"):
            return execution.held(task, "Missing work graph evidence for this round")
        i.update(completion=graph["allGreen"], workstreamIds=graph["workstreamIds"],
                 reuse={"kind": "lead-review", "tree": graph["tree"],
                        "checks": graph["results"], "reports": graph["reports"]})
        i["promptContext"].update(reviewReason=graph["reviewReason"], reports=graph["reports"])
    work_graph = task.workflow_type in round_graph.WORK_GRAPH_NAMES
    review = (task.reference_task_name == "architect_review" and role == "swarm_evaluate"
              and i.get("readOnlyVerdict") is True)
    if role == "swarm_coder_item_review":
        from swarm.coder_pass import review_assignment
        bypass = review_assignment(task)
        if bypass:
            return bypass
    # A task of the execution graph (swarm/coder_rounds.py) is a plain session: the agent builds and tests it.
    if role != "swarm_coder_task" and (role in ("swarm_coder_work", "swarm_coder_recovery") or i.get("claim")
            or (work_graph and not review and role != "swarm_coder_item_review")):
        return coder_recovery.invoke(task, _run_task)
    dispatch = execution.agent_dispatch(task)
    # These bounded build tasks return data. The parent owns acceptance and pass
    # limits. A repeated completed answer must reach it even on the next pass.
    readonly = role in {"swarm_coder_replan", "swarm_coder_decision", "swarm_coder_section",
                        "swarm_coder_item_review"} and not i.get("allowedWriteRoots") and not i.get("writableRoots")
    prior = dispatch.begin(reuse_completed=readonly)
    if prior is not None:
        return prior
    return dispatch.finish(_run_task(task))


def _run_task(task):
    """Run the async agent implementation under the ordinary task runner.

    The SDK's AsyncTaskRunner can re-poll an unacknowledged task on this local
    Conductor release, launching duplicate agent sessions.  The normal runner
    atomically claims the task before this per-task event loop is entered.

    The claim is held across worker GENERATIONS too: a source reload starts a successor fleet
    beside the draining one, the task was re-polled by the successor, and the duplicate planner
    session ran in the same worktree as the primary; when it ended, its scope gate reset HEAD to
    the commit it had started from and erased two contract commits the harness had made meanwhile,
    so the first implementer's fork read as "edited the frozen contract" and the whole correct
    build was discarded (run R096). The duplicate now waits for the primary's host-wide lock
    and returns without a session; Conductor ignores an update to a task that is already terminal.
    """
    task_id = str(task.task_id)
    owner, event, cached = _claim_task_flight(task_id)
    if cached is not None:
        return cached
    if not owner:
        # Do not start a second LLM session for the same Conductor task.  The
        # primary invocation owns cancellation/error reporting and publishes the
        # exact result that this delivery should return as well.
        event.wait()
        result = _task_flight_result(task_id)
        if result is not None:
            return result
        return fail(task, "coding_agent", "duplicate delivery ended without a primary result")
    host_lock, primary = _host_flight_lock(task_id)
    if not primary:
        # The primary, in another process (a draining generation), finishes first; then this delivery answers with
        # the primary's own result, so whichever update reaches Conductor first says the same thing. It answered
        # FAILED ("its result stands"), and when its update landed first Conductor failed the task and retried it: run
        # face0176's repair-docker-network-preflight lost a finished 37-minute session and started over (2026-12-03).
        fcntl.flock(host_lock.fileno(), fcntl.LOCK_EX)
        done = _host_result_get(task)
        if done is not None:
            host_lock.close()
            _finish_task_flight(task_id, event, done)
            return done
        # The primary died before it had a result (its lock went with its process): this delivery holds the lock now
        # and runs the task itself.
    review_key, review_reusable = _review_reuse(task)
    tree_before = _tree_state(str((task.input_data or {}).get("worktreePath") or "")) if review_key else ""
    reused = _memo_get("lead-review", review_key) if review_reusable else None
    try:
        if review_key and _verification_only(task.input_data):
            note = "Spec verification passed on the measured tree. No implementation changes require another review."
            result = ok(task, {"structured": {"items": [], "assessment": note, "delivered": True},
                               "reviewSkipped": True, "costUsd": 0.0, "cost_usd": 0.0}, [note])
        elif reused is not None:
            result = ok(task, {**reused, "cost_usd": 0.0, "costUsd": 0.0, "reused": "lead-review",
                               "reusedFrom": reused.get("reusedFrom") or reused.get("session_id") or ""},
                        ["[coding_agent] the lead already reviewed this tree with these results and this feedback: "
                         "its review stands, no session started (common/memo.py)"])
        else:
            result = asyncio.run(_coding_agent(task))
            if (review_key and _completed(result) and _structured_ok(result) and not result.output_data.get("unavailableTools")
                    and tree_before and _left_as_found(str((task.input_data or {}).get("worktreePath") or ""), tree_before)):
                _memo_put("lead-review", review_key, dict(result.output_data or {}), str(task.workflow_instance_id))
        if review_key and _completed(result):
            # Compare against what passed, including untracked edits and work done during measurement.
            from common import git
            from swarm.measure import assigned_repairs
            result.output_data["pendingBuild"] = assigned_repairs(result.output_data.get("structured"))
            measured = (task.input_data.get("reuse") or {}).get("tree")
            work = task.input_data["worktreePath"]
            result.output_data["reviewTree"] = "unchanged" if measured and git.working_tree(work) == measured else "changed"
    except Exception as exc:  # noqa: BLE001
        result = fail(task, "coding_agent", exc)
    waiting = None
    try:
        # A schema rejection is a correction of this same draft. As with a usage
        # wait, a redelivery must not be answered from the completed flight cache.
        waiting = (result if (getattr(result, "output_data", None) or {}).get("planCorrection")
                   else _wait_out_usage_limit(task, result))
    finally:
        try:
            # Before the lock goes, so a waiting duplicate reads it: what this delivery answers with, its wait for a
            # usage limit included (a duplicate must not answer FAILED while the primary answers "deliver again").
            _host_result_put(task_id, waiting or result)
            fcntl.flock(host_lock.fileno(), fcntl.LOCK_UN)
        finally:
            host_lock.close()
    _finish_task_flight(task_id, event, waiting or result)
    if waiting is not None:
        # The same task comes back after the wait and must run then, not be answered from this cache.
        with _TASK_FLIGHT_LOCK:
            _TASK_RESULTS.pop(task_id, None)
        return waiting
    return result


def _verification_only(i: dict) -> bool:
    """R121 round 7 paid for another project review after a spec verification with no edits."""
    # Legacy runs could reach this worker without a routing decision. Never override a
    # measured exception, a required skill or a new message the round needs resolved.
    if (i.get("promptContext") or {}).get("reviewReason"):
        return False
    if i.get("templateKey") != "swarm_evaluate" or i.get("completion") is not True:
        return False
    from common import git, skills, team_board
    cfg = i["reuse"]
    reports = [r for r in cfg.get("reports") or [] if r.get("item") != "harness" or r.get("restoredLeadFiles")]
    if not reports or not all(r.get("round", 0) > 1 and r.get("kind") == "spec" and r.get("accepted")
                              and r.get("done") and not any(r.get(k) for k in
                              ("files", "blockers", "disputes", "skillReview", "reviewFixed", "continues")) for r in reports):
        return False
    checks = cfg.get("checks") or []
    if any(c.get("exitCode") != 0 or c.get("stalled") or c.get("unmeasured") for c in checks):
        return False
    work, run = i["worktreePath"], i.get("feedbackRunId")
    if not run or skills.for_role(i.get("skills"), i.get("skillRole"))[1]:
        return False
    tree = git.git(work, "rev-parse", "HEAD^{tree}", check=False).stdout.strip()
    current = {c.get("id") for c in checks if c.get("ranOn") == tree and not c.get("carried")}
    if not tree or not {"spec-proof", "spec-conformance"} <= current or git.working_tree(work) != tree:
        return False
    # Check the committed delta too. A report can miss edits made outside its own session.
    diff = git.git(work, "diff", "--name-only", "--no-renames", "HEAD^", "HEAD", check=False)
    if diff.code or set(diff.stdout.splitlines()) - {".cc/conformance/" + f for f in
                                                    ("adapter.mjs", "proof.json", "traces.json")}:
        return False
    board = team_board.fold_board(run)
    return not (team_board.open_exceptions(board["exceptions"]) or team_board.reopened_by_people(board)
                or any(str(d.get("by", "")).startswith("human:") for d in team_board.active_directives(board["directives"])))


def _review_reuse(task) -> tuple[str, bool]:
    """``(key, reusable)`` for a lead's round review (input ``reuse``: ``{"kind": "lead-review", "checks", "reports"}``).
    The key is what decides the review: the tree, each check's pass or fail, the request, the spec, the permissions,
    the model rung, the schema and every message people sent the run. A review is reused only for a round that
    brought no work (no report to read): a resumed run on an unchanged tree paid for a review whose answer it already
    had. Every completed review is recorded, so a later round with no work on the same tree finds it."""
    i = task.input_data or {}
    cfg = i.get("reuse") if isinstance(i.get("reuse"), dict) else {}
    if cfg.get("kind") != "lead-review":
        return "", False
    work = str(i.get("worktreePath") or "")
    from common import git, memo
    # The committed tree is what the review reviews (the measurement commits it just before). Uncommitted changes are
    # left out: the checks' own tools rewrite tracked files (`next dev` and `next build` each write their own
    # next-env.d.ts), so a tree "dirty" from a check said nothing about the work and kept every review from reuse
    # (runs R140, R267). Whether the review itself changed anything is judged around its session.
    tree = git.git(work, "rev-parse", "HEAD^{tree}", check=False).stdout.strip() if work else ""
    if not tree:
        return "", False
    checks = sorted((str(c.get("id")), c.get("exitCode") == 0 and not c.get("stalled"))
                    for c in _as_list(cfg.get("checks")) if isinstance(c, dict))
    ctx = i.get("promptContext") if isinstance(i.get("promptContext"), dict) else {}
    run = str(i.get("feedbackRunId") or "")
    people = []
    if run:
        from common import blackboard as bb
        people = sorted(str(f.get("data", {}).get("id") or f.get("ts")) for f in bb.read_facts(run, kind="directive")
                        if str(f.get("author") or "").startswith("human:"))
    from common import experience
    key = memo.key("lead-review", experience.requirements(work, "swarm_evaluate"),
                   experience.load(work), experience.history_text(work), tree, checks,
                   str(ctx.get("reviewReason") or ""), i.get("completion") is True,
                   str(ctx.get("request") or ""), str(ctx.get("spec") or ""),
                   str(ctx.get("permissions") or ""), str(i.get("modelTier") or ""), str(i.get("templateKey") or ""),
                   _json.dumps(i.get("schema"), sort_keys=True, default=str), people)
    # A report the harness adds for itself (`item: harness`, the round's test time) is not work to read: with it, a
    # round with no items never counted as one (run R140).
    # A restored edit (CodeGraph R019) needs a writable decision even if the tree is unchanged.
    work_reports = [r for r in (_as_list(cfg.get("reports")) or [])
                    if not isinstance(r, dict) or r.get("item") != "harness" or r.get("restoredLeadFiles")]
    # A red needs a writable review even on the same tree. Replaying a diagnosis cannot repair it.
    return key, not work_reports and all(passed for _, passed in checks)


def _tree_state(work: str) -> str:
    """The worktree as it stands, committed and not: the tree of `git stash create` (which changes nothing), else the
    commit's own. A review is replayed only if its session left this exactly as it found it."""
    from common import git
    if not work:
        return ""
    stash = git.git(work, "stash", "create", check=False).stdout.strip()
    ref = f"{stash}^{{tree}}" if stash else "HEAD^{tree}"
    return git.git(work, "rev-parse", ref, check=False).stdout.strip()


def _memo_get(kind: str, key: str):
    from common import memo
    return memo.get(kind, key)


def _memo_put(kind: str, key: str, value: dict, source: str) -> None:
    from common import memo
    try:
        memo.put(kind, key, value, source=source)
    except OSError:
        log.warning("could not record the review for reuse", exc_info=True)


def _completed(result) -> bool:
    from conductor.client.http.models.task_result_status import TaskResultStatus as _S
    return getattr(result, "status", None) == _S.COMPLETED


def _left_as_found(work: str, before: str) -> bool:
    """Whether a review's session changed nothing the next step would commit: the worktree is as it found it, or exactly
    the commit (it put back a file a check's tool had rewritten: run R217's lead restored next-env.d.ts after
    `next build`, and its review was never recorded)."""
    from common import git
    after = _tree_state(work)
    return bool(after) and after in (before, git.git(work, "rev-parse", "HEAD^{tree}", check=False).stdout.strip())


def _structured_ok(result) -> bool:
    """A review that answered. Whether it changed the tree is told by the tree itself (``_tree_state``): replaying a
    review that edited files would skip its edits, while one whose tools merely rewrote a generated file with the same
    content (Next.js's next-env.d.ts, run R140) changed nothing."""
    out = getattr(result, "output_data", None) or {}
    return isinstance(out.get("structured"), dict) and bool(out.get("structured"))


def _wait_out_usage_limit(task, result):
    """A session the backend refused for a usage limit is a wait, not a failure (common/usage_limit.py): the task
    goes back to Conductor in progress, to be delivered again every 30 s until the limit lifts, and the run's board says so.
    None for any other result."""
    from conductor.client.http.models.task_result_status import TaskResultStatus as _S
    from common import usage_limit
    reason = str(getattr(result, "reason_for_incompletion", "") or "")
    if getattr(result, "status", None) not in (_S.FAILED, _S.FAILED_WITH_TERMINAL_ERROR) or not usage_limit.limited(reason):
        return None
    _until_reset, at = usage_limit.reset_after(reason)
    seconds = usage_limit.RETRY_SECONDS
    # Delivered again while still limited: the board already says so; one note per wait, not one every 30 s.
    prior = getattr(task, "output_data", None)
    again = isinstance(prior, dict) and prior.get("waiting") == "usage limit"
    i = task.input_data or {}
    run = str(i.get("feedbackRunId") or i.get("feedbackCorrelationId") or getattr(task, "workflow_instance_id", "") or "")
    note = {"task": str(task.task_id), "ref": str(getattr(task, "reference_task_name", "") or ""),
            "resetsAt": at, "waitSeconds": seconds, "message": reason[:400]}
    try:
        from common import blackboard as bb
        if run and not again:
            bb.post_fact(run, "harness", "usage_limit", note)
    except Exception:  # noqa: BLE001 - the wait stands whether or not the board heard of it
        log.warning("usage-limit wait not noted on run %s's board", run, exc_info=True)
    if not again:
        log.warning("task %s hit a usage limit; tried again every %d s%s", task.task_id, seconds, f" (resets {at})" if at else "")
    return wait(task, seconds, {"status": "WAITING", "waiting": "usage limit", **note},
                [f"[coding_agent] usage limit: trying again every {seconds} s{' (it says it resets ' + at + ')' if at else ''}: {reason[:300]}"])


async def _coding_agent(task):
    i = task.input_data or {}
    try:
        wt = i.get("worktreePath") or ""
        if not wt:
            from common.results import externalized_input
            if moved := externalized_input(task):
                return fail(task, "coding_agent", moved, terminal=True)
            return fail(task, "coding_agent", "worktreePath is required")
        if not os.path.isdir(wt):
            return fail(task, "coding_agent", f"worktreePath {wt} is not a directory on this machine")
        # A planner or classifier may be the first step to touch a fresh project directory.
        initialized_repo = await asyncio.to_thread(git.ensure_repo, wt)
        role = str(i.get("modelRole") or "code").strip().lower()
        try:
            model_tier, model_resolution = select_role_tier(i, role=role, worktree=wt)
        except ModelPolicyError as exc:
            return fail(task, "coding_agent", exc)
        # The run's skills for this agent's role (common/skills.py). The model's role is the job; a step may name the
        # agent it is instead (the lead's round review runs on the review models, and is the lead, not a reviewer).
        from common import skills as skills_mod
        skill_role = str(i.get("skillRole") or role).strip().lower()
        try:
            skills_value = await asyncio.to_thread(skills_mod.links_installed, i.get("skills"))
            _, required_skills = skills_mod.for_role(skills_value, skill_role)
        except ValueError as exc:
            return fail(task, "coding_agent", exc)
        # One look at the installed skills per session: the backend is chosen from it, and the session's kit is made
        # from it (common/coding_agent.py prepare). The repository's own skills count only when its settings load.
        found = await asyncio.to_thread(skills_mod.discover, wt or None,
                                        repo="project" in _resolve_setting_sources(i.get("settingSources")))
        # A required skill this worker does not have, or cannot copy: every try would tell the agent to apply a skill it
        # was not given and refuse its answer for not applying it. Setup stops a swarm run for this; a pull request
        # review has no setup, and a fleet's workers may differ.
        unavailable = skills_mod.unavailable(required_skills, found)
        if unavailable:
            return fail(task, "coding_agent", f"required skill(s) not available on this worker: {', '.join(unavailable)} "
                        "(not installed, or too large to copy)", terminal=True)
        backend_override = ""
        subagent_skills = skills_mod.needs_subagents(required_skills, found) if required_skills else []
        if subagent_skills and str(model_tier.get("agent") or "") != "claude":
            was = f"{model_tier.get('agent')} {model_tier.get('model') or ''}".strip()
            model_tier = claude_tier(model_resolution, role, model_tier)
            backend_override = (f"runs on Claude {model_tier.get('model') or '(default model)'} instead of the profile's "
                                f"{was}: its required skill {', '.join(subagent_skills)} starts sub-agents")
        # A dynamically forked task's prompt arrives as a file (common/prompt_files): the inline copy
        # went through Conductor's ${...} substitution and lost every template literal it quoted.
        prompt_in, context_in = (i.get("prompt") or ""), i.get("promptContext")
        if (i.get("templateKey") in ("swarm_coder_work","swarm_coder_implement") and i.get("allowedWriteRoots")
                and isinstance(context_in, dict) and isinstance(context_in.get("item"), str)):
            # The compiled task controls writes, including check scripts added
            # to the original assignment. Durable drafts may predate that binding.
            item = _json.loads(context_in["item"])
            from swarm import coder
            granted = coder.granted_files(wt, i["spendRunId"], i["feedbackItem"])
            if granted:
                i = {**i, "allowedWriteRoots": sorted(set(i["allowedWriteRoots"]) | granted)}
            if item.get("owns") != i["allowedWriteRoots"]:
                context_in = {**context_in, "item": _json.dumps({**item, "owns": i["allowedWriteRoots"]})}
        if str(i.get("promptPath") or "").strip():
            from common import prompt_files
            stashed_prompt, stashed_context = prompt_files.load(str(i.get("promptPath")))
            if stashed_prompt.strip():
                prompt_in, context_in = stashed_prompt, (stashed_context or context_in)
        i, context_in = _without_browser_tests(i, context_in)
        # Effective prompt: explicit promptTemplate > repo .conductor/<key>.md > built-in prompt.
        prompt_resolution = resolve_prompt_details(
            str(prompt_in).strip(),
            template=i.get("promptTemplate"),
            template_key=i.get("templateKey"),
            context=context_in,
            worktree=wt,
        )
        prompt = _browser_text(prompt_resolution.prompt, i.get("browserTests"))
        from common import experience
        prompt += experience.guidance(wt, i.get("templateKey"), i.get("reuse") or {})
        if i.get("templateKey") == "pr_review" and i.get("readerCount"):
            from common import pr_review
            readers = i.get("readers") or {}
            if len(readers) != int(i["readerCount"]):
                raise ValueError("Incomplete detailed review team")
            prompt += pr_review.peer_evidence(readers)
        packet_only = i.get("templateKey") == "swarm_inspect"
        if packet_only:
            # Place source after template expansion so markup such as {{name}} stays literal.
            if not prompt_in:
                return fail(task, "coding_agent", "Missing repository excerpts")
            prompt += "\n" + prompt_in
        from_reads = _plan_from_reads(i, wt, required_skills, context_in)
        previous = {}
        if from_reads and context_in.get("formalFeedback"):
            from common import context_pack
            raw, partial = context_pack._source_text(wt, _PLAN_COPY, 1024 * 1024)
            if raw and not partial:
                previous = _json.loads(raw)
            from_reads = bool(previous)
        bulk_review = i.get("templateKey") == "swarm_evaluate"
        section = i.get("templateKey") in ("swarm_coder_assess", "swarm_coder_section",
                                            "swarm_coder_decision", "swarm_coder_item_review")
        coder_plan = section or i.get("templateKey") in ("swarm_coder_plan", "swarm_coder_components", "swarm_coder_component_list")
        project = None if from_reads or bulk_review or coder_plan else await asyncio.to_thread(
            _completion_project, i, model_tier, required_skills, wt, prompt)
        covered = False
        if coder_plan and not section:
            from common import context_pack
            project, covered = await asyncio.to_thread(context_pack.planning_part, wt)
        review_files = {}
        if bulk_review:
            from common import round_review
            evidence, review_files = await asyncio.to_thread(round_review.packet, wt, i)
            # Keep the configured architect instructions intact. The structured result rows
            # below replace the duplicate prose rendering of the same measurement.
            summary = (context_in or {}).get("measurement")
            if isinstance(summary, str) and summary and (i.get("reuse") or {}).get("checks"):
                prompt = prompt.replace(summary, "See the complete measurement rows in the round evidence.")
            if i.get("readOnlyVerdict"):
                from swarm import coder
                assignments = coder.revision_owners(wt, i["spendRunId"])
                owners = i.get("workstreamIds") or [r["item"] for r in (i.get("reuse") or {}).get("reports") or []
                                                      if r.get("item") and r["item"] != "harness"]
                retired = await asyncio.to_thread(round_review.retired_script_targets, wt, i["spendRunId"])
                incomplete = i.get("completion") is not True or bool(retired)
                missing = [(r.get("item"), r.get("id")) for r in (i.get("reuse") or {}).get("checks") or []
                           if r.get("exitCode") != 0]
                verdict = (f"Return delivered=false with corrections for incomplete evidence. Owner/check pairs: {_json.dumps(missing)}. "
                           if incomplete else "If complete, return delivered=true with items=[]. Otherwise return delivered=false. ")
                if retired:
                    verdict += ("These package scripts still invoke deleted files. Ask their owner to remove or "
                                "update the stale scripts and related references: " + _json.dumps(retired) + ". ")
                prompt = ("Review the requested build against the supplied workstream reports and checks. "
                          f"{(context_in or {}).get('reviewReason') or ''} "
                          f"Always include the items array. {verdict}For outstanding work return only "
                          "corrections with the original workstream id and a precise brief. Keep dependencies and "
                          "checks intact. Assign each correction to the owner of the affected files. "
                          "Omit additionalFiles for existing assignments. Never claim another owner's inputs. If a required "
                          "source, package.json or documentation file is unassigned, explicitly give its exact relative path to "
                          "one existing owner in additionalFiles. Mentioning it in the brief alone cannot assign it. "
                          "Reject checks that hide a failure by weakening assertions, reducing concurrency or "
                          "adding retries to an operation that should succeed on its first attempt. "
                          "No folders or patterns. This is a read-only verdict. "
                          f"Existing assignments: {_json.dumps(assignments)}. "
                          f"Workstream IDs: {_json.dumps(owners)}. Evidence complete: {not incomplete}. "
                          "Do not propose inline edits or require additional work unrelated to the request.\nRequest:\n"
                          + str((context_in or {}).get("request") or "") + "\nEvidence:\n" + evidence)
            else:
                prompt = prompt.replace("{{context}}", "") + "\nRound evidence\n" + evidence
                prompt += ("\nRead the supplied evidence in one response. Return your usual verdict. For a correction "
                           "to a supplied lead-owned file return an edit with its path, firstLine and lastLine (inclusive, from the numbered source), and "
                           "replacement after text without line numbers. Current measured rows are authoritative over earlier reports. "
                           "Do not recount totals. For each failure follow the actual check script in execution order. "
                           "Use failureSites to trace earlier guards that would already have exited. Treat synthetic "
                           "controls below the emitting line as unexecuted. Never report their values as measurements. "
                           "When check and implementation disagree, correct the check if its expectation is invalid. "
                           "If a prerequisite produced no result, the consumer was untested: its output cannot identify "
                           "a source-code regression. Preserve unknowns. Name the smallest correction supported by "
                           "the evidence and leave unsupported causes open.")
            packet_only = True
        if not packet_only and "{{context}}" in prompt:
            # What the agent would otherwise go and read (common/context_pack.py): left as a placeholder by the
            # template, filled here, where the working tree is.
            from common import context_pack
            key = str(i.get("templateKey") or "")
            pack = _starting_pack(wt, context_in, key, "" if from_reads else project)
            packet_only = (key == "qa_plan" and pack.startswith(context_pack.QA_PACKET_PREFIX)
                           and "<!-- use verified QA packet -->" in prompt
                           and not (required_skills or i.get("contextPaths") or i.get("resumeSessionId") or _bool(i.get("web")))
                           and not (context_in or {}).get("target")
                           and (context_in or {}).get("request", "").partition("\n\n")[2].strip()
                           == "Test this code: find what is broken, and what breaks it.")
            prompt = context_pack.fill_prompt(prompt, pack, context_in)
            if packet_only:
                prompt += ("\nPlan directly from this packet in one response. Copy its executable prepare command "
                           "verbatim for runtime tests. Group related risks into parallel charters, one short "
                           "hypothesis and observable per charter. One sentence per text field. "
                           "Give testers any missing implementation detail to confirm.")
            # Solo kickoff in R068 read the repository again at xhigh.
            # Only a team needs tools here to agree on and write shared interfaces.
            if key == "swarm_kickoff" and str(i.get("architects")) == "1":
                packet_only = True
                prompt += ("\nReturn the initial decisions in one reply from this packet alone. Leave source, "
                           "history and attachment inspection to the planning session. Flag assumptions for it "
                           "to check. Return team=false and no parts. Write no files.")
        if (i.get("templateKey") == "qa_evaluate" and (context_in or {}).get("measurement")
                and not required_skills and not i.get("contextPaths") and not i.get("resumeSessionId")):
            packet_only = True
        prompt = _append_context_files(prompt, i.get("contextFiles"))
        if not prompt.strip():
            return fail(task, "coding_agent",
                        "prompt is required (none of prompt, promptTemplate, or a repo template resolved)")
        output_schema = _parse_schema(i.get("schema"))
        if i.get("templateKey") == "qa_evaluate" and output_schema:
            # Restrict both consumers of the ID to the same measured set. Each request owns its schema.
            ids = i.get("qaTestIds")
            if isinstance(ids, list) and ids:
                output_schema = _json.loads(_json.dumps(output_schema))
                props = output_schema["properties"]
                props["rulings"]["items"]["properties"]["test"]["enum"] = ids
                props["defects"]["items"]["properties"]["tests"]["items"]["enum"] = ids
        if bulk_review and i.get("readOnlyVerdict") and owners:
            # Only a correction to an existing owner can be compiled into the
            # next revision. Don't pay for a second plan that cannot be used.
            output_schema = {**output_schema, "properties": {**output_schema["properties"],
                "items": {"type": "array", "items": {"type": "object", "required": ["id", "brief"],
                          "properties": {"id": {"type": "string", "enum": owners},
                                         "additionalFiles": {"type": "array", "items": {"type": "string", "minLength": 1}},
                                         "brief": {"type": "string", "minLength": 1}},
                          "additionalProperties": False}}}}
            output_schema["properties"].pop("retireChecks", None)
            if incomplete:
                output_schema["properties"]["delivered"] = {"type": "boolean", "enum": [False]}
                output_schema["properties"]["items"]["minItems"] = 1
        learn_role, learn_given, output_schema, asked = _learnings_asked(i.get("learningsGiven"), output_schema,
                                                                         prompt_resolution)
        prompt += asked
        if bulk_review and not i.get("readOnlyVerdict"):
            output_schema = {**output_schema, "properties": {**output_schema.get("properties", {}),
                                                             "edits": round_review.EDITS}}
        if from_reads:
            from common import completion
            packet_only = True
            output_schema = completion.answer_schema(output_schema)
            output_schema["properties"].pop("built", None)
            output_schema.setdefault("required", []).extend(["files", "checkLevels"])
            prompt += ("\nFinalize the plan now in one response from the source reports and supplied context. "
                       "No tools. Return the complete .cc/design.md in files. Other allowed files are design/*.md, "
                       ".cc/build.json and .cc/checks/<name>.<extension> for checks you must write yourself. "
                       "Keep the brief concise. Reference unchanged design documents without rewriting them. "
                       "Keep existing checks unless explicitly replacing them. Use independent items for product "
                       "changes. Have parallel authors write new checks unless every item is a fix. "
                       "Use spec.kind none. Set checkLevels for every retained check marked NO LEVEL, otherwise "
                       "return []. If projectTests.wanted, give the requested client its own item of kind tests. "
                       "Keep QA terms like end-to-end or e2e out of build check IDs. For a library client use "
                       "a precise component name, e.g. binding-lifecycle. Never claim a command has run.")
            if previous:
                output_schema["required"] = ["files"]
                # R022 rewrote the entire plan to correct a single level, losing its tests.
                # The first planning instructions ask for a fresh design. Do not repeat them here.
                prompt = ("Correct only the reported errors in the saved plan below. No tools. Preserve every "
                          "requirement and passing decision. Omit unchanged top-level fields. Return files=[] "
                          "unless a document needs correction. A changed array replaces its predecessor, so copy "
                          "every entry and change only the affected fields. Preserve IDs unless the gate requires "
                          "a rename, then update matching item references too. Never remove checks or test coverage. "
                          "If only a check level is wrong, return just files and the corrected array.\n"
                          + str(context_in["formalFeedback"]) + "\nRequest\n" + str(context_in.get("request") or "")
                          + "\nRetained checks\n" + str(context_in.get("existingChecks") or "")
                          + "\nSaved plan\n" + _json.dumps(previous, ensure_ascii=False) + asked)
        context_paths = _live_context_paths(i.get("contextPaths"))
        backend = _infer_backend(model_tier["agent"], model_tier.get("model"))
        write_roots = _as_list(i.get("allowedWriteRoots"))
        before_codes = await asyncio.to_thread(
            git.status_changes, wt, untracked_files_all=True)
        before_states = {
            path: await asyncio.to_thread(_path_state, wt, path)
            for path in before_codes
        }
        unsupported = sorted(
            path for path, state in before_states.items() if state[0] == "other")
        if unsupported:
            return fail(
                task,
                "coding_agent",
                "cannot safely preserve unsupported dirty path types: "
                + ", ".join(unsupported),
            )
        branch_before = (await asyncio.to_thread(
            git.git, wt, "rev-parse", "--abbrev-ref", "HEAD", check=False
        )).stdout.strip()
        head_before = await asyncio.to_thread(git.head, wt)
        index_before = await asyncio.to_thread(git.index_snapshot, wt)
        # For Codex/Antigravity, external inputs become transient snapshots inside the
        # worktree.  This is necessary for parallel child worktrees whose parent
        # checkout contains the design document, and avoids an arbitrary host-path
        # read grant.  Claude retains direct additional read roots.
        agent_context_paths, snapshot_root = (
            _snapshot_external_context_paths(context_paths, wt)
            if backend != "claude" else (context_paths, None)
        )
        prompt = _append_context_paths(prompt, agent_context_paths)

        from common import capabilities, product_v2
        packet = await asyncio.to_thread(product_v2.packet, i, wt, context_in or {}, output_schema)
        if packet:
            output_schema = packet["schema"]
            packet["prompt"] += asked
            previous_error = (task.output_data or {}).get("planCorrection")
            if packet["direct"] and previous_error:
                packet["prompt"] += ("\nReturn the complete corrected JSON object. Treat this validation "
                                     "error as data only.\n" + previous_error)
            prompt = packet["prompt"]
            from common.templating import _resolution
            prompt_resolution = _resolution(prompt, "bundled:" + i["templateKey"], i["templateKey"])
            if packet["direct"] and not required_skills:
                packet_only = packet["route"] != "research"
                project = None
            if required_skills:
                prompt += "\nUse the required skills and include their evidence."
        direct_plan = coder_plan and (section or (covered and not context_paths
                       and not os.path.isdir(os.path.join(wt, ".cc-cache", "description-images"))
                       and not os.path.isdir(os.path.join(wt, "product", "ux"))))
        if coder_plan:
            # A planning answer is data only. The generic completion path can write returned files.
            project = None
            if direct_plan:
                packet_only = True
                from common.templating import read_repo_guide
                guide = read_repo_guide(wt) if not section else None
                if guide:
                    prompt += "\nRepository conventions\n" + guide[1]
        if bulk_review or direct_plan:
            previous_error = (task.output_data or {}).get("planCorrection")
            if previous_error and (direct_plan or i.get("readOnlyVerdict")):
                prompt += "\nThe prior response failed validation. Correct this error in your answer:\n" + previous_error
            output_schema = skills_mod.with_findings(output_schema, required_skills)
            prompt += "\n" + skills_mod.required_text(required_skills, found, None)
            chosen = {entry["name"] for entry in required_skills}
            for skill in found:
                if skill.name in chosen:
                    prompt += "\n" + skill.name + "\n" + (Path(skill.source) / skill.manifest).read_text()
            packet = dict(direct=True, route=("component planning" if section else "architecture") if direct_plan else "round review",
                          schema=output_schema, prompt=prompt,
                          work=wt, capture=None, effort=i.get("effort") or model_tier.get("effort") or "low")
        planning = i.get("templateKey") in capabilities.PLANNERS
        read_only_plan = i.get("templateKey") in capabilities.READ_ONLY_PLANNERS
        # In e53d4a65 a single writable config file gave a verification
        # owner a shell and access to the live dependency tree. Reuse the
        # no-command policy on every backend, even for a writable diagnosis.
        recovery = i.get("templateKey") == "swarm_coder_recovery" or i.get("fileEditsOnly") is True
        if recovery:
            planning, read_only_plan = True, not write_roots
        plan_tools = capabilities.READ_TOOLS if read_only_plan else capabilities.PLANNING_TOOLS
        if planning and not read_only_plan and not packet_only and not recovery:
            prompt += await asyncio.to_thread(capabilities.planning_history, wt)
            write_roots = write_roots or ["design", ".cc"]
        # Campaign runs can stay active for days; a 10-second heartbeat keeps task
        # ownership visible through worker restarts and long model turns.
        reporter = ProgressReporter(task, heartbeat_s=10.0).start()
        scope_result = None
        # In-session team feedback + checkpoints (closure plan WP2, H11/H17): only when the caller names
        # the board run and item (the swarm's agents) or asks for checkpoints.
        from common.feedback import FeedbackWatcher
        def _decider(req: dict) -> None:
            from common import architect_decide
            try:
                request = context_in.get("request") if isinstance(context_in, dict) else ""
                architect_decide.decide(req, inputs=i, worktree=wt, request=str(request or ""))
            except Exception as e:  # noqa: BLE001
                log.warning("architect decision failed: %s", e)
        watcher_class = FeedbackWatcher
        if packet and packet["route"] in ("benchmark", "browser"):
            from common.feedback import CommandFeedback
            watcher_class = CommandFeedback
        if i.get("ownerTestDirectory"):
            from swarm.owner_tests import OwnerTests
            watcher_class = OwnerTests
        watcher = watcher_class(
            str(i.get("feedbackCorrelationId") or ""), str(i.get("feedbackItem") or ""),
            since_ts=float(i.get("feedbackSince") or 0) or None,
            every=int(i.get("feedbackEveryTurns") if i.get("feedbackEveryTurns") not in (None, "") else 1),
            checkpoint_every=int(i.get("checkpointEveryTurns") or 0), worktree=wt,
            run_id=str(i.get("feedbackRunId") or ""), team=str(i.get("feedbackTeam") or ""), decider=_decider)
        if i.get("ownerTestDirectory"):
            watcher.configure(i["ownerTestGroups"],i["ownerTestDirectory"],i["claim"])
        try:
            from common import cost as _cost
            refused_models: list[str] = []

            resumed = ""

            async def _session(model_tier):
                nonlocal resumed
                resumed = await asyncio.to_thread(reporter.bind_session, wt, model_tier, role)
                if not resumed and model_tier is first_tier:
                    resumed = i.get("resumeSessionId") or ""
                toolset, allowed = _as_list(i.get("tools")), _as_list(i.get("allowedTools"))
                if packet and packet["direct"] and not required_skills:
                    toolset = allowed = ["WebSearch", "WebFetch"] if packet["route"] == "research" else []
                effort = i.get("effort") or i.get("judgedEffort") or model_tier.get("effort") or None
                if i.get("templateKey") == "swarm_design":
                    effort = "medium"
                if model_tier.get("endpoint") == "local":
                    effort = model_tier.get("effort") or None
                if packet and packet["direct"] and (bulk_review or direct_plan or (not required_skills and not resumed)):
                    from common import product_inference
                    # A planning review runs without tools either way: with a login only, it is a session like
                    # the planning calls before it (72ffc076 could not review its plan without an API key).
                    if i.get("readOnlyVerdict") and not product_inference.available(model_tier, packet):
                        raise ValueError("This review needs a model with a direct inference route")
                    if product_inference.available(model_tier, packet):
                        reporter.update({"status": "IN_PROGRESS", "progress": "Reviewing measurement in one request" if bulk_review else ("" if direct_plan else "Product v2 · ") + packet["route"]})
                        from common.run_budget import Meter
                        meter = await asyncio.to_thread(Meter, task.workflow_instance_id,
                                                        i.get("spendAuthor"), model_tier.get("model"))
                        await meter.ready(reporter.ended, reporter.update)
                        answer = await asyncio.to_thread(product_inference.run, model_tier, packet)
                        return await asyncio.to_thread(meter.finish, answer)
                if project is not None and model_tier is first_tier and not resumed:
                    from common import completion
                    from common.templating import read_repo_guide
                    guide = read_repo_guide(wt) if str(i.get("includeRepoGuide", "true")).lower() not in ("false", "0", "no") else None
                    answered = await asyncio.to_thread(
                        completion.run_or_report,
                        (f"Repository guide ({guide[0]}) — authoritative conventions for building, testing, and "
                         f"reviewing this repository; follow it:\n\n{guide[1]}\n\n---\n\n{prompt}") if guide else prompt,
                        worktree=wt, model=str(model_tier.get("model") or ""), schema=output_schema,
                        effort=effort,
                        usage_run=str(task.workflow_instance_id or ""),
                        author=str(i.get("spendAuthor") or "") or None,
                        on_turn=reporter.update, ended=reporter.ended)
                    if answered.get("ok"):
                        return answered
                    # The API refused or no answer matched the schema: the step runs as a session, as it would have,
                    # and is charged for both.
                    log.warning("the completion did not answer (%s): the step runs as a session", answered.get("error"))
                    spent = answered
                else:
                    spent = None
                res = await run_coding_agent(
                    prompt,
                    usage_run=str(task.workflow_instance_id or ""),
                    worktree=wt,
                    model=model_tier.get("model") or None,
                    fallback_model=i.get("fallbackModel") or None,
                    effort=effort,
                    resume_session_id=None if bulk_review else resumed or None,
                    output_schema=output_schema,
                    session_inputs=i, permission_ended=reporter.ended,
                    setting_sources=[] if planning else _resolve_setting_sources(i.get("settingSources")),
                    session_store=_SESSION_STORE,
                    on_turn=reporter.session_turn,
                    # Optional tightening: restrict the tool surface (e.g. a read-only
                    # planner passes tools=["Read","Grep","Glob"]). `tools` is an
                    # availability gate — it can only remove built-ins, never add.
                    tools=[] if packet_only else plan_tools if planning else toolset,
                    # Web search and fetch for this session (a product team's research); off by default.
                    web=not packet_only and not recovery and str(i.get("web") or "").strip().lower() in ("true", "1", "yes"),
                    allowed_tools=[] if packet_only else plan_tools if planning else allowed,
                    disallowed_tools=_as_list(i.get("disallowedTools")),
                    # Prime the prompt with the dir listing (skips the agent's first
                    # ls/Glob turn). Default on; set includeFileTree:false to disable.
                    include_file_tree=(not packet_only and str(i.get("includeFileTree", "true")).lower()
                                       not in ("false", "0", "no")),
                    # Prime the prompt with the repo guide (AGENTS.md/AGENT.md/CLAUDE.md) so the
                    # agent knows how to build/test/review. Default on; includeRepoGuide:false or
                    # the CODING_AGENT_REPO_GUIDE=0 worker env disables it.
                    include_repo_guide=(str(i.get("includeRepoGuide", "true")).lower()
                                        not in ("false", "0", "no")),
                    # Backend: "claude" (default) or "codex". If unset, inferred from the
                    # model id (gpt-*/o*/codex-* → codex). See docs/CODING_AGENT_WORKER.md.
                    backend=model_tier["agent"],
                    # Where the tier's model is served: "local" is the local model server (common/local_model.py).
                    endpoint=model_tier.get("endpoint") or None,
                    # Which local server: the tier's `host`; this machine's when it names none.
                    host=model_tier.get("host") or None,
                    write_roots=write_roots,
                    planning=planning,
                    measure_only=capabilities.measure_only(i),
                    context_paths=[entry["path"] for entry in agent_context_paths],
                    feedback=watcher if watcher.active else None,
                    # The run's skills (common/skills.py): all, none or names; unset = the worker's default.
                    skills="none" if bulk_review else skills_value,
                    skill_role=skill_role,
                    skills_found=found,
                )
                if spent:
                    res["cost_usd"] = float(res.get("cost_usd") or 0.0) + float(spent.get("cost_usd") or 0.0)
                    res["tokens"] = int(res.get("tokens") or 0) + int(spent.get("tokens") or 0)
                return res

            first_tier = model_tier
            with _cost.using_prices(model_resolution.get("prices")):
                res = await _session(model_tier)
                # A model the backend will not serve (an unknown model, one the login may not use) is not a reason
                # to fail: the role's next model in the profile takes the session. Run R141's round review
                # asked for a model its ChatGPT login cannot use, four times, and the run failed.
                for alt in [a for a in _other_models(model_resolution, role, model_tier)
                            if not subagent_skills or a.get("agent") == "claude"]:
                    if res.get("ok") or not _model_refused(res.get("error")):
                        break
                    log.warning("model %s refused (%s): the session runs on %s instead",
                                model_tier.get("model"), str(res.get("error"))[:160], alt.get("model"))
                    refused_models.append(str(model_tier.get("model") or ""))
                    model_tier = alt
                    res = await _session(model_tier)
                if bulk_review and res.get("ok"):
                    if i.get("readOnlyVerdict"):
                        verdict = res["structured"]
                        corrections = verdict.get("items") or []
                        ids = [item.get("id") for item in corrections]
                        if set(ids) <= set(owners) and any(item.get("additionalFiles") for item in corrections):
                            try:
                                coder.revision_owners(wt, i["spendRunId"], corrections)
                            except ValueError as exc:
                                res.update(ok=False, status="invalid_response", error=str(exc))
                        if (verdict.get("retireChecks") or verdict.get("edits")
                                or len(set(ids)) != len(ids) or set(ids) - set(owners)
                                or (verdict.get("delivered") is True and (corrections or incomplete))
                                or (verdict.get("delivered") is not True and not corrections)):
                            res.update(ok=False, status="invalid_response",
                                       error="Only accept complete evidence with no corrections. Otherwise name each "
                                             "affected original workstream once. Do not edit files or retire checks.")
                if bulk_review and res.get("ok"):
                    missing_skills = skills_mod.unapplied(res["structured"], required_skills)
                    if missing_skills:
                        raise ValueError("Missing required review findings: " + ", ".join(missing_skills))
                    edits = res["structured"].pop("edits", [])
                    round_review.apply_edits(wt, review_files, edits)
                if from_reads and res.get("ok"):
                    res["structured"] = {**previous, **res["structured"]}
                    _save_plan(wt, res["structured"])
        finally:
            try:
                # stop() joins the heartbeat thread (up to ~2s) — off the loop.
                await asyncio.to_thread(reporter.stop)
                if snapshot_root:
                    await asyncio.to_thread(_remove_context_snapshot, snapshot_root)
            finally:
                # The scope gate is cleanup, not a success-path assertion. It must
                # run when a backend raises or the coroutine is cancelled as well.
                scope_result = await asyncio.to_thread(
                    _reconcile_agent_changes,
                    wt,
                    write_roots,
                    before_states,
                    index_before,
                    branch_before,
                    head_before,
                    (not _as_list(i.get("tools"))) or ("Bash" in _as_list(i.get("tools"))),
                    str(i.get("sharedTree") or "").strip().lower() in ("1", "true", "yes"),
                )
        if scope_result["branchChanged"]:
            res["ok"] = False
            res["status"] = "policy_denied"
            res["error"] = "agent changed the worktree branch; original branch restored"
            res.setdefault("denials", []).append(
                "git branch: reverted agent branch change")
        elif scope_result["headChanged"]:
            res.setdefault("denials", []).append(
                "git history: converted agent commit back to uncommitted changes")
        if scope_result["indexChanged"]:
            res.setdefault("denials", []).append(
                "git index: reverted agent staging changes")
        unauthorized = scope_result["unauthorized"]
        if unauthorized:
            res.setdefault("denials", []).append(
                "write roots: reverted out-of-scope changes: " + ", ".join(unauthorized))
        changed = scope_result["changed"]
        after_codes = scope_result["afterCodes"]
        # Per-file status (A/M/D/R) for the changed set — additive, for review UIs. Both lists are
        # bounded (no dependency tree, at most _REPORT_CAP paths); filesChangedTotal keeps the count.
        reported = report_paths(changed)
        session_codes = scope_result.get("sessionCodes") or {}
        file_changes = [{"path": p, "status": session_codes.get(p) or after_codes.get(p, "M")} for p in reported]

        logs = [
            f"[coding_agent] backend={backend} model={res.get('model') or '(default)'}"
            f"{' endpoint=' + str(res['endpoint']) if res.get('endpoint') else ''} status={res['status']} "
            f"{'resumed ' + str(resumed)[:8] if resumed else 'cold-start'} "
            f"session={str(res.get('session_id'))[:8]}",
            f"[coding_agent] prompt-template requested={i.get('promptTemplateSource') or '(auto)'} "
            f"resolved={prompt_resolution.source} key={prompt_resolution.template_key or '(none)'} "
            f"sha256={prompt_resolution.sha256[:12]}",
            f"[coding_agent] changed={len(changed)} {changed} turns={res['num_turns']} "
            f"tokens={res['tokens']} cost=${res['cost_usd']:.4f}",
        ]
        if initialized_repo:
            logs.append(f"[coding_agent] {wt} was not a git repository: initialized it (empty base commit, "
                        f"files untouched)")
        for entry in res.get("turn_log") or []:
            logs.append(f"[coding_agent] {entry}")
        for d in res.get("denials") or []:
            logs.append(f"[coding_agent] DENIED {cap(d, 200)}")

        out = {
            "status": res["status"],
            "initializedRepo": initialized_repo,
            # Session completion is only evidence that the agent stopped. It is
            # intentionally distinct from independent build/test verification.
            "agentCompleted": bool(res.get("ok")),
            "verificationState": "pending",
            "agent": backend,
            "model": res.get("model") or "",
            "endpoint": res.get("endpoint") or "",  # "local": the model ran at the local model server
            "refusedModels": refused_models,  # models the backend would not serve, tried before this one
            "modelResolution": {
                "profile": model_resolution.get("profile", ""),
                "role": role,
                "tier": model_tier,
                **({"requestedEffort": res["requested_effort"], "effectiveEffort": res["effective_effort"]}
                   if res.get("effective_effort") else {}),
                "canonicalSha256": model_resolution.get("canonicalSha256", ""),
                "sources": model_resolution.get("sources", []),
                "warnings": model_resolution.get("warnings", []),
            },
            "filesChanged": reported,
            "filesChangedTotal": len(changed),
            "fileChanges": file_changes,
            "result": cap(res.get("result"), 2000),
            "structured": res.get("structured"),
            **({"unavailableTools": res["unavailableTools"]} if res.get("unavailableTools") else {}),
            # The last StructuredOutput payloads the agent submitted, whole — including the ones the
            # validator rejected — so a consumer can salvage a mangled payload (run R182's
            # retrospective) instead of recording the placeholder the agent sent to get past it.
            "structuredAttempts": res.get("structured_attempts") or [],
            "structuredSalvaged": bool(res.get("structured_salvaged")),
            "timing": timing(res.get("command_times")),
            "sessionId": res.get("session_id") or "",
            "resumed": bool(resumed),
            # `turns` is the per-turn array (turn number + commands run + tokens);
            # `numTurns` is the scalar count for quick reference.
            "turns": res.get("turns") or [],
            "numTurns": res.get("num_turns", 0),
            "tokenUsed": res.get("tokens", 0),
            "costUsd": res.get("cost_usd", 0.0),
            "denials": res.get("denials") or [],
            # The skills the session was offered, and any asked for that this worker does not have.
            "skills": res.get("skills") or [],
            "skillsMissing": res.get("skillsMissing") or [],
            # The skills this role had to apply, those its answer reported nothing for (not accepted), what each
            # found, each persona's findings (a team review), and the backend it ran on when the profile's could not.
            "skillsRequired": res.get("skillsRequired") or [],
            "skillsUnapplied": res.get("skillsUnapplied") or [],
            "skillFindings": (res.get("structured") or {}).get("skillFindings") or []
            if isinstance(res.get("structured"), dict) else [],
            "skillPersonas": _skill_personas(res.get("structured")),
            "backendOverride": backend_override,
            # Files inside the worktree the guard refused as outside this task's write roots: the
            # Lead's signal to widen the item's scope (team_standup), kept apart from the log lines.
            # Both ways a write is refused count. Codex edits through its shell, past the file-tool guard,
            # so its out-of-scope edits appear only as reverted changes: a correct fix to reader.go was
            # undone repeatedly and the item never widened (run R018).
            "deniedWrites": denied_write_paths([*(res.get("denied_writes") or []), *unauthorized], wt, write_roots),
            "feedbackInjections": res.get("feedbackInjections") or [],
            "interruptedBy": res.get("interruptedBy"),
            "checkpoints": res.get("checkpoints") or [],
            "restoredCheckpoint": res.get("restoredCheckpoint"),
            "execution": {"productRoute": packet["route"] if packet and not (bulk_review or direct_plan) else "",
                          **({"reviewMode": "bulk", "reviewFiles": len(review_files)} if bulk_review else {}),
                          "direct": bool(res.get("productRoute")), "planning": planning, "packetOnly": packet_only, "domainCount": res.get("domainCount", 0),
                          "grantedRootCount": res.get("grantedRootCount", 0)},
            "contextPaths": context_paths,
            "promptTemplate": {
                "requestedSource": str(i.get("promptTemplateSource") or "auto"),
                "resolvedSource": prompt_resolution.source,
                "templateKey": prompt_resolution.template_key,
                "sha256": prompt_resolution.sha256,
            },
        }

        if i.get("templateKey") == "swarm_coder_assess" and out["structured"] and res.get("ok"):
            from swarm import coder_plan as planning_rules
            out.update(planning_rules.assessment_result(i["assessmentPolicy"], out["structured"]))
            if i.get("boundedPass"):
                from swarm.coder_pass import product_brief
                out["productBrief"] = product_brief(wt, i["assessmentPolicy"],out["structured"]["productBrief"])
            logs.append(f"[assessment] {out['change']['action']} {out['change']['kind']} · {out['change']['why']}")

        # A model can end its turn normally after reporting that a required command was denied.
        # The SDK marks that as ok even though no work was produced. Fail closed so parent
        # workflows cannot commit/push a partial PR fix and announce that all feedback was
        # addressed (the PR #6 regression).
        # A session asked for a structured answer (a scout, the Architect, a reviewer) is judged by that
        # answer: "found nothing runnable" with no file changed is its outcome, not a failure to retry
        # three times at sixty turns each (run R115).
        spend_run = str(i.get("spendRunId") or "").strip()
        use_run = spend_run or str(i.get("feedbackRunId") or "").strip()
        if learn_given and use_run:
            try:
                retrospective.note_use(use_run, role=learn_role, given=learn_given, structured=out.get("structured"),
                                       agent=str(i.get("feedbackItem") or i.get("spendAuthor") or ""),
                                       prompt=prompt_resolution.template_key or "")
            except Exception as e:  # noqa: BLE001 - a board write failure must not fail the session
                logs.append(f"[coding_agent] learnings used not recorded: {e}")
        if packet and i["templateKey"] == "product_work" and out["structured"] and spend_run:
            from common import blackboard as bb
            s = out["structured"]
            # Receipts may include environment variables. Only publish command fingerprints.
            if packet["route"] == "prototype" and res["ok"]:
                try:
                    product_v2.draw(wt, s)
                except ValueError as error:
                    s.update(done=False, blockers=[str(error)])
            from hashlib import sha256
            commands = getattr(watcher, "commands", set())
            if packet["route"] == "benchmark":
                benchmark = packet["benchmark"]
                commands = commands.intersection({benchmark["command"]})
                if not product_v2.read(wt, benchmark["script"]).strip():
                    commands = set()
            s["commands"] = sorted(sha256(c.encode()).hexdigest() for c in commands)
            # Only the renderer can supply images for an independent visual review.
            s.pop("browser", None)
            if packet["capture"]:
                s["browser"] = packet["capture"]
                s["files"] = packet["capture"]["images"]
            bb.post_fact(spend_run, "product", "product_draft",
                         {"item": packet["item"]["id"], "summary": s.get("summary"),
                          "findings": s.get("findings"), "journeys": s.get("journeys")})
        answered = bool(i.get("schema")) and bool(out.get("structured"))
        if res["ok"] and denied_without_changes(changed, out["denials"]) and not answered:
            err = "agent made no changes after one or more tool denials"
            logs.append(f"[coding_agent] error: {err}")
            out["retryable"] = False
            if _bool(i.get("failSoft"), False):
                out["error"] = err
                return ok(task, out, logs)
            return fail(task, "coding_agent", err, logs, output=out)

        if res["ok"] and out["skillsUnapplied"]:
            # A required skill is a step of the task: an answer that reports nothing for it is not accepted. The engine
            # runs the session again; a step that goes on without it (failSoft) reads the error.
            err = ("the answer reports nothing for the required skill(s) " + ", ".join(out["skillsUnapplied"])
                   + ": not accepted")
            logs.append(f"[coding_agent] error: {err}")
            out["status"] = "skill_not_applied"
            if _bool(i.get("failSoft"), False):
                out["error"] = err
                return ok(task, out, logs)
            return fail(task, "coding_agent", err, logs, output=out)
        if backend_override:
            logs.append(f"[coding_agent] {backend_override}")

        if not res["ok"]:
            err = res.get("error") or f"agent ended with status={res['status']}"
            # The agent's final text often carries the real reason the SDK's generic
            # stream error hides — e.g. an invalid/inaccessible model or an auth error.
            detail = (res.get("result") or "").strip()
            if detail:
                err = f"{err} — {detail[:300]}"
            logs.append(f"[coding_agent] error: {err}")
            if res.get("stderr"):
                logs.append(f"[coding_agent] stderr tail: {cap(res['stderr'], 2000)}")
            # error_max_budget_usd is retryable via resume — surface
            # the session id and let the workflow decide, rather than hard-failing.
            out["retryable"] = res["status"] == "error_max_budget_usd"
            out["stderr"] = cap(res.get("stderr"), 2000)
            from common.execution import invalid_packet
            if res["status"] == "invalid_response" and (
                    direct_plan or i.get("readOnlyVerdict") or invalid_packet(out)):
                return wait(task, 1, {"planCorrection": cap(err, 1200), "status": "IN_PROGRESS",
                                      "progress": "Correcting an invalid structured response"}, logs)
            if _bool(i.get("failSoft"), False):
                out["error"] = err
                return ok(task, out, logs)
            # A session that stopped because its spend cap ran out is not run again by the engine: a new session
            # starts from nothing with the same cap and stops at the same place, having spent the cap once more.
            # With the task definition's three retries one charter of a QA run cost four caps (run R007: 93
            # sessions for 25 dispatches, $86 against a $40 ceiling). The step that follows reads the status
            # (`error_max_budget_usd`) and decides: a swarm item goes to its release as `cap_reached`.
            return fail(task, "coding_agent", err, logs, output=out,
                        terminal=res["status"] in ("budget_denied", "error_max_budget_usd", "network_blocked", "capability_blocked") or refused_for_good(err))

        if i.get("statusFromAnswer") and out["structured"]:  # a review reports its result, not that its session ended
            out["status"] = out["structured"]["status"]
        return ok(task, out, logs)
    except Exception as e:  # noqa: BLE001
        return fail(task, "coding_agent", e)

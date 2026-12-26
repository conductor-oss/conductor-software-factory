"""Git operations on the target repo. Each is exposed as its own discrete worker
task (gitops/tasks.py) for visibility and distribution-readiness. Worktrees live
on a shared filesystem now; ``push``/``pull`` are stubs with real signatures so
moving to multi-host later is a worker-body change only.

Ported from ``git_ops.ts`` + ``integrate.ts``.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .exec import RunError, run

WORKTREES = ".cc-worktrees"


_NON_PRODUCT_PATH_PARTS = {
    ".gradle", ".gradle-local", "build", "target", "out", "dist",
    ".pytest_cache", ".mypy_cache", "coverage", "node_modules",
    # Running the tests writes bytecode next to the sources. Committing it
    # makes the next changed-scope discovery see .pyc paths it cannot map to a
    # test, which blocks verification on an artifact nobody edited.
    "__pycache__", ".ruff_cache", ".tox", ".gradle-cache", "_build", "vendor",
}

# git emits these when two processes touch the same repo/refs at once (a run's
# parallel agents share one clone); we serialize (flock on the shared git dir) and
# retry these.
_GIT_LOCK_HINTS = ("index.lock", "cannot lock ref", "Unable to create",
                   "another git process", "shallow.lock", "packed-refs.lock")


def git(repo: str, *args: str, check: bool = True,
        env: dict[str, str] | None = None, clean_env: bool = False):
    if args and args[0] in {"clone", "push", "fetch", "pull", "ls-remote"} and not clean_env:
        from .capabilities import git_credentials
        env = {**git_credentials(), **(env or {})}
    return run(["git", "-C", repo, *args], check=check, env=env, clean_env=clean_env)


def _trim(s: str) -> str:
    return s.strip()


def _common_gitdir(repo: str) -> str:
    """The SHARED git dir for a repo or any of its worktrees, so a lock taken
    from a worktree serializes against the main repo and sibling worktrees."""
    r = git(repo, "rev-parse", "--git-common-dir", check=False)
    out = _trim(r.stdout)
    if r.code == 0 and out:
        return out if os.path.isabs(out) else os.path.join(repo, out)
    gd = os.path.join(repo, ".git")
    return gd if os.path.isdir(gd) else repo


def _safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "")).strip("-")
    return value[:96] or "workspace"


def validate_repo_path(repo: str) -> str:
    """Reject a repository URL accidentally supplied where a local path is required.

    Resolving ``.../https://github.com/org/repo`` otherwise creates a genuine
    local directory. A worker could initialise it and report a misleading no-op
    instead of explaining that the caller passed the wrong input type.
    """
    raw = str(repo or "").strip()
    if not raw:
        raise ValueError("repoPath is required")
    if "://" in raw or any(part.lower() in {"http:", "https:", "ssh:"}
                         for part in Path(raw).parts):
        raise ValueError("repoPath must be a local filesystem path, not a repository URL")
    return str(Path(raw).expanduser().resolve())


@contextmanager
def _repo_lock(repo: str):
    """Cross-process exclusive lock over a repo's shared git dir (flock)."""
    lock_path = os.path.join(_common_gitdir(repo), "cc-worktree.lock")
    fd = open(lock_path, "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        fd.close()


def _is_git_lock_error(e: Exception) -> bool:
    s = (getattr(e, "stderr", "") or "") + (getattr(e, "stdout", "") or "") + str(e)
    return any(h in s for h in _GIT_LOCK_HINTS)


def _git_retry(fn, attempts: int = 5, base: float = 0.3):
    """Run fn(); retry with backoff only on a transient git-lock error (defense
    for a stale lock the flock can't cover, e.g. a crashed peer)."""
    last: Exception | None = None
    for a in range(attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if not _is_git_lock_error(e) or a == attempts - 1:
                raise
            last = e
            time.sleep(base * (a + 1))
    raise last  # unreachable


def ensure_repo(path: str) -> bool:
    """Make an existing directory a git repository with a HEAD, if it is not one yet; True when it did.

    Any step may be the first to touch a fresh project directory — a program's planner, an intake
    classifier, a bug-fix reproducer — and every one of them reads HEAD (run R265 failed four times on
    `git rev-parse HEAD` in an empty directory before anything else ran). ``ensure_ready`` with
    ``preserve_worktree`` does the work: ``git init``, a local identity if none is configured, and an empty
    base commit that leaves the directory's files exactly as they were. A directory already inside a
    repository with a HEAD is left alone, and a path that does not exist is never created here."""
    if not path or not os.path.isdir(path):
        return False
    if git(path, "rev-parse", "--verify", "HEAD", check=False).code == 0:
        return False
    ensure_ready(path, preserve_worktree=True)
    return True


def ensure_ready(repo: str, *, name: str = "conductor-code",
                 email: str = "harness@conductor.local",
                 preserve_worktree: bool = False) -> dict:
    """Make ``repo`` git-ready so worktree_add/commit won't fail: init if needed,
    set a LOCAL identity only if none is configured, and create an initial commit
    if there is no HEAD. Idempotent — safe to run on an already-prepared repo."""
    repo = validate_repo_path(repo)
    os.makedirs(repo, exist_ok=True)
    inside = git(repo, "rev-parse", "--is-inside-work-tree", check=False)
    initialized = False
    if inside.code != 0 or _trim(inside.stdout) != "true":
        git(repo, "init")
        initialized = True
    repo = str(Path(_trim(git(repo, "rev-parse", "--show-toplevel").stdout)).resolve())
    if not _trim(git(repo, "config", "user.email", check=False).stdout):
        git(repo, "config", "user.email", email)
    if not _trim(git(repo, "config", "user.name", check=False).stdout):
        git(repo, "config", "user.name", name)
    committed = False
    if git(repo, "rev-parse", "--verify", "HEAD", check=False).code != 0:
        if preserve_worktree:
            # Establish an empty base without consuming the caller's staged,
            # unstaged, or untracked files. The outcome branch snapshots them later.
            fd, index_path = tempfile.mkstemp(prefix="conductor-empty-index-")
            os.close(fd)
            os.unlink(index_path)
            env = {"GIT_INDEX_FILE": index_path}
            try:
                git(repo, "read-tree", "--empty", env=env)
                tree = _trim(git(repo, "write-tree", env=env).stdout)
                root_commit = _trim(git(repo, "commit-tree", tree,
                                        "-m", "conductor-code: empty initial base",
                                        env=env).stdout)
                git(repo, "update-ref", "HEAD", root_commit)
            finally:
                try:
                    os.unlink(index_path)
                except FileNotFoundError:
                    pass
        else:
            git(repo, "add", "-A", "--", ".")
            git(repo, "commit", "--allow-empty", "-m", "conductor-code: initial commit")
        committed = True
    branch = _trim(git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout)
    return {"repoPath": repo, "initialized": initialized,
            "initialCommitCreated": committed, "branch": branch,
            "head": _trim(git(repo, "rev-parse", "HEAD").stdout)}


def _branch_exists(repo: str, name: str) -> bool:
    return git(repo, "show-ref", "--verify", f"refs/heads/{name}", check=False).code == 0


def run_specific_branch(requested: str, run_id: str) -> str:
    """Return a stable outcome branch name owned by one workflow execution.

    Callers provide a human-readable base such as ``harness/issue-132``.  The
    workflow execution suffix prevents a later or concurrent run from pushing a
    divergent history to the same remote ref.  Names that already end in this
    run's full or short identity are preserved so nested callers do not append
    the suffix twice.
    """
    safe_run = _safe_name(run_id or "manual")
    short_run = safe_run[:8]
    base = str(requested or "").strip() or "conductor/run"
    owned_suffixes = (
        f"-{safe_run}", f"/{safe_run}", f"-{short_run}", f"/{short_run}",
    )
    candidate = base if base.endswith(owned_suffixes) else f"{base}-{short_run}"
    if run(["git", "check-ref-format", "--branch", candidate], check=False).code != 0:
        raise ValueError(f"invalid outcome branch name: {candidate!r}")
    return candidate


def allocate_outcome_branch(repo: str, requested: str, run_id: str, *,
                            source_branch: str = "") -> str:
    """Return a new run-specific branch that cannot overwrite an existing ref."""
    candidate = run_specific_branch(requested, run_id)
    base = candidate
    if candidate == source_branch or _branch_exists(repo, candidate):
        candidate = f"{base}-2"
    counter = 2
    while candidate == source_branch or _branch_exists(repo, candidate):
        counter += 1
        candidate = f"{base}-{counter}"
    return candidate


def branch(repo: str, name: str, *, run_id: str = "", force_new: bool = False) -> dict:
    source = _current_branch(repo)
    requested = run_specific_branch(name, run_id)
    if source == requested and not force_new:
        return {"branch": requested, "resumed": True}
    actual = allocate_outcome_branch(repo, name, run_id, source_branch=source)
    git(repo, "switch", "-c", actual)
    return {"branch": actual, "resumed": False}


def _validated_relative_paths(repo: str, paths: list[str] | tuple[str, ...] | None) -> list[str]:
    root = Path(repo).resolve()
    valid: list[str] = []
    for raw in paths or []:
        rel = str(raw or "").strip()
        if not rel or os.path.isabs(rel):
            raise ValueError("force-add paths must be non-empty repository-relative paths")
        target = (root / rel).resolve()
        if target == root or root not in target.parents or ".git" in target.relative_to(root).parts:
            raise ValueError(f"force-add path escapes repository safety boundary: {rel}")
        valid.append(target.relative_to(root).as_posix())
    return sorted(set(valid))


def is_vetted_change_path(path: str) -> bool:
    """Whether a changed path is eligible for an automated source commit.

    This is intentionally path-based and conservative: generated build/cache
    directories are never a repair, while normal source, test, config,
    migration, lockfile, and documentation paths remain eligible.
    """
    normalized = Path(path).as_posix()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return bool(normalized) and not any(part in _NON_PRODUCT_PATH_PARTS
                                        for part in Path(normalized).parts)


def vetted_changes(repo: str) -> dict[str, list[str]]:
    """Classify the current worktree without staging it."""
    changed = sorted(status_files(repo))
    allowed = [path for path in changed if is_vetted_change_path(path)]
    rejected = [path for path in changed if not is_vetted_change_path(path)]
    if rejected:
        # A `git mv source.py build/source.py` can present as a source deletion
        # plus an untracked generated-path file after we deliberately clear the
        # index.  Never convert that ambiguous mixed state into an automated
        # source deletion.  A human can review/clean it, while ordinary source
        # edits in the same checkout may still be staged.
        deleted = {
            line.strip() for line in git(repo, "diff", "--name-only", "--diff-filter=D", "HEAD",
                                         check=False).stdout.splitlines()
            if line.strip()
        }
        protected = sorted(path for path in allowed if path in deleted)
        if protected:
            allowed = [path for path in allowed if path not in deleted]
            rejected.extend(f"protected deletion: {path}" for path in protected)
    return {"changed": changed, "allowed": allowed, "rejected": rejected}


def within_write_roots(path: str, write_roots) -> bool:
    """Whether ``path`` is one of ``write_roots`` or under one of them (a root is a file or a directory
    prefix). Empty roots confine nothing."""
    given = [os.path.normpath(str(r).strip()).replace(os.sep, "/") for r in (write_roots or []) if str(r).strip()]
    if not given:
        return True
    roots = [r for r in given if r not in ("", "..") and not r.startswith("../")]  # a root escaping the repo confines to nothing
    if not roots:
        return False
    path = os.path.normpath(str(path).strip()).replace(os.sep, "/")
    return any(r == "." or path == r or path.startswith(r + "/") for r in roots)


def stage_vetted_changes(repo: str, *, force_add_paths: list[str] | tuple[str, ...] | None = None,
                         allow_noop: bool = False, write_roots=None, _locked: bool = False) -> dict:
    """Replace automated staging with the vetted changed-path set only.

    A hard reset is never used; ``git reset`` here only clears the index so a
    pre-existing staged cache file cannot hitch a ride on the repair commit.

    ``write_roots``, when given, confines staging to the item's write roots: the agent runner's guard
    refuses Write/Edit outside them, but Bash can write any file of the worktree (sv-cmd-decr removed a
    sibling's declaration through Bash after the Edit tool refused it, run R209). A change outside
    the roots is left unstaged and reported as ``outsideScope`` — the same refusal the guard records,
    so the Lead widens the item's scope from it instead of integrating an edit nobody owns.
    """
    classified = vetted_changes(repo)
    forced = _validated_relative_paths(repo, force_add_paths)
    forced = [path for path in forced if is_vetted_change_path(path)]
    allowed = sorted(set(classified["allowed"] + forced))
    outside = sorted(path for path in allowed if not within_write_roots(path, write_roots))
    allowed = [path for path in allowed if path not in outside]
    if not allowed:
        rejected_all = classified["rejected"]
        detail = (", ".join(path_sample(rejected_all))
                  + (f" and {len(rejected_all) - PATH_SAMPLE} more" if len(rejected_all) > PATH_SAMPLE else "")
                  ) or "no changed files"
        if outside:
            detail = f"every change is outside the item's write roots: {', '.join(outside)}"
        if allow_noop:
            # A coding task may correctly find nothing to change.  Do not turn
            # that result into a failed workflow, and never stage generated
            # artifacts merely to manufacture a commit.
            with (_nolock() if _locked else _repo_lock(repo)):
                _git_retry(lambda: git(repo, "reset", check=False))
            return {"staged": [], "rejected": classified["rejected"], "outsideScope": outside,
                    "noOp": True, "reason": f"no meaningful source changes: {detail}"}
        raise ValueError(f"no meaningful change to commit; rejected generated/cache-only paths: {detail}")
    with (_nolock() if _locked else _repo_lock(repo)):
        _git_retry(lambda: git(repo, "reset", check=False))
        normal = [path for path in allowed if path not in forced]
        if normal:
            _git_retry(lambda: git(repo, "add", "--", *normal))
        if forced:
            _git_retry(lambda: git(repo, "add", "-f", "--", *forced))
        staged = git(repo, "diff", "--cached", "--name-only", check=False).stdout.splitlines()
    if not staged:
        if allow_noop:
            return {"staged": [], "rejected": classified["rejected"], "outsideScope": outside,
                    "noOp": True, "reason": "no meaningful source changes were staged"}
        raise ValueError("no meaningful change was staged for commit")
    return {"staged": sorted(staged), "rejected": classified["rejected"], "outsideScope": outside, "noOp": False}


@contextmanager
def _nolock():
    yield


def commit(repo: str, message: str = "conductor-code change", *,
           force_add_paths: list[str] | tuple[str, ...] | None = None, write_roots=None,
           atomic: bool = False) -> dict:
    """Stage the vetted changes (within ``write_roots``) and commit. ``atomic`` holds the repo lock across
    staging AND the commit: several agents of one team commit their own files from ONE shared tree, and
    a teammate's ``git reset`` between this agent's staging and its commit would unstage its files."""
    def _run():
        staged = stage_vetted_changes(repo, force_add_paths=force_add_paths, allow_noop=True,
                                      write_roots=write_roots, _locked=atomic)
        if staged["noOp"]:
            return {"commit": head(repo), "stagedPaths": [],
                    "rejectedPaths": path_sample(staged["rejected"]), "rejectedCount": len(staged["rejected"]),
                    "outsideScope": staged.get("outsideScope", []),
                    "noOp": True, "reason": staged["reason"]}
        with (_nolock() if atomic else _repo_lock(repo)):
            result = git(repo, "commit", "-m", message or "conductor-code change", check=False)
            if result.code != 0:
                raise RunError("git commit", result.code, result.stdout, result.stderr)
            sha = head(repo)
        return {"commit": sha, "stagedPaths": staged["staged"],
                "rejectedPaths": path_sample(staged["rejected"]), "rejectedCount": len(staged["rejected"]),
                "outsideScope": staged.get("outsideScope", []), "noOp": False}
    if atomic:
        with _repo_lock(repo):
            return _run()
    return _run()


def exclude_path(repo: str, pattern: str) -> None:
    """Add ``pattern`` to the repository's ``info/exclude`` once (a worktree shares its main
    repository's; a clone has its own), so a seeded cache never shows as an untracked change."""
    rel = git(repo, "rev-parse", "--git-path", "info/exclude", check=False).stdout.strip()
    if not rel:
        return
    path = rel if os.path.isabs(rel) else os.path.join(repo, rel)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        text = open(path).read() if os.path.exists(path) else ""
        if pattern in text.split("\n"):
            return
        with open(path, "a") as fh:
            fh.write(("" if not text or text.endswith("\n") else "\n") + pattern + "\n")
    except OSError:
        return


# A task output is a message, not a dump: a path list read off the filesystem goes into it as its
# count plus this many examples. A failed scaffold carried its 15,000 rejected node_modules paths
# (1 MB) in every attempt's output, joins copied them, and the team workflow passed Conductor's 10 MB
# payload limit and died (run R188). The full list is the tree's own `git status`.
PATH_SAMPLE = 20


def path_sample(paths) -> list[str]:
    return list(paths or [])[:PATH_SAMPLE]


def exclude_generated(repo: str) -> None:
    """Keep generated directories (dependency installs, build output, caches) out of git's view in
    ``repo`` and every worktree that shares its ``info/exclude``, whatever the repository's own ignore
    files say. ``is_vetted_change_path`` already never commits them; excluding them at the source keeps
    `git status` the size of the work. A frontend scaffold with an empty .gitignore and a team's
    `npm install` put 15,000 untracked node_modules files in a shared tree, and its `git status` grew to
    2.8 MB (run R188). Tracked files under such a directory stay tracked: exclude rules apply to
    untracked paths only."""
    for part in sorted(_NON_PRODUCT_PATH_PARTS):
        exclude_path(repo, f"{part}/")


# The harness's own runtime folders inside a working tree: its caches, tools, protected copies and run checkouts.
HARNESS_RUNTIME = (".cc-cache", ".cc-worktrees")


def stage_all(work: str) -> None:
    """Stage the whole tree for a run's commit, never the harness's runtime folders. ``info/exclude`` keeps them
    out only while they are untracked: the example app's first baseline (R308) was taken before its clone
    excluded `.cc-cache/`, so 38 harness files (protected copies of the checks, `qa-run`, check times) stayed tracked,
    and every later round's `add -A` committed them again, into every branch and master."""
    # Generated folders (dependency installs, build output, caches) are excluded HERE, before anything is staged, not
    # only when a session first opens the tree: a run's baseline is committed before any session, so a tree that
    # arrived with an untracked `node_modules` had it committed whole. Follow-up face0176's baseline (d0a6d71) took in
    # 935 files and 516,000 lines of `console/node_modules`, 90% of what its branch adds to master (2026-12-03).
    # What a repository already tracks under such a folder stays tracked: an exclude rule applies to untracked paths.
    exclude_generated(work)
    git(work, "add", "-A")
    git(work, "rm", "-r", "--cached", "--quiet", "--ignore-unmatch", "--", *HARNESS_RUNTIME, check=False)


def working_tree(work: str) -> str:
    """The tree ``stage_all`` and a commit would record for ``work`` as it is now, computed in a private copy of the
    index: the index, the files and every ref stay as they are. A check run between two commits (an item's own check,
    swarm/measure.py ``run_group``) names what it ran on with it, so its pass is kept when the round's measurement
    commits that same tree. "" when git cannot say."""
    import shutil
    fd, index = tempfile.mkstemp(prefix="cc-tree-index-")
    os.close(fd)
    env = {"GIT_INDEX_FILE": index}
    try:
        exclude_generated(work)
        real = _trim(git(work, "rev-parse", "--git-path", "index", check=False).stdout)
        real = real if os.path.isabs(real) else os.path.join(work, real)
        if os.path.isfile(real):
            shutil.copyfile(real, index)   # with its stat cache: only changed files are hashed
        else:
            os.unlink(index)
            git(work, "read-tree", "HEAD", env=env, check=False)
        if git(work, "add", "-A", env=env, check=False).code != 0:
            return ""
        git(work, "rm", "-r", "--cached", "--quiet", "--ignore-unmatch", "--", *HARNESS_RUNTIME, env=env, check=False)
        return _trim(git(work, "write-tree", env=env, check=False).stdout)
    except OSError:
        return ""
    finally:
        try:
            os.unlink(index)
        except OSError:
            pass


def exclude_worktrees(repo: str) -> str:
    """Ignore harness worktrees without modifying the repository's tracked .gitignore."""
    common = os.path.abspath(_common_gitdir(repo))
    path = os.path.join(common, "info", "exclude")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    marker = ".cc-worktrees/"
    current = ""
    try:
        current = Path(path).read_text(encoding="utf-8")
    except OSError:
        pass
    if marker not in {line.strip() for line in current.splitlines()}:
        with open(path, "a", encoding="utf-8") as handle:
            if current and not current.endswith("\n"):
                handle.write("\n")
            handle.write(marker + "\n")
    return path


def remote_urls(repo: str) -> dict[str, str]:
    names = [line.strip() for line in git(repo, "remote", check=False).stdout.splitlines()
             if line.strip()]
    return {
        name: git(repo, "remote", "get-url", name, check=False).stdout.strip()
        for name in names
    }


def worktree_remove_path(repo: str, worktree_path: str, *,
                         remove_nested: bool = True) -> dict:
    """Remove an owned worktree, deepest nested worktrees first, preserving branches."""
    target = os.path.abspath(worktree_path)
    listing = git(repo, "worktree", "list", "--porcelain", check=False).stdout
    paths = [line.split(" ", 1)[1].strip() for line in listing.splitlines()
             if line.startswith("worktree ")]
    selected = []
    for path in paths:
        absolute = os.path.abspath(path)
        if absolute == target or (remove_nested and absolute.startswith(target + os.sep)):
            selected.append(absolute)
    for path in sorted(selected, key=len, reverse=True):
        git(repo, "worktree", "remove", "--force", path, check=False)
    git(repo, "worktree", "prune", check=False)
    return {"removed": selected, "worktreePath": target}


def status_files(repo: str) -> set[str]:
    """Set of paths with uncommitted changes (porcelain), every untracked file listed by itself. Used
    to report filesChanged after an agent edits a worktree and to audit a delivery: with git's default
    collapsing, the first files of a NEW directory showed up as one entry ``resp/`` and the audit
    reported every planned file of the item missing (three no-op repair agents per such fork, run
    R262)."""
    return set(_status_porcelain(repo, untracked_files_all=True))


def _status_porcelain(repo: str, *, untracked_files_all: bool = False) -> dict[str, str]:
    """Return exact paths and XY codes from porcelain v1's NUL format.

    Newline-delimited porcelain is ambiguous for quoted names, embedded newlines,
    and renames.  With ``-z`` paths are literal and a rename/copy's destination is
    the first path followed by a second, source-path field.
    """
    args = ["status", "--porcelain=v1", "-z"]
    if untracked_files_all:
        args.append("--untracked-files=all")
    fields = git(repo, *args, check=False).stdout.split("\0")
    changes: dict[str, str] = {}
    index = 0
    while index < len(fields):
        record = fields[index]
        index += 1
        if not record:
            continue
        if len(record) < 4 or record[2] != " ":
            continue
        code, path = record[:2], record[3:]
        changes[path] = code
        if "R" in code or "C" in code:
            # Consume the source path.  Scope/reporting follows the destination,
            # which is the path whose resulting contents an agent controls.
            index += 1
    return changes


def status_changes(repo: str, *, untracked_files_all: bool = False) -> dict[str, str]:
    """Uncommitted changes with a normalized one-letter status per path:
    A = created (untracked/added), M = updated, D = deleted, R = renamed.
    Complements status_files (which strips the codes)."""
    changes: dict[str, str] = {}
    for path, code in _status_porcelain(
            repo, untracked_files_all=untracked_files_all).items():
        if code == "??" or "A" in code:
            status = "A"
        elif "D" in code:
            status = "D"
        elif "R" in code:
            status = "R"
        else:
            status = "M"
        changes[path] = status
    return changes


def index_snapshot(repo: str) -> tuple[str, bytes | None]:
    """Capture the worktree's exact index so an agent cannot leave staged edits."""
    path = _trim(git(repo, "rev-parse", "--git-path", "index").stdout)
    if not os.path.isabs(path):
        path = os.path.join(repo, path)
    path = os.path.abspath(path)
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except FileNotFoundError:
        data = None
    return path, data


def restore_index(snapshot: tuple[str, bytes | None]) -> None:
    """Restore a snapshot made by :func:`index_snapshot` atomically."""
    path, data = snapshot
    if data is None:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.harness-{os.getpid()}-{threading.get_ident()}"
    try:
        with open(temporary, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    finally:
        try:
            os.remove(temporary)
        except FileNotFoundError:
            pass


def restore_path(wt: str, path: str) -> None:
    """Undo a change to a single path: revert a tracked file to HEAD, or remove
    an untracked new file. Used to enforce file-scope/protected guardrails."""
    tracked = git(wt, "ls-files", "--error-unmatch", path, check=False).code == 0
    if tracked:
        git(wt, "checkout", "--", path, check=False)
    else:
        try:
            target = os.path.join(wt, path)
            if os.path.isdir(target):
                shutil.rmtree(target)
            else:
                os.remove(target)
        except OSError:
            pass


def head(repo: str) -> str:
    return _trim(git(repo, "rev-parse", "HEAD").stdout)


def canonical_commit(repo: str, revision: object, *, field: str = "commit") -> str:
    """Resolve an abbreviated or full object ID to one unambiguous commit ID."""
    value = str(revision or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", value):
        raise ValueError(f"invalid {field}: {value!r}")
    resolved = git(repo, "rev-parse", "--verify", f"{value}^{{commit}}", check=False)
    if resolved.code != 0:
        raise ValueError(f"{field} does not resolve uniquely: {value}")
    return _trim(resolved.stdout)


def has_conflicts(repo: str) -> list[str]:
    out = git(repo, "diff", "--name-only", "--diff-filter=U", check=False).stdout
    return [f for f in out.split("\n") if f.strip()]


def _current_branch(repo: str) -> str:
    return _trim(git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout)


def clone(repo_url: str, dest: str | None = None, *, branch: str | None = None,
          depth: int | None = None, no_local: bool = False,
          env: dict[str, str] | None = None, clean_env: bool = False) -> dict:
    """Clone a remote repo. ``dest`` defaults to the repo name under cwd; a shallow
    clone when ``depth`` is set; a specific ``branch`` when given. Assumes git auth is
    already configured (the worker runs github.ensure_git_auth first)."""
    args = ["clone"]
    if no_local:
        args.append("--no-local")
    if branch:
        args += ["--branch", branch]
    if depth:
        args += ["--depth", str(depth)]
    args += [repo_url]
    if dest:
        args += [dest]
    # `git clone` is run from a neutral cwd; -C would need an existing dir.
    if not clean_env:
        from .capabilities import git_credentials
        env = {**git_credentials(), **(env or {})}
    run_res = run(["git", *args], check=True, env=env, clean_env=clean_env)  # noqa: F841 — raises on failure
    if not dest:
        # Derive the directory git created (repo name minus .git).
        tail = repo_url.rstrip("/").rsplit("/", 1)[-1]
        dest = tail[:-4] if tail.endswith(".git") else tail
    return {"repoPath": dest, "branch": _current_branch(dest), "head": head(dest)}


def fetch(repo: str, *, remote: str = "origin", refspec: str | None = None,
          prune: bool = False) -> dict:
    """Fetch from a remote (optionally a refspec, e.g. a PR ref; optionally --prune)."""
    args = ["fetch", remote]
    if prune:
        args.insert(1, "--prune")
    if refspec:
        args.append(refspec)
    with _repo_lock(repo):
        _git_retry(lambda: git(repo, *args))
    return {"fetched": True, "remote": remote, "refspec": refspec or "", "head": head(repo)}


def pull(repo: str, *, remote: str = "origin", branch_name: str | None = None,
         rebase: bool = True) -> dict:
    """Fetch + integrate the remote branch into the current one. Fail-soft on
    conflict: aborts the merge/rebase and returns the conflicted paths rather than
    leaving the tree wedged."""
    br = branch_name or _current_branch(repo)
    args = ["pull", "--rebase" if rebase else "--no-rebase", remote, br]
    with _repo_lock(repo):
        r = _git_retry(lambda: git(repo, *args, check=False))
    conflicts = has_conflicts(repo)
    if conflicts:
        # Abort so the worktree is left clean; caller decides what to do next.
        git(repo, "rebase" if rebase else "merge", "--abort", check=False)
        return {"pulled": False, "remote": remote, "branch": br,
                "conflicts": conflicts, "head": head(repo)}
    if r.code != 0:
        raise RunError(f"git pull {remote} {br}", r.code, r.stdout, r.stderr)
    return {"pulled": True, "remote": remote, "branch": br, "conflicts": [],
            "head": head(repo)}


def push(repo: str, *, branch_name: str | None = None, remote: str = "origin",
         destination_branch: str | None = None, set_upstream: bool = True,
         force_with_lease: bool = False, expected_head: str | None = None) -> dict:
    """Push a branch to a remote. Uses --force-with-lease ONLY when asked (never a
    bare --force); sets upstream tracking by default.

    When ``expected_head`` is supplied, the push is candidate-bound: the named
    local branch must still resolve to that commit and the exact commit SHA is
    used as the source side of the refspec.  This prevents a later local commit
    from being published under an earlier verification result.
    """
    br = branch_name or _current_branch(repo)
    destination = destination_branch or br
    source = br
    expected = str(expected_head or "").strip()
    if expected:
        source = canonical_commit(repo, expected, field="expected candidate commit")
    args = ["push"]
    if set_upstream and "://" not in remote and not remote.startswith("git@"):
        args.append("--set-upstream")
    if force_with_lease:
        args.append("--force-with-lease")
    # Git cannot infer a remote destination from a raw SHA source. Use an
    # explicit heads ref for the candidate-bound form; ordinary branch pushes
    # retain their existing upstream-friendly short refspec.
    destination_ref = destination if destination.startswith("refs/") else f"refs/heads/{destination}"
    refspec = (f"{source}:{destination_ref}" if expected
               else (f"{source}:{destination}" if destination != br else br))
    args += [remote, refspec]
    with _repo_lock(repo):
        if expected:
            actual = _trim(git(repo, "rev-parse", "--verify", f"{br}^{{commit}}", check=False).stdout)
            if actual != source:
                raise ValueError("local branch moved after candidate verification: "
                                 f"expected {source[:12]}, got {actual[:12]}")
        _git_retry(lambda: git(repo, *args))
        # Git accepts --set-upstream with a raw-SHA refspec but does not
        # actually record tracking for the named local branch.  Keep the
        # candidate-bound source refspec and configure tracking explicitly.
        if expected and set_upstream and "://" not in remote and not remote.startswith("git@"):
            tracking_destination = destination.removeprefix("refs/heads/")
            git(repo, "branch", "--set-upstream-to", f"{remote}/{tracking_destination}", br)
    return {"pushed": True, "branch": br, "destinationBranch": destination,
            "remote": remote, "head": source if expected else head(repo),
            "candidateBound": bool(expected)}


# ─────────────────────────────── after a run: continue, summarize, ship ───────────────────────────────
def branch_slug(text: str, *, prefix: str = "swarm", words: int = 5) -> str:
    """A readable outcome-branch prefix from what was asked: ``swarm/postgres-compatible-database``.
    The run id is appended by ``run_specific_branch``, so two runs never share a branch."""
    tokens = re.findall(r"[a-z0-9]+", str(text or "").lower())
    stop = {"a", "an", "the", "and", "or", "of", "to", "in", "for", "with", "on", "create", "build", "make",
            "add", "write", "written", "implement", "please", "that", "this", "it", "is", "be"}
    picked = [t for t in tokens if t not in stop][:words] or ["run"]
    return f"{prefix}/{'-'.join(picked)[:48].strip('-')}"


def _worktree_branches(repo: str) -> dict[str, str]:
    """``{branch: worktree path}`` for every worktree registered on the repository."""
    out, path = {}, None
    for line in git(repo, "worktree", "list", "--porcelain", check=False).stdout.splitlines():
        if line.startswith("worktree "):
            path = os.path.abspath(line.split(" ", 1)[1].strip())
        elif line.startswith("branch ") and path:
            out[line.split(" ", 1)[1].strip().removeprefix("refs/heads/")] = path
    return out


def worktree_of(repo: str, branch: str) -> str:
    """The worktree that has ``branch`` checked out, or "" (none does, or git could not list them)."""
    try:
        return _worktree_branches(repo).get(branch) or ""
    except Exception:  # noqa: BLE001 - an unreadable worktree list holds nothing the page can name
        return ""


def continuation_path(main: str, branch: str) -> str:
    """Where ``continuation_checkout`` makes a new worktree of ``branch``: ``.cc-worktrees/continue-<branch>``."""
    return os.path.join(main, WORKTREES, "continue-" + _safe_name(branch.replace("/", "-")))


def continuation_checkout(repo: str, branch: str) -> str:
    """A checkout of ``branch`` that a follow-up run can use as its repoPath, so it plans against and
    builds on that branch's work. The checkout already holding the branch is reused (the main checkout,
    or an earlier continuation); a finished run's own worktree that still holds it is removed first
    (its branch keeps the work, and a branch can be checked out in one place only). Otherwise a new
    worktree ``.cc-worktrees/continue-<branch>`` is created next to the run worktrees. The user's own
    checkout is never switched."""
    root = os.path.abspath(_trim(git(repo, "rev-parse", "--show-toplevel").stdout) or repo)
    common = os.path.abspath(os.path.join(root, _trim(git(root, "rev-parse", "--git-common-dir").stdout)))
    main = os.path.dirname(common) if os.path.basename(common) == ".git" else root
    if not _branch_exists(main, branch):
        raise ValueError(f"branch {branch} does not exist in {main}")
    holders = _worktree_branches(main)
    held = holders.get(branch)
    runs = os.path.join(main, WORKTREES)
    if held and os.path.dirname(held) == runs and os.path.basename(held).startswith("run-"):
        if git(held, "status", "--porcelain", check=False).stdout.strip():
            raise ValueError(f"{held} holds {branch} with uncommitted changes; commit or discard them first")
        worktree_remove_path(main, held, remove_nested=True)
        held = None
    if held:
        return held
    path = continuation_path(main, branch)
    if os.path.isdir(path):
        worktree_remove_path(main, path, remove_nested=True)
    os.makedirs(runs, exist_ok=True)
    exclude_worktrees(main)
    git(main, "worktree", "add", path, branch)
    return path


# The coding factory's own files in a repository: specs, checks, adapters, the brief, repository memory.
HARNESS_PATHS = (".cc", ".conductor-code")


def harness_ref(run_id: str) -> str:
    """Where a published run keeps its full commit, harness files included."""
    return f"refs/conductor/{str(run_id)[:8]}/harness"


def leave_out_harness_files(repo: str, *, branch: str, head: str, base: str, run_id: str,
                            message: str) -> tuple[str, str]:
    """The commit to publish without the coding factory's own files (``.cc/``: spec, checks, adapter, brief;
    ``.conductor-code/``: repository memory), which mean nothing to the project's people. One commit on top
    of ``base`` with the delivered tree, those paths as ``base`` has them. The local branch moves to it; the
    full delivered commit is kept at ``refs/conductor/<run>/harness`` so a follow-up run carries its spec
    and checks on. ``(commit, harness ref)``; unchanged (``head``, "") when there is nothing to leave out.
    Deterministic (dates and author from ``head``), so a retried publish pushes the same commit.

    Used by both ways a run is published: ``swarm_publish`` for a run from a link, and the console's Open pull
    request and Merge for a local run. The console's pushed the branch as it was, and run face0196's pull request
    carried ``.cc/checks.json``, its design and ``.conductor-code/repo_memory.json``."""
    if not base:
        return head, ""
    git_dir = _trim(git(repo, "rev-parse", "--absolute-git-dir").stdout)
    index = os.path.join(git_dir, f"conductor-publish-{run_id[:8]}.index")
    if os.path.exists(index):
        os.remove(index)
    env = {"GIT_INDEX_FILE": index}
    git(repo, "read-tree", head, env=env)
    for path in HARNESS_PATHS:
        git(repo, "rm", "-r", "-f", "--cached", "--quiet", "--ignore-unmatch", "--", path, env=env)
        for line in git(repo, "ls-tree", "-r", base, "--", path, check=False).stdout.splitlines():
            meta, _, name = line.partition("\t")
            mode, _kind, sha = meta.split()
            git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{name}", env=env)
    tree = _trim(git(repo, "write-tree", env=env).stdout)
    os.remove(index)
    if tree == _trim(git(repo, "rev-parse", f"{head}^{{tree}}").stdout):
        return head, ""
    fmt = _trim(git(repo, "show", "-s", "--format=%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI", head).stdout).split("\x00")
    who = dict(zip(("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME",
                    "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE"), fmt))
    commit = _trim(git(repo, "commit-tree", tree, "-p", base, "-m", message, env=who).stdout)
    ref = harness_ref(run_id)
    # Written once: a branch published again (already without its harness files) must not replace the full commit.
    if git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).code != 0:
        git(repo, "update-ref", ref, head)
    move_branch(repo, branch, commit)
    return commit, ref


def move_branch(repo: str, branch: str, commit: str) -> None:
    """Point ``branch`` at ``commit``. A branch a worktree has checked out (a finished run's own worktree, a
    follow-up's checkout) moves with that worktree (``reset --keep``, which refuses to lose an uncommitted change), so
    the worktree is left clean on the commit rather than showing the difference as changes."""
    holder = _worktree_branches(repo).get(branch)
    if holder:
        git(holder, "reset", "--keep", commit)
    else:
        git(repo, "update-ref", f"refs/heads/{branch}", commit)


def holds_work_of(repo: str, ref: str, into: str = "HEAD") -> str:
    """How ``into`` holds the work of ``ref``: "ancestor" when it has its commits, "rebased" when merging ``ref`` into it
    would change nothing but the harness's own files (``HARNESS_PATHS``), "" when it would. A ``git pull --rebase``
    rewrote run face0196's commits in main, and the next follow-up of the chain was sent to a worktree of the old
    branch although main had every change. A three-way merge (``git merge-tree``), not patch ids: a change made in a
    merge commit counts, a change main reverted does not, and a run's commit from before its harness files were left
    out (``leave_out_harness_files``) is still found in a branch that took the published one."""
    if git(repo, "merge-base", "--is-ancestor", ref, into, check=False).code == 0:
        return "ancestor"
    # merge-tree writes the merged tree as an object. It goes to a throwaway object directory that reads the
    # repository's through an alternate, so a page that asks leaves nothing in the repository.
    objects = _trim(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects").stdout)
    with tempfile.TemporaryDirectory(prefix="conductor-merge-check-") as scratch:
        env = {"GIT_OBJECT_DIRECTORY": scratch, "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects}
        res = git(repo, "merge-tree", "--write-tree", "--no-messages", into, ref, check=False, env=env)
        tree = _trim(res.stdout).split("\n", 1)[0] if res.code == 0 else ""
        if not tree:
            return ""  # a conflict, or no history in common: the merge would change something
        pathspec = ["--", ".", *(f":(exclude){p}" for p in HARNESS_PATHS)]
        same = git(repo, "diff", "--quiet", f"{into}^{{tree}}", tree, *pathspec, check=False, env=env).code == 0
    return "rebased" if same else ""


def branch_summary(repo: str, branch: str, base: str = "") -> dict:
    """What ``branch`` adds over ``base`` (the branch the run started from): commits, files, lines."""
    if not branch or not _branch_exists(repo, branch):
        return {"branch": branch, "exists": False}
    head = _trim(git(repo, "rev-parse", branch).stdout)
    out = {"branch": branch, "exists": True, "head": head, "base": base}
    if base and git(repo, "rev-parse", "--verify", base, check=False).code == 0:
        out["commits"] = int(_trim(git(repo, "rev-list", "--count", f"{base}..{branch}").stdout) or 0)
        stat = _trim(git(repo, "diff", "--shortstat", f"{base}...{branch}", check=False).stdout)
        nums = {k: int(v) for v, k in re.findall(r"(\d+) (file|insertion|deletion)", stat)}
        out.update({"files": nums.get("file", 0), "insertions": nums.get("insertion", 0),
                    "deletions": nums.get("deletion", 0),
                    "merged": bool(holds_work_of(repo, branch, base))})
    return out


def remote_info(repo: str, remote: str = "origin") -> dict | None:
    """The remote a branch can be shipped to: its URL and default branch (from the local tracking
    ref; no network). None when the repository has no such remote."""
    url = remote_urls(repo).get(remote)
    if not url:
        return None
    head = _trim(git(repo, "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD", check=False).stdout)
    default = head.split("/", 1)[1] if "/" in head else ""
    if not default:
        default = next((b for b in ("main", "master") if git(repo, "rev-parse", "--verify",
                                                               f"refs/remotes/{remote}/{b}", check=False).code == 0), "")
    from . import links
    try:
        ref = links.parse(url)
    except links.LinkError:
        ref = None
    github = ref.slug if ref and ref.host == "github.com" and ref.kind == "repo" else ""
    return {"name": remote, "url": url, "defaultBranch": default, "github": github}


def main_checkout(repo: str) -> str:
    """The repository's main checkout, for a path that may be one of its worktrees (a run's continuation checkout
    under ``.cc-worktrees``): every branch of the repository is visible from it."""
    root = os.path.abspath(_trim(git(repo, "rev-parse", "--show-toplevel").stdout) or repo)
    common = os.path.abspath(os.path.join(root, _trim(git(root, "rev-parse", "--git-common-dir").stdout)))
    return os.path.dirname(common) if os.path.basename(common) == ".git" else root


def live_checkout(path: str) -> str:
    """Where to read a run's branches: ``path`` while it exists; once a continuation checkout under ``.cc-worktrees``
    is removed, the main checkout it belonged to (its branches live in the shared repository). A follow-up records the
    continuation checkout as its repository, and removing the example app's merged checkouts left R208's page with no
    result and no Continue (2026-11-23)."""
    if not path or os.path.isdir(path):
        return path
    marker = os.sep + WORKTREES + os.sep
    main = path.split(marker, 1)[0] if marker in path else ""
    return main if main and os.path.isdir(main) else path


RUN_BRANCH_PREFIXES = ("swarm/", "qa/", "product/", "deploy/", "architecture/")


def merge_probe(repo: str, base: str, branch: str) -> tuple[bool, list[str]]:
    """Whether ``branch`` merges into ``base`` without a conflict, and the files that conflict when it does not. Asked of
    git's merge machinery (``merge-tree --write-tree``) without touching any checkout or ref."""
    r = git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", base, branch, check=False)
    lines = _lines(r.stdout)
    return r.code == 0, lines[1:] if r.code == 1 else []


def unmerged_branches(repo: str, base: str) -> list[dict]:
    """The run branches of the repository not yet in ``base``, oldest first: how far each is ahead of and behind
    ``base``, whether another of them already holds all of it (merging that one merges this one), and whether it
    merges cleanly (with the files that conflict when not)."""
    main = main_checkout(repo)
    names = [b for b in _lines(git(main, "branch", "--no-merged", base, "--format=%(refname:short)").stdout)
             if b.startswith(RUN_BRANCH_PREFIXES)]
    out = []
    for b in names:
        clean, conflicts = merge_probe(main, base, b)
        out.append({"branch": b, "head": _trim(git(main, "rev-parse", b).stdout),
                    "ahead": int(_trim(git(main, "rev-list", "--count", f"{base}..{b}").stdout) or 0),
                    "behind": int(_trim(git(main, "rev-list", "--count", f"{b}..{base}").stdout) or 0),
                    "committed": int(_trim(git(main, "log", "-1", "--format=%ct", b).stdout) or 0),
                    "clean": clean, "conflicts": conflicts})
    for o in out:
        o["containedIn"] = next((p["branch"] for p in out if p is not o and p["head"] != o["head"]
                                 and git(main, "merge-base", "--is-ancestor", o["head"], p["head"], check=False).code == 0), "")
    return sorted(out, key=lambda o: o["committed"])


# Files the harness itself keeps, settled by the harness when two lines of work conflict in them: the checks and the
# findings are lists of records with ids (both lines' records are kept), and the repository memory is rewritten by
# every run (the base's copy is kept). Everything else is left with git's conflict markers for the agents.
_UNION_FILES = (".cc/checks.json", ".cc/findings.json")
_OURS_FILES = (".conductor-code/repo_memory.json",)
HARNESS_SETTLED = _UNION_FILES + _OURS_FILES


def _union_records(ours: str, theirs: str) -> str:
    import json as _json
    try:
        a, b = _json.loads(ours or "[]"), _json.loads(theirs or "[]")
    except ValueError:
        return ""
    if not isinstance(a, list) or not isinstance(b, list):
        return ""
    seen, out = {}, []
    for rec in a + b:
        key = rec.get("id") if isinstance(rec, dict) and rec.get("id") else _json.dumps(rec, sort_keys=True)
        if key in seen:
            if seen[key] != rec and isinstance(rec, dict):
                rec = {**rec, "id": f"{rec['id']}-merged"}  # same id, different record: keep both
                key = rec["id"]
            else:
                continue
        seen[key] = rec
        out.append(rec)
    return _json.dumps(out, indent=2) + "\n"


_OVERLAP_IGNORED = (".cc/", ".conductor-code/", "design/", "product/")


def changed_overlap(repo: str, base: str, branch: str) -> dict:
    """How much two lines changed the same files since they parted (the harness's own records, design notes and the
    product folder left out): ``{"shared", "base", "branch", "ratio"}``, ratio over the smaller side. Two builds of the
    same thing change mostly the same files; two features mostly different ones."""
    mb = _trim(git(repo, "merge-base", base, branch, check=False).stdout)
    if not mb:
        return {"shared": 0, "base": 0, "branch": 0, "ratio": 0.0}

    def files(ref: str) -> set:
        return {p for p in _lines(git(repo, "diff", "--name-only", mb, ref, check=False).stdout)
                if not p.startswith(_OVERLAP_IGNORED)}
    a, b = files(base), files(branch)
    shared = len(a & b)
    return {"shared": shared, "base": len(a), "branch": len(b),
            "ratio": round(shared / max(min(len(a), len(b)), 1), 2) if a and b else 0.0}


def start_merge(work: str, repo: str, branch: str, *, keep_ours: bool = False) -> dict:
    """Merge ``branch`` of ``repo`` into the checkout ``work`` (an integration run: deploy run R164's branch could
    not merge into master, conflicting in 15 files). A clean merge is committed. A conflicting one is left in progress
    for the run's agents: harness files are settled here, every other conflict keeps git's markers, and the run's next
    commit concludes the merge. ``{"branch", "clean", "conflicts", "settled"}``."""
    git(work, "fetch", "--quiet", "--no-tags", repo, branch)
    if keep_ours:
        # Two competing builds of the same thing: the line the person chose is this checkout, and the other is recorded
        # as merged without taking any of its files (`-s ours`), so nothing is glued together. The team then ports only
        # what the kept line lacks, reading the other with `git show`.
        git(work, "merge", "--quiet", "--no-edit", "-s", "ours", "-m", f"Merge {branch}, keeping this line's implementation",
            "FETCH_HEAD")
        return {"branch": branch, "clean": True, "keptOurs": True, "conflicts": [], "settled": [],
                "other": _trim(git(work, "rev-parse", "FETCH_HEAD").stdout)}
    r = git(work, "merge", "--no-ff", "--no-commit", "FETCH_HEAD", check=False)
    conflicts = _lines(git(work, "diff", "--name-only", "--diff-filter=U").stdout)
    if r.code == 0 and not conflicts:
        git(work, "commit", "--quiet", "--no-verify", "-m", f"Merge {branch}")
        return {"branch": branch, "clean": True, "conflicts": [], "settled": []}
    settled = []
    for path in conflicts:
        if path in _OURS_FILES:
            git(work, "checkout", "--ours", "--", path)
        elif path in _UNION_FILES:
            merged = _union_records(git(work, "show", f":2:{path}", check=False).stdout,
                                    git(work, "show", f":3:{path}", check=False).stdout)
            if not merged:
                continue
            with open(os.path.join(work, path), "w", encoding="utf-8") as fh:
                fh.write(merged)
        else:
            continue
        git(work, "add", "--", path)
        settled.append(path)
    left = [p for p in conflicts if p not in settled]
    return {"branch": branch, "clean": False, "conflicts": left, "settled": settled}


def conflict_markers(work: str) -> list[str]:
    """Lines of tracked files that still hold git's conflict markers (``file:line``)."""
    r = git(work, "grep", "-n", "-I", "-E", "^(<<<<<<<|>>>>>>>)( |$)", "--", ".", check=False)
    return _lines(r.stdout)[:50]


class MergeBlocked(ValueError):
    """A merge not done because the person's own uncommitted changes are to files the run also changed.
    ``files`` names them; merging with ``set_aside`` keeps the run's version and saves theirs in the stash."""

    def __init__(self, message: str, files: list[str]):
        super().__init__(message)
        self.files = files


def _lines(text: str) -> list[str]:
    return [ln for ln in (text or "").splitlines() if ln.strip()]


def _merge_in_scratch(repo: str, branch: str, into: str) -> dict:
    """A merge commit into a branch no checkout holds and that has moved on (so it cannot be fast-forwarded): made in a
    worktree of its own, removed afterwards. A conflict is aborted and reported; nothing changes. Once the only answer
    was "check it out and merge there", and the console's merge into a pull request's branch stopped on it."""
    import tempfile
    scratch = tempfile.mkdtemp(prefix="cc-merge-")
    os.rmdir(scratch)
    with _repo_lock(repo):
        git(repo, "worktree", "add", "--quiet", scratch, into)
    try:
        done = git(scratch, "merge", "--no-ff", "--no-edit", "-m", f"merge {branch} into {into}", branch, check=False)
        if done.code != 0:
            conflicts = _lines(git(scratch, "diff", "--name-only", "--diff-filter=U", check=False).stdout)
            git(scratch, "merge", "--abort", check=False)
            raise ValueError(f"merging {branch} into {into} conflicts in {', '.join(conflicts[:8]) or 'some files'}; "
                             "nothing was changed")
        return {"merged": True, "fastForward": False, "into": into, "head": _trim(git(repo, "rev-parse", into).stdout)}
    finally:
        with _repo_lock(repo):
            git(repo, "worktree", "remove", "--force", scratch, check=False)


def merge_branch(repo: str, branch: str, into: str, *, set_aside: bool = False) -> dict:
    """Merge a run's branch into ``into`` locally, only when it is safe. Where ``into`` is checked out:
    a fast-forward when possible, else a merge commit; a conflict is aborted and reported, never left
    behind. Where it is not checked out: a fast-forward, else a merge commit made in a worktree of its own
    (``_merge_in_scratch``).

    Uncommitted changes in that checkout no longer stop the merge by themselves (a tracked log file the
    running app rewrites, a script being edited, refused every merge):

    * changes to files the run did not touch are carried through the merge and are still there after it;
    * changes to files the run also changed stop it with ``MergeBlocked``, naming them, unless
      ``set_aside``: then the run's version of those files is kept and the person's is saved in the stash.
    """
    if not _branch_exists(repo, branch) or not _branch_exists(repo, into):
        raise ValueError(f"both {branch} and {into} must be local branches")
    holder = _worktree_branches(repo).get(into)
    if git(repo, "merge-base", "--is-ancestor", branch, into, check=False).code == 0:
        return {"merged": True, "already": True, "into": into, "head": _trim(git(repo, "rev-parse", into).stdout)}
    ff = git(repo, "merge-base", "--is-ancestor", into, branch, check=False).code == 0
    if not holder:
        if not ff:
            return _merge_in_scratch(repo, branch, into)
        with _repo_lock(repo):
            git(repo, "update-ref", f"refs/heads/{into}", _trim(git(repo, "rev-parse", branch).stdout))
        return {"merged": True, "fastForward": True, "into": into, "head": _trim(git(repo, "rev-parse", into).stdout)}
    dirty = _lines(git(holder, "diff", "--name-only", "--no-renames", "HEAD", "--", check=False).stdout)
    brings = set(_lines(git(repo, "diff", "--name-only", "--no-renames", f"{into}...{branch}", "--", check=False).stdout))
    both = [p for p in dirty if p in brings]
    carried = [p for p in dirty if p not in brings]
    if both and not set_aside:
        shown = ", ".join(both[:6]) + (f" and {len(both) - 6} more" if len(both) > 6 else "")
        raise MergeBlocked(f"{holder} ({into}) has uncommitted changes to {len(both)} file(s) this run also changed: "
                           f"{shown}. Commit them first, or merge and set them aside: the run's version is kept "
                           "and yours are saved in git stash.", both)
    label = f"before merging {branch}"
    with _repo_lock(repo):
        if both:
            saved = git(holder, "stash", "push", "-m", label, "--", *both, check=False)
            if saved.code != 0:
                raise ValueError(f"could not set aside the uncommitted changes; nothing was changed: "
                                 f"{(saved.stdout + saved.stderr).strip()[:400]}")
        stashes = len(_lines(git(holder, "stash", "list", check=False).stdout))
        # ``--autostash`` is git's own way to carry local changes through a merge: put aside, merge, put back.
        res = git(holder, "merge", "--ff" if ff else "--no-ff", "--no-edit", *(["--autostash"] if carried else []),
                  branch, check=False)
        if res.code != 0:
            git(holder, "merge", "--abort", check=False)  # puts the carried changes back
            if both:
                git(holder, "stash", "pop", check=False)  # and the ones set aside: exactly as it was
            said = (res.stdout + res.stderr).strip()[:400]
            raise ValueError(f"merging {branch} into {into} conflicts; nothing was changed: {said}" if "CONFLICT" in said
                             else f"git refused to merge {branch} into {into}; nothing was changed: {said}")
        # git keeps what it could not put back as a stash entry instead of leaving conflict markers.
        unapplied = len(_lines(git(holder, "stash", "list", check=False).stdout)) > stashes
    return {"merged": True, "fastForward": ff, "into": into, "checkout": holder,
            "head": _trim(git(holder, "rev-parse", "HEAD").stdout),
            **({"carried": carried} if carried else {}),
            **({"setAside": both, "stash": label} if both else {}),
            **({"unapplied": True} if unapplied else {})}


def code_tree(work: str) -> str:
    """The code's identity without the harness's folders: a hash of the top-level entries of HEAD's tree other than
    `.cc*` and `.conductor-code`. QA's tests and reports (`.cc/qa`) and a deploy's packaging and report (`.cc/deploy`)
    change the full tree, not the code: a QA plan, a kept test's pass and a deploy image are keyed by this."""
    import hashlib
    rows = [line for line in git(work, "ls-tree", "HEAD", check=False).stdout.splitlines()
            if not line.split("\t", 1)[-1].startswith((".cc", ".conductor-code"))]
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:20] if rows else ""


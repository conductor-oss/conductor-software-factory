"""Workers of the ``qa`` workflow (the rules are in ``common/qa.py``; docs/QA.md).

A QA run reuses the swarm's intake, setup, dispatch, item workflow, fold, permissions and finish. These tasks are
what it does differently:

* ``qa_prepare`` turns the lead's plan into the run: how the app is prepared and started (``.cc/qa/app.json``),
  the risk map, the suites that run and why the others do not, the snapshot every test runs a copy of, the runs of
  the tests kept from earlier QA runs, and round one's charters; ``qa_kept_again`` and ``qa_kept`` settle the kept
  runs once their tasks are done;
* ``qa_measure_plan`` decides the harness's own runs of every test the round's testers wrote, on fresh copies of the
  snapshot (``common/qa_run.py``), so a result never depends on what a tester left in the shared tree; performance
  is measured alone, after the other runs; ``qa_measure`` folds the runs into what the lead reviews;
* every one of those runs is a ``qa_test_run`` task of its own, in a dynamic fork (swarm/qa_runs.py);
* ``qa_round`` settles the round after the lead's review: what stands, the next round's charters, whether to
  stop, and the commit, which holds ``.cc/qa`` and nothing else.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import os
import re
import shlex
import threading
import shutil
import sys
import time

from conductor.client.worker.worker_task import worker_task

from common import capabilities, check_execution, git, qa, qa_live, qa_run
from common.results import fail, ok, wait
from swarm import qa_runs, qa_scope

from common import csf_home

PLAN_KIND, MEASURE_KIND, DECIDE_KIND = "qa_plan", "qa_measure", "qa_round"
STALL_AFTER_S = 300
RUNNER_REL = os.path.join(".cc-cache", "bin", "qa-run")
OUT_REL = os.path.join(".cc-cache", "qa-out")
KEPT_FILE = os.path.join(".cc-cache", "qa-kept.json")
GAPS_FILE = os.path.join(".cc-cache", "qa-gaps.json")
COVERAGE_FILE = os.path.join(".cc-cache", "qa-uncovered.json")
HEAD_FILE = os.path.join(".cc-cache", "qa-head")
BASE_FILE = os.path.join(".cc-cache", "qa-base.json")
IMPORT_FILE = os.path.join(".cc-cache", "qa-import.json")
PENDING_EVIDENCE = os.path.join(".cc-cache", "qa-evidence")
PENDING_BASELINES = os.path.join(".cc-cache", "qa-baselines-new")
LOAD_LOCK = csf_home.cache("qa/load.lock")
MAX_BASELINE_BYTES = 20 * 1024 * 1024
FINISH_KIND = "qa_finish"  # a person asked the run to finish with the round it is in (console: Finish after this round)
TARGET_RUNS = 1  # a deployed target is read once, like every test (RUNS_PER_NEW_TEST)
# How many of the harness's own test runs go at once is the ``qa_test_run`` worker's thread count (qa_live.RUNS_AT_ONCE).
TAIL = 800


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _mapping(value) -> dict:
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _env(work: str) -> dict:
    """The environment a QA command runs in under the harness (common/qa_live.py)."""
    return qa_live.env(work)


def _structured(output) -> dict:
    """An agent step's structured answer, whether the workflow passed the step's output or the answer itself."""
    out = _mapping(output)
    inner = out.get("structured")
    if inner is None and isinstance(out.get("result"), dict):
        inner = out["result"].get("structured")
    return _mapping(inner) if inner is not None else out


# ─────────────────────────── kept tests, the snapshot ─────────────────────────
def restore_kept(work: str, repo: str, commit: str = "") -> str:
    """Bring the tests of earlier QA runs into this run's clone, and say where they came from ("" when there
    are none, or the tree already has them). An unmerged ``qa/…`` branch still holds its tests: the newest one
    with a registry is used, so a second QA run reuses the first's instead of writing them again.

    ``commit``: the QA run whose findings this run fixes. Its `.cc/qa/` replaces any the tree has: a main that took
    an earlier QA run's folder holds that run's tests, not the failing ones this run must turn green."""
    if commit:
        git.git(work, "fetch", "--quiet", "--no-tags", repo, commit)
        if git.git(work, "cat-file", "-e", f"FETCH_HEAD:{qa.ROOT}", check=False).code != 0:
            return ""  # that QA run kept no tests (it stopped before writing any): the tree keeps what it has
        git.git(work, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", qa.ROOT, check=False)
        shutil.rmtree(os.path.join(work, qa.ROOT), ignore_errors=True)
        git.git(work, "checkout", "FETCH_HEAD", "--", qa.ROOT)
        return commit
    if os.path.isfile(os.path.join(work, qa.REGISTRY)):
        return ""
    refs = git.git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname)", "refs/heads/qa/",
                   check=False).stdout.split()
    for ref in refs:
        if git.git(repo, "cat-file", "-e", f"{ref}:{qa.REGISTRY}", check=False).code != 0:
            continue
        git.git(work, "fetch", "--quiet", "--no-tags", repo, ref)
        git.git(work, "checkout", "FETCH_HEAD", "--", qa.ROOT)
        return ref.removeprefix("refs/heads/")
    return ""


def install_runner(work: str) -> str:
    """``.cc-cache/bin/qa-run`` in the run's tree: the one way a QA test is run (common/qa_run.py)."""
    source = os.path.join(os.path.dirname(os.path.abspath(qa.__file__)), "qa_run.py")
    path = os.path.join(work, RUNNER_REL)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    from common import browser_service, tool_shims
    tool_shims.install_port(work)
    if not browser_service._copy_helper(os.path.join(os.path.dirname(source), "csf_port.py"),
                                        os.path.join(os.path.dirname(path), "csf_port.py")):
        raise OSError("cannot install the QA port supervisor")
    with open(source, encoding="utf-8") as fh:
        want = fh.read()
    if _read_text(path) != want:
        # Written aside and moved in: a measurement's checks install it side by side (swarm/measure.py run_one),
        # and one of them must never start a file another is half way through writing.
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(want)
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
    os.chmod(path, 0o755)
    return path


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def import_uncommitted(work: str, repo: str) -> int:
    """A folder whose files were never committed: bring them into the run's clone as one commit, and return how
    many. QA tests a commit. The first step of a run makes a plain folder a repository with an EMPTY first commit
    and leaves its files as they were, so the clone of such a folder held no code at all (run R256: every
    tester reported "there is no code under test in this tree"). A repository that has committed files is
    tested at its commit; what is uncommitted there is counted and named in the report (``uncommitted``)."""
    if git.git(work, "ls-files", check=False).stdout.strip():
        return 0
    listed = git.git(repo, "ls-files", "--others", "--exclude-standard", "-z", check=False).stdout.split("\0")
    files = [p for p in listed if p and not p.startswith((".cc-worktrees/", ".cc-cache/"))]
    for rel in files:
        src, dst = os.path.join(repo, rel), os.path.join(work, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.islink(src):
            os.symlink(os.readlink(src), dst)
        else:
            shutil.copy2(src, dst)
    if files:
        git.git(work, "add", "-A")
        git.git(work, "commit", "--quiet", "--no-verify", "-m",
                f"The code under test: {len(files)} file(s) of {os.path.basename(repo.rstrip('/'))} that were never committed")
        _write_json(os.path.join(work, IMPORT_FILE), {"files": len(files), "repo": repo})
    return len(files)


def uncommitted(work: str, repo: str) -> str:
    """What the report says about code that is in the folder and not in the commit QA tested ("" when there is
    none)."""
    imported = _mapping(_read_json(os.path.join(work, IMPORT_FILE), {}))
    if imported.get("files"):
        return (f"nothing was committed in {repo}: its {imported['files']} file(s) were tested as they are "
                "(they are the first commit of the QA branch)")
    changed = [line for line in git.git(repo, "status", "--porcelain", check=False).stdout.splitlines()
               if line.strip() and not line[3:].startswith((".cc-worktrees/", ".cc-cache/"))]
    if not changed:
        return ""
    return (f"{len(changed)} uncommitted file(s) in {repo} were NOT tested: QA tests the commit it started from "
            f"({', '.join(line[3:] for line in changed[:6])}{' …' if len(changed) > 6 else ''})")


def _content_digests(base: str, paths: list[str]) -> dict[str, str]:
    import hashlib
    out = {}
    for rel in paths:
        try:
            with open(os.path.join(base, rel), "rb") as fh:
                out[rel] = hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            out[rel] = ""
    return out


def runtime_versions(prepare: list[str], env: dict) -> dict[str, str]:
    """The version of each runtime a preparation uses: Node and Python always, and the first word of each prepare
    command (npm, pip, uv, go, cargo, mvn, ...). What cannot be asked is left out, never a reason to fail."""
    from common import check_execution
    tools = ["node", "python3"] + [c.split()[0] for c in prepare if c.split()]
    out = {}
    for tool in dict.fromkeys(os.path.basename(t) for t in tools):
        try:
            r = check_execution.execute([tool, "--version"], cwd=os.getcwd(), env=env, stall_after_s=60)
            out[tool] = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[0][:80] if r.exit_code == 0 else ""
        except (ValueError, OSError, IndexError):
            out[tool] = ""
    return out


def _prepare_commands(work: str, commands: list[str]) -> list[str]:
    """Let Maturin link its own extension when QA also builds a Rust workspace (R045)."""
    import tomllib
    try:
        lines = [shlex.split(c) for c in commands]
        broad = (["cargo", "build", "--workspace"], ["cargo", "build", "--all"])
        if not any(args in broad for args in lines):
            return commands
        with open(os.path.join(work, "pyproject.toml"), "rb") as fh:
            project = tomllib.load(fh)
        if project["build-system"]["build-backend"] != "maturin":
            return commands
        manifest = project["tool"]["maturin"]["manifest-path"]
        if not isinstance(manifest, str) or os.path.isabs(manifest) or ".." in manifest.split("/"):
            return commands
        builds = [args[2:] if args[:2] == ["uv", "run"] else args for args in lines]
        if not any(args[:2] == ["maturin", "develop"] and args[2:] in
                   ([], ["-m", manifest], ["--manifest-path", manifest], ["--manifest-path=" + manifest])
                   for args in builds):
            return commands
        with open(os.path.join(work, manifest), "rb") as fh:
            package = tomllib.load(fh)["package"]["name"]
        if not isinstance(package, str) or not re.fullmatch(r"[\w][\w-]*", package):
            return commands
    except (OSError, ValueError, TypeError, KeyError):
        return commands
    return [f"{command} --exclude {package}" if args in broad else command
            for command, args in zip(commands, lines)]


def build_base(work: str, commit: str, prepare: list[str], env: dict) -> str:
    """The snapshot every test runs a copy of: the code at the commit under test, with the lead's prepare
    commands (install, build) run once. It holds no ``.git``: an agent's sandbox refuses to write one, so no
    tester could copy a snapshot that had it. Returns "" or why it could not be built, by the command that
    failed."""
    from common import check_execution, fs, qa_run
    base = os.path.join(work, qa.BASE)
    fs.remove_tree(base)
    os.makedirs(os.path.dirname(base), exist_ok=True)
    # R062 planned against restored build files, then lost them in the clean clone.
    harness = qa_scope.load(work).get("harness") or ""
    tracked = [p for p in git.git(work, "ls-tree", "-r", "-z", "--name-only", commit).stdout.split("\0") if p]
    if harness:
        restored = git.git(work, "ls-tree", "-r", "-z", "--name-only", harness, "--", *git.HARNESS_PATHS)
        tracked.extend(p for p in restored.stdout.split("\0") if p and not p.startswith(".cc/qa/"))
    # A snapshot already prepared for this very tree and these commands is used as it is: preparing `cse` (a venv,
    # `pip install`, `npm ci`, a build) took 165 seconds on every QA run of the same code. The tree's hash covers
    # every lockfile. It is prepared where it is kept, so what an install records (an editable install's path)
    # points at a place that stays; a failed preparation is never kept.
    tree = git.git(work, "rev-parse", f"{commit}^{{tree}}", check=False).stdout.strip()
    # And the versions of the runtimes that prepared it: a native module is built for one Node. A snapshot prepared
    # under an older Node was reused after Homebrew upgraded it, and every browser and visual test of QA run R241
    # died at start-up (better-sqlite3 built for ABI 137, run under 144).
    key = hashlib.sha256(json.dumps([tree, harness, list(prepare), runtime_versions(prepare, env)]).encode()).hexdigest()[:24]
    home = os.path.join(SNAPSHOTS, key)
    problem = ""
    os.makedirs(SNAPSHOTS, exist_ok=True)
    with open(os.path.join(SNAPSHOTS, f"{key}.lock"), "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)  # two runs of the same code prepare it once
        if not (tree and os.path.isfile(os.path.join(home, READY_MARK))):
            fs.remove_tree(home)
            git.git(work, "clone", "--quiet", "--no-local", work, home)
            git.git(home, "checkout", "--quiet", "--detach", commit)
            if harness:
                from swarm.tasks import _restore_harness_files
                _restore_harness_files(home, work, harness, keep_qa=True)
            fs.remove_tree(os.path.join(home, ".git"))
            for command in prepare:
                try:
                    r = check_execution.execute(check_execution.check_argv(command), cwd=home, env=env, stall_after_s=STALL_AFTER_S)
                except (ValueError, OSError) as e:
                    problem = f"`{command}` could not be run: {e}"
                    break
                if r.exit_code != 0:
                    tail = check_execution.failure_output((r.stdout or "") + (r.stderr or ""), True, TAIL)
                    problem = f"`{command}` " + ("stalled" if r.stalled else f"exited {r.exit_code}") + (f":\n{tail}" if tail else "")
                    break
            if not problem and tree:
                with open(os.path.join(home, READY_MARK), "w", encoding="utf-8") as fh:
                    fh.write(json.dumps({"commit": commit, "prepare": list(prepare), "at": time.time()}))
        else:
            os.utime(os.path.join(home, READY_MARK))  # used: kept for another week
        qa_run.copy_tree(home, base)
        try:
            os.remove(os.path.join(base, READY_MARK))
        except OSError:
            pass
        if problem or not tree:
            fs.remove_tree(home)
    _prune_snapshots()
    # What the snapshot's own files were when the harness built it (after the prepare commands, which may
    # rewrite some): checked before every harness run.
    _write_json(os.path.join(work, BASE_FILE), {"snapshot": key, "commit": commit, "prepare": prepare, "files": _content_digests(base, tracked)})
    return problem


SNAPSHOTS = csf_home.cache("qa/snapshots")
READY_MARK = ".qa-snapshot-ready"
SNAPSHOT_DAYS = 7


def _prune_snapshots() -> None:
    """Snapshots no QA run has used for a week are removed."""
    from common import fs
    cutoff = time.time() - SNAPSHOT_DAYS * 86400
    try:
        names = os.listdir(SNAPSHOTS)
    except OSError:
        return
    for name in names:
        mark = os.path.join(SNAPSHOTS, name, READY_MARK)
        if os.path.isdir(os.path.join(SNAPSHOTS, name)) and os.path.isfile(mark) and os.path.getmtime(mark) < cutoff:
            fs.remove_tree(os.path.join(SNAPSHOTS, name))


def check_base(work: str, env: dict) -> str:
    """Before the harness runs anything: the snapshot is what the harness built. A session can write anywhere
    in the tree, the snapshot included; when a file of it differs it is built again and the difference reported."""
    base = os.path.join(work, qa.BASE)
    made = _mapping(_read_json(os.path.join(work, BASE_FILE), {}))
    files = _mapping(made.get("files"))
    if not files or not os.path.isdir(base):
        return ""
    now = _content_digests(base, list(files))
    changed = sorted(p for p in files if now[p] != files[p])
    if not changed:
        return ""
    problem = build_base(work, str(made.get("commit")), [str(c) for c in _list(made.get("prepare"))], env)
    return ("the snapshot of the code under test had been changed and was built again: " + ", ".join(changed[:8])
            + (f" (the rebuild failed: {problem})" if problem else ""))


read_ledger, earlier_runs = qa_live.read_ledger, qa_live.earlier_runs


def run_ended(work: str) -> list[str]:
    """A QA run is over, however it ended (finished, failed, stopped by a person): nothing it started is left
    running. Its services, which every test shared, stop here; so does anything a cut-off test left."""
    if not (work and os.path.isdir(os.path.join(work, ".cc-cache"))):
        return []
    from common import check_execution
    removed = sweep_copies(work)
    r = check_execution.execute([*qa_live.runner(), "--stop-services"], cwd=work,
                                env=check_execution.inherited_environment({"QA_ROOT": os.path.abspath(work)}))
    try:
        removed += [str(x) for x in _list(_mapping(json.loads(r.stdout or "{}")).get("removed"))]
    except ValueError:
        pass
    return removed


def sweep_copies(work: str) -> list[str]:
    """Nothing of this run's tests is left running or on disk once its testers are done (qa_run.sweep)."""
    from common import check_execution
    r = check_execution.execute([*qa_live.runner(), "--sweep"], cwd=work,
                                env=check_execution.inherited_environment({"QA_ROOT": os.path.abspath(work)}))
    try:
        return [str(x) for x in _list(_mapping(json.loads(r.stdout or "{}")).get("removed"))]
    except ValueError:
        return []


def run_test(work: str, command: str, *, label: str, env: dict, seconds: int = 0, shared: bool = False,
             stop_if=None) -> dict:
    """One harness run of one test, through the same runner a tester uses (common/qa_live.py). ``stop_if``: the
    qa_test_run task's watch, so a run whose task was ended stops (swarm/qa_runs.py)."""
    return qa_live.run_test(work, command, label=label, env=env, seconds=seconds, shared=shared, stop_if=stop_if)


def _keep(src: str, dst: str) -> list[str]:
    """Move what a run left (evidence, new baselines) to where the round's commit picks it up."""
    if not os.path.isdir(src):
        return []
    os.makedirs(dst, exist_ok=True)
    kept = []
    for base, _dirs, files in os.walk(src):
        for name in files:
            rel = os.path.relpath(os.path.join(base, name), src)
            target = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(os.path.join(base, name), target)
            kept.append(rel)
    return sorted(kept)


def update_gaps(work: str, outs: list[str]) -> list[str]:
    """The code no test has run yet, after the runs whose leavings are in ``outs``: the coverage each app wrote
    as it was stopped (the kit asks a Node app for it; other stacks write none, and there is then no map)."""
    base = os.path.join(work, qa.BASE)

    def rel_of(url: str) -> str:
        marker = "/.cc-cache/qa-runs/"
        if not url.startswith("file://") or marker not in url:
            return ""
        rel = url.split(marker, 1)[1].split("/", 1)[-1]
        return "" if rel.startswith((".cc/", ".cc-cache/")) or "node_modules/" in rel else rel

    def read_source(rel: str) -> str:
        return _read_text(os.path.join(base, rel))

    runs = []
    for out in outs:
        folder = os.path.join(out, "coverage")
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            report = _read_json(os.path.join(folder, name), None)
            if report:
                runs.append(qa.uncovered_lines(report, rel_of, read_source))
    state = qa.merge_uncovered(_mapping(_read_json(os.path.join(work, COVERAGE_FILE), {})), runs)
    _write_json(os.path.join(work, COVERAGE_FILE), state)
    scope = qa_scope.load(work)
    if scope.get("mode") == "changes":
        state = {path: state[path] for path in scope["files"] if path in state}
    gaps = qa.coverage_gaps(state, read_source)
    _write_json(os.path.join(work, GAPS_FILE), gaps)
    return gaps


def _signal_lines(test_id: str, signals: list[dict]) -> list[str]:
    """What the kit saw around a test, one line each, when it is worth a person's or the lead's attention."""
    out = []
    for s in signals:
        for text in _list(s.get("notes")):
            out.append(f"{test_id}: {text}")
    return out


# ─────────────────────────────── item prep ────────────────────────────────────
def item_prep(charter: dict, work: str, *, review_top: int) -> dict:
    """What ``swarm_item_prep`` hands a QA charter's tester and challenger (``qa.prep``), with the guide built
    from this tree: the kept tests' results, the code no test has run, the target."""
    app = _mapping(_read_json(os.path.join(work, qa.APP_FILE), {})) if work else {}
    kept = _mapping(_read_json(os.path.join(work, KEPT_FILE), {})) if work else {}
    gaps = _list(_read_json(os.path.join(work, GAPS_FILE), [])) if work else []
    scope_note = qa_scope.guide(qa_scope.load(work)) if work else ""
    inputs = _mapping(_read_json(os.path.join(work, ".cc-cache", "qa-inputs.json"), {})) if work else {}
    scope_note += ("\nPrepared once by the harness. Inside qa-run the working directory is the prepared root. "
                   "Use the existing executable directly. Do not rebuild or search the machine. "
                   + json.dumps({k: inputs.get(k) for k in ("kind", "executables", "runner", "kit")})
                   + "\nLaunch settings: " + json.dumps({k: app.get(k) for k in ("start", "url", "ports", "exclusive")}))
    return {**qa.prep(charter, review_top=review_top),
            "itemGuide": qa.item_guide(charter, kept_results=str(kept.get("text") or ""), gaps=gaps,
                                       target_url=str(app.get("targetUrl") or "")) + "\n" + scope_note
                         + ('\nRun tests only in the requested suites: ' + ', '.join(app['requestedSuites']) + '.' if app.get('requestedSuites') is not None else ''),
            "reviewFocus": qa.challenge_focus(charter) + "\n" + scope_note}


# ─────────────────────────────── qa_prepare ───────────────────────────────────
def _ask_for_wrk(task, run: str, work: str, repo_path: str, wait_s: float, *, fallback: str) -> str:
    """The plan names wrk and this host has none. wrk needs a system build, which only a person does: an
    approver is asked, and the run waits (docs/PERMISSIONS.md). Granted and installed: wrk is used. Denied, or
    still missing: the load tests use what the harness has. Returns the note for the report."""
    import shutil as _shutil
    from common import qa_tools
    from common.progress import ProgressReporter
    from swarm import approval
    reporter = ProgressReporter(task, heartbeat_s=15.0).start()
    try:
        decision = approval.ask_and_wait(run, qa_tools.wrk_request(), workdir=work, repo=approval.repo_key(None, repo_path),
                                         by="harness:qa-tools", reporter=reporter, wait_s=wait_s,
                                         progress="waiting for an approver: the plan names wrk, which this host does not have")
    finally:
        reporter.stop()
    if decision.get("decision") == "grant" and _shutil.which("wrk"):
        return "the plan named wrk: an approver had it installed, and the load tests use it"
    why = ("an approver granted the request, and wrk is still not on this host" if decision.get("decision") == "grant"
           else "an approver denied installing it" if decision.get("decision") == "deny" else "nobody decided the request")
    return f"the plan named wrk, which is not installed on this host ({why}): the load tests use {fallback or 'no load tool'}"


def _allow_target(run: str, work: str, repo_path: str, target: str) -> None:
    """The deployed target's host, allowed for this run's sessions: whoever started the run named it. Any
    other host still goes to an approver."""
    from urllib.parse import urlparse
    from common import permissions
    from swarm import approval
    host = (urlparse(target).hostname or "").lower()
    if not host or host in ("localhost", "127.0.0.1", "::1"):
        return
    request = {"kind": "network", "target": host, "why": "the deployed target this QA run was started against"}
    waiting = permissions.submit(run, 0, [request], workdir=work, repo_key=approval.repo_key(None, repo_path),
                                 by="harness:qa-target")["pending"]
    for req in waiting:
        permissions.decide(run, req["id"], "grant", by="harness:qa-target",
                           note="named as the target by whoever started this QA run")


PROBE = """const qa = await import(process.env.QA_KIT);
await qa.main(() => qa.withApp(async (app) => { console.log('the app answers at ' + app.url); }));
"""


def _start_shared_now(work: str, env: dict) -> str:
    """Start the run's shared instance here, as the harness, before the testers work; "" or why it did not start."""
    from common import check_execution
    app = _mapping(_read_json(os.path.join(work, qa.APP_FILE), {}))
    if not (str(app.get("start") or "").strip() and str(app.get("url") or "").strip()) or app.get("targetUrl"):
        return ""
    r = check_execution.execute([*qa_live.runner(), "--start-shared"], cwd=work,
                                env={**env, "QA_ROOT": os.path.abspath(work), "QA_RUN_BY": "harness"}, stall_after_s=qa_live.STALL_AFTER_S, reap_escaped=False)
    return "" if r.exit_code == 0 else ("the shared instance did not start before the testers: "
                                        + ((r.stdout or "") + (r.stderr or "")).strip()[-400:])


def probe_app(work: str, env: dict, app: dict) -> tuple[str, str]:
    """``(what testers are told, why nothing can be tested)``. Before any tester starts, the harness starts the app
    itself, both ways a test can have it: the run's shared instance, and an instance of a test's own. A start
    recipe that does not work is found here, once, in a minute; six testers each found it for themselves, at a
    session each, and the run reported nothing (QA run R007)."""
    if not str(app.get("start") or "").strip():
        return "", ""
    script = os.path.join(work, ".cc-cache", "qa-probe.mjs")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(PROBE)

    def said(r: dict) -> str:
        lines = [x for x in r["output"].strip().splitlines() if x.startswith(("NOT RUN:", "qa-run:", "FAILED:"))]
        return (lines or r["output"].strip().splitlines() or ["no output"])[-1][:500]
    shared = run_test(work, f"node {script}", label="probe-shared", env=env, shared=True)
    if app.get("exclusive"):
        # The lead said only one instance can run at a time: tried, not taken on trust. Two instances of their own
        # started side by side and both answering means tests run side by side. A one-file Node server that keeps
        # its state in its own folder was marked one-at-a-time, and every test queued behind the others (QA run
        # R109).
        app_path = os.path.join(work, qa.APP_FILE)
        _write_json(app_path, {**app, "exclusive": False})
        with ThreadPoolExecutor(max_workers=2) as pool:
            pair = list(pool.map(lambda n: run_test(work, f"node {script}", label=f"probe-pair-{n}", env=env), (0, 1)))
        if all(r["exitCode"] == 0 for r in pair):
            app["exclusive"] = False
            own = pair[0]
        else:
            _write_json(app_path, app)
            own = run_test(work, f"node {script}", label="probe-own", env=env)
    else:
        own = run_test(work, f"node {script}", label="probe-own", env=env)
    shared_ok, own_ok = shared["exitCode"] == 0, own["exitCode"] == 0
    if not shared_ok and not own_ok:
        return "", f"the app did not start when the harness tried it before any tester did: {said(own)}"
    text = ["HOW TO RUN A TEST HERE (the harness tried both before you started):"]
    text.append(f"- `qa-run --shared -- <command>`: the shared instance is up and answered in {shared['seconds']:.0f} s. "
                "Use it for every test that only reads and navigates." if shared_ok else
                f"- `--shared` does not work here ({said(shared)}): every test starts an instance of its own.")
    text.append(f"- `qa-run -- <command>`: an instance of the test's own started and stopped in {own['seconds']:.0f} s"
                + (", ONE test at a time across the team" if app.get("exclusive") else "") + "." if own_ok else
                f"- an instance of a test's own does NOT start here ({said(own)}): use `--shared` for every test, and "
                "report as not run what cannot be tested that way.")
    return "\n".join(text), ""


def _spec_brief(work: str, plan: dict) -> str:
    lines = ["WHERE THIS CODE STATES WHAT IT MUST DO (a test names the requirement it checks and its source):"]
    for e in _list(plan.get("expectations"))[:60]:
        e = _mapping(e)
        lines.append(f"- [{e.get('source')}] {e.get('text')} ({e.get('where')})")
    if len(lines) == 1:
        lines.append("- (the lead found nothing stated: see the request)")
    lines.append(f"The full list is in `{qa.EXPECT_FILE}`; the risk map in `{qa.RISK_FILE}`; how the app is "
                 f"prepared and started in `{qa.APP_FILE}`.")
    return "\n".join(lines)


def _expectations_md(plan: dict) -> str:
    out = ["# What this code is expected to do", "",
           "Written by the QA lead from the code's own sources. A line marked `inferred` is stated nowhere: the",
           "lead inferred it, and a finding against it says so.", ""]
    for e in _list(plan.get("expectations")):
        e = _mapping(e)
        out.append(f"- **{e.get('source')}** ({e.get('where')}): {e.get('text')}")
    return "\n".join(out) + "\n"


def _screen_charters(work: str, env: dict, suites: list[str]) -> list[dict]:
    """Each page that does not match its product screen, as a visual charter with the exact differences, decided by
    code: the build's own `screens-render` check saves each page's contract (common/screen_contract.mjs) and
    common/screen_match.py compares it with the screen's. QA's visual tests once compared screens with their own first
    screenshot, and no step held the app to the product's mocks (UI template RCA, 2026-11-30)."""
    if "visual" not in suites:
        return []
    from common import browser_service, check_execution, round_rules
    from swarm import spec as spec_mod, tasks as swarm_tasks
    render = next((c for c in spec_mod.read_checks(work) if str(c.get("id")) == swarm_tasks.SCREENS_CHECK), None)
    if not render or not os.path.isfile(os.path.join(work, swarm_tasks.SCREENS_FILE)):
        return []
    run_env = {**env, **browser_service.ensure()}
    check_execution.execute(check_execution.check_argv(str(render.get("command"))), cwd=work, env=run_env, stall_after_s=300)
    red = [r for r in swarm_tasks.screen_results(work) if r.get("exitCode") != 0]
    groups: dict[str, list[dict]] = {}
    for r in red:
        groups.setdefault(round_rules.group_of(r), []).append(r)
    out = []
    for g, rs in groups.items():
        route = g[len(round_rules.SCREEN_PREFIX):]
        raw = {"id": f"screen-{qa._slug(route.strip('/') or rs[0]['id'])}", "risk": "high", "suites": ["visual"],
               "techniques": ["scenario"], "title": f"The page at {route} does not match its product screen",
               "brief": ("The harness compared this page with its product screen, component by component. Turn each "
                         "difference into a visual test that fails while it stands:\n\n"
                         + "\n\n".join(str(r.get("output") or "") for r in rs))}
        item = qa.stamp(raw, origin="screens")
        item["kind"] = qa.kind_of(item)
        out.append(item)
    return out


def code_tree(work: str) -> str:
    return git.code_tree(work)


PLAN_KEY_FILE = os.path.join(".cc-cache", "qa-plan-key")


def _read_text_file(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def plan_key(work: str, *, request, inputs) -> str:
    """What decides a QA plan (the plan step's own inputs, common/memo.py): the code under test, the request, the
    suites, the target and the team's width. The learnings digest is not one: a plan made before a lesson still fits
    the same code and the same ask."""
    from common import memo
    code = code_tree(work)
    inputs = _mapping(inputs)
    # The plan's own schema too: a plan made before a field existed (services.ports) is not this plan.
    scope = qa_scope.load(work)
    from common import experience
    # A plan that expanded a narrow request can survive a corrected planning template in the memo.
    from common import templating
    template = templating.read_repo_template(work, "qa_plan") or templating.bundled_default("qa_plan")
    schema_key = memo.key("qa-evidence-v1", template, _read_json(os.path.join(work, qa.REGISTRY), []), qa.PLAN_SCHEMA, scope.get("harness"), experience.history_text(work),
                          experience.requirements(work, "qa_plan"))
    if scope.get("mode") == "changes":
        schema_key = memo.key(schema_key, scope["base"], scope["end"], scope["files"])
    return memo.key("qa-plan", code, str(request or "").strip(), str(inputs.get("suites") or ""),
                    str(inputs.get("target") or "").strip(), str(inputs.get("maxWidth") or ""),
                    schema_key) if code else ""


def reusable_plan(work: str, *, request, inputs) -> dict:
    """The QA plan an earlier run on this host made for exactly these inputs, or {}."""
    from common import memo
    return _mapping(memo.get("qa-plan", plan_key(work, request=request, inputs=inputs)))


def _attempt(work, test, app):
    command = qa.inner_command(test.get("command"))
    try:
        return qa_run.execution_key(work, check_execution.check_argv(command),
                                    qa.is_shared(test, app) and not app.get("targetUrl"))[0]
    except ValueError:
        return ""


def _prior(work):
    """A script path alone says nothing about the selector, helpers, environment or outcome."""
    from swarm.tasks import _measured_tree
    code = code_tree(work)
    entries = {}
    for row in _measured_tree(f"code-{code}") if code else []:
        key = row.get("attempt")
        if key and row.get("workerReceipt") == 1 and (row.get("outcome"), row.get("exitCode")) in (("PASS", 0), ("ASSERTION_FAILED", 1)):
            entries[key] = {**row, "own": True, "out": "", "seconds": 0, "reused": True,
                            "why": f"same QA inputs and receipt {key[:12]}"}
    return entries


def _remember(work, rows):
    from swarm.tasks import _record_on_tree
    code = code_tree(work)
    cache = [{**{k: r.get(k) for k in ("attempt", "purpose", "outcome", "kind", "sha", "exitCode", "seconds")},
              "workerReceipt": 1, "id": "qa:" + r["attempt"], "command": command, "output": str(output or "")[-1500:],
              "stalled": False, "ranOn": f"code-{code}"}
             for command, r, output in rows if r.get("attempt") and r.get("purpose") == "primary"
             and r.get("outcome") in ("PASS", "ASSERTION_FAILED") and not r.get("reused")]
    if code and cache:
        _record_on_tree(f"code-{code}", cache)


def kept_key(run: str, workflow_id: str) -> str:
    """The name of a QA run's kept-test runs (their plan and results, qa_runs.STATE_DIR)."""
    return f"{run or workflow_id or 'qa'}-kept"


def _kept_line(test: dict, r: dict | None, reused: str = "") -> str:
    head = f"- {test.get('id')} ({test.get('suite')}; `{test.get('command')}`): "
    if reused:
        return head + f"passes ({reused}; not run again)"
    red = r["exitCode"] not in (0, None)
    if r.get("outcome") and not qa._ran([r]):
        return head + "unresolved: " + str(r.get("output") or r.get("outcome"))[-400:]
    if r.get("intermittent"):
        return (head + "INTERMITTENT: failed once, passed when run again alone; its failure:\n  "
                + check_execution.failure_output(str(r.get("firstFailure") or ""), True, 400).strip())
    return (head + ("STALLED" if r.get("stalled") else "FAILS" if red else "passes")
            + (f"\n  {check_execution.failure_output(str(r.get('output') or ''), True, 400).strip()}" if red else ""))


def plan_kept(work: str, *, key: str, exclusive: bool = False, suites=None) -> dict:
    """The runs of the tests kept from earlier QA runs, once each before anyone writes a new one, as a dynamic fork of
    ``qa_test_run`` tasks (swarm/qa_runs.py): side by side, each in its own copy, as the measurement runs them; one
    chain, in order, where the app is exclusive or deployed. They ran in a thread pool inside ``qa_prepare``: run
    R239 ran its 157 one after another for 22 minutes while its page read "preparing", and once they went side by
    side the server still showed one step and nobody could see or retry a test. A retried step answers with its plan."""
    prior = qa_runs.read_state(work, key)
    if prior.get("fork"):
        return _mapping(prior["fork"])
    qa_runs.prune(work)
    registry = [(n, _mapping(t)) for n, t in enumerate(_list(_read_json(os.path.join(work, qa.REGISTRY), [])))]
    scope = qa_scope.load(work)
    if scope.get("mode") == "changes":
        changed = set(scope["files"])
        registry = [(n, t) for n, t in registry if changed.intersection(t.get("coversFiles", []))]
    todo = [(n, t) for n, t in registry if qa.in_scope(t, suites)]
    invalid = {n for n, t in todo if qa.script_problem(t, str(t.get("item") or ""), work)}
    app = _mapping(_read_json(os.path.join(work, qa.APP_FILE), {}))
    prior = {} if app.get("targetUrl") else _prior(work)
    matches = {n: prior.get(_attempt(work, t, app), {}) for n, t in todo if n not in invalid}
    reused = {n: r["why"] for n, r in matches.items() if r.get("outcome") == "PASS"}
    kept_failing = {n: r for n, r in matches.items() if r.get("outcome") == "ASSERTION_FAILED"}
    jobs = [{"key": f"k{n}", "n": n, "id": str(t.get("id") or f"kept-{n}"), "label": f"kept-{n}",
             "command": str(t.get("command")), "shared": qa.is_shared(t, app)}
            for n, t in todo if n not in invalid and n not in reused and n not in kept_failing]
    side, chained = qa_runs.split(jobs, one_at_a_time=exclusive)
    tasks, inputs = qa_runs.fork(work, key, side, chained, prefix="kept")
    out = {"keptRun": key, "count": len(todo), "runs": len(jobs), "reused": len(reused) + len(kept_failing),
           "keptTasks": tasks, "keptInputs": inputs}
    qa_runs.write_state(work, key, {"todo": [[n, t] for n, t in todo], "reused": [[n, why] for n, why in reused.items()],
                                    "keptFailing": [[n, f] for n, f in kept_failing.items()],
                                    "jobs": jobs, "fork": out})
    return out


def kept_again(work: str, key: str) -> dict:
    """After the kept runs: a kept test that passed when it was last run (or whose status was not recorded) and fails
    now runs once more, alone, and that run is its answer. A pass there is INTERMITTENT, reported as such and not as a
    failing test: the build does the same for its checks, where one failure under load cost run R085 a round (QA
    RCA, M3). The runs again are one chain after every other kept run: alone means beside nothing."""
    state = qa_runs.read_state(work, key)
    if not state:
        return {"againTasks": [], "againInputs": {}, "summary": "no kept test ran"}
    if state.get("againFork"):
        return _mapping(state["againFork"])
    tests = {int(n): _mapping(t) for n, t in _list(state.get("todo"))}
    again = []
    for job in _list(state.get("jobs")):
        r = qa_runs.read_result(work, key, str(job["key"]))
        if (r and r.get("outcome") == "ASSERTION_FAILED" and not r.get("stalled")
                and str(tests.get(int(job["n"]), {}).get("status") or "passed") == "passed"):
            again.append({**job, "key": f"{job['key']}a", "label": f"kept-{job['n']}-again", "again": True})
    tasks, inputs = qa_runs.fork(work, key, [], again, prefix="kept_again")
    out = {"againTasks": tasks, "againInputs": inputs,
           "summary": f"{len(again)} kept test(s) that passed before and fail now run again, alone"}
    qa_runs.write_state(work, key, {**state, "again": again, "againFork": out})
    return out


def fold_kept(work: str, key: str, *, run: str = "") -> dict:
    """The kept tests' results in the registry's order, for the testers' guide (``KEPT_FILE``) and the plan's record;
    their passes recorded for the code under test. A retried step answers as it did."""
    state = qa_runs.read_state(work, key)
    if not state:
        return {"count": 0, "failed": 0, "text": ""}
    if state.get("final"):
        return _mapping(state["final"])
    results: dict[int, dict] = {}
    for job in _list(state.get("jobs")):
        r = qa_runs.read_result(work, key, str(job["key"]))
        if r is not None:
            results[int(job["n"])] = r
    for job in _list(state.get("again")):
        r = qa_runs.read_result(work, key, str(job["key"]))
        n = int(job["n"])
        if n not in results:
            continue
        r = r or qa_runs.not_run("Confirmation did not finish")
        r = {**r, "primary": results[n]}
        if r.get("outcome") == "PASS":
            r = {**r, "intermittent": True, "firstFailure": results[n].get("output"), 'failureOut': results[n].get('out')}
        results[n] = r
    todo = [(int(n), _mapping(t)) for n, t in _list(state.get("todo"))]
    reused = {int(n): str(why) for n, why in _list(state.get("reused"))}
    kept_failing = {int(n): _mapping(f) for n, f in _list(state.get("keptFailing"))}
    app = _mapping(_read_json(os.path.join(work, qa.APP_FILE), {}))
    if not app.get("targetUrl"):
        _remember(work, [(t.get("command"), results[n], results[n].get("output")) for n, t in todo
                         if n in results and not results[n].get("primary")])
    decisions = []
    lines, failed, evidence = [], 0, []
    for n, test in todo:
        row = results.get(n) or kept_failing.get(n)
        if n in reused:
            row = {"exitCode": 0, "outcome": "PASS", "kind": "pass", "reused": True, "attempt": _attempt(work, test, app)}
        row = row or qa_runs.not_run("Missing kept result")
        observations = [r for r in (row.get("primary"), row) if r]
        decisions.append({**test, "runs": [{k: r.get(k) for k in ("exitCode", "outcome", "kind", "attempt", "purpose", "stalled", "reused")}
                                           for r in observations],
                          "status": qa.classify({}, observations), "runsText": qa.runs_text(observations),
                          "output": str(row.get("firstFailure") or row.get("output") or "")[-1200:]})
        if n in reused:
            lines.append(_kept_line(test, None, reused[n]))
            continue
        if n in kept_failing:
            failed += 1
            lines.append(_kept_line(test, {"exitCode": 1, "output": kept_failing[n].get("output")})
                         + f"\n  ({kept_failing[n].get('why')}; not run again)")
            continue
        r = results.get(n)
        if r is None:
            lines.append(f"- {test.get('id')} missing kept evidence")
            continue
        failed += 1 if r["exitCode"] not in (0, None) else 0
        source = r.get('failureOut') or (r.get('out') if r['exitCode'] not in (0,None) else None)
        if source:
            label = qa._slug(f"kept-{n}-{test.get('id')}", 60)
            shot = os.path.join(source, 'evidence', 'browser-failure.png')
            if os.path.isfile(shot) and not os.path.islink(shot):
                dest = os.path.join(work, PENDING_EVIDENCE, label)
                os.makedirs(dest, exist_ok=True)
                shutil.copyfile(shot, os.path.join(dest, 'browser-failure.png'))
                evidence.append(f'{qa.EVIDENCE}/{label}/browser-failure.png')
        lines.append(_kept_line(test, r))
    kept = {"results": decisions, "count": len(lines), "failed": failed, "text": "\n".join(lines)}
    if evidence:
        kept['evidence'] = evidence
    _write_json(os.path.join(work, KEPT_FILE), kept)
    if run:
        # The plan's record with the kept tests' failures, known only now (the console's plan and qa_round read the last).
        from common import blackboard as bb
        plans = _facts(run, PLAN_KIND)
        if plans:
            bb.post_fact(run, "harness", PLAN_KIND, {**plans[-1], "kept": {"count": kept["count"], "failed": failed}})
    qa_runs.write_state(work, key, {**state, "final": kept})
    return kept


@worker_task(task_definition_name="qa_prepare")
def qa_prepare(task):
    """Turn the lead's plan into the run: suites, app, risk map, snapshot, kept tests, round one's charters."""
    i = task.input_data or {}
    from common.progress import ProgressReporter
    watch = ProgressReporter(task, heartbeat_s=15.0).start()

    # How long each stage took, in the step's output: QA preparation was made fast for its kept tests only, and its
    # other stages (tools, snapshot, app start) were never measured (QA RCA, M5).
    stages: dict[str, float] = {}
    clock = {"stage": "", "since": time.monotonic()}

    def say(stage: str, **more) -> None:
        # Each stage on the run's page and the server's: this step ran for 22 minutes in run R239 saying nothing.
        if stage != clock["stage"]:
            if clock["stage"]:
                stages[clock["stage"]] = round(stages.get(clock["stage"], 0.0) + time.monotonic() - clock["since"], 1)
            clock.update(stage=stage, since=time.monotonic())
        watch.update({"status": "IN_PROGRESS", "progress": {"stage": stage, **more}})
    try:
        from common import blackboard as bb, qa_tools
        work, run = str(i["workdir"]), str(i.get("runId") or "")
        # The plan: this run's lead's, or an earlier run's plan for the same code and the same ask, reused without a
        # model session (swarm_setup ``qaPlan``, common/memo.py): every QA run re-planned, even on unchanged code.
        plan = _structured(i.get("plan")) or _mapping(i.get("reusedPlan"))
        key = plan_key(work, request=i.get("request"), inputs=i.get("planInputs"))
        from common import memo
        original_plan = plan
        os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
        with open(os.path.join(work, PLAN_KEY_FILE), "w", encoding="utf-8") as fh:
            fh.write(key)  # the measurement forgets a plan nothing could run under (qa_measure)
        scope = qa_scope.load(work)
        scoped = scope.get("mode") == "changes"
        plan = qa_scope.restrict(plan, scope)
        target = str(i.get("targetUrl") or "").strip()
        app = _mapping(plan.get("app"))
        original_commands = [str(c) for c in _list(app.get("prepare"))]
        launch_problem = ""
        if not target and app.get("kind") != "source" and app.get("start"):
            from common import csf_port
            try:
                app = csf_port.normalize(app, work)
                original_plan = {**original_plan, "app": app}
            except ValueError as exc:
                # Retrying prepare with immutable plan inputs cannot fix an
                # ambiguous endpoint. Report it like other startup failures.
                launch_problem = f"Invalid launch plan: {exc}"
        if not target and original_commands:
            app = {**app, "prepare": _prepare_commands(work, original_commands)}
        if app.get("kind") == "source" and not target:
            # A source charter tests the committed files. A previous QA may have left a server recipe (R258).
            app = {**app, "prepare": [], "start": "", "stop": "", "url": "", "ports": [],
                   "services": {}, "exclusive": False, "coverage": "none"}
        from common import stacks
        packs = stacks.chosen(work) or stacks.detect(work)
        suites, not_run = qa.choose_suites(i.get("suites"), plan, target_url=target, packs=packs)
        if scoped and not scope["files"]:
            suites, not_run = [], []
        elif scoped and not suites:
            not_run.append({"suite": "changeset", "blocked": True, "why": "No applicable checks were planned for the changed files."})
        perf = _mapping(plan.get("performance"))
        _write_json(os.path.join(work, qa.APP_FILE), {**app, "targetUrl": target, "performance": perf,
                    'requestedSuites': suites if qa.asked_suites(i.get('suites')) is not None else None})
        _write_json(os.path.join(work, qa.RISK_FILE), {"risks": _list(plan.get("risks"))})
        with open(os.path.join(work, qa.EXPECT_FILE), "w", encoding="utf-8") as fh:
            fh.write(_expectations_md(plan))
        install_runner(work)
        notes: list[str] = [n for n in [uncommitted(work, str(i.get("repoPath") or ""))] if n]
        if app.get("kind") != "source" and app.get("prepare") != original_commands and original_commands:
            notes.append("The workspace build excludes the Python extension built by Maturin.")
        say("tools", suites=suites)
        # Each suite's tools, installed by the harness into its own cache; a suite whose tool cannot be had is
        # reported not run, with the reason.
        tools = qa_tools.ensure(suites, perf_tool=str(perf.get("tool") or "auto"), run=run, workdir=work,
                                repo_path=str(i.get("repoPath") or ""))
        for suite, why in tools["blocked"].items():
            suites = [s for s in suites if s != suite]
            not_run.append({"suite": suite, "why": why, "blocked": True})
        notes += tools["notes"]
        if tools.get("ask") == "wrk" and run:
            notes.append(_ask_for_wrk(task, run, work, str(i.get("repoPath") or ""), float(i.get("waitMinutes") or 0) * 60,
                                      fallback=str(tools.get("loadTool") or "")))
        if target and run:
            _allow_target(run, work, str(i.get("repoPath") or ""), target)
        env = _env(work)
        how = ""
        fallback = False
        if not target and suites:
            say("snapshot")
            commit = str(i.get("base") or git.head(work))
            commands = [str(c) for c in _list(app.get("prepare"))]
            if run:
                try:
                    capabilities.require_repositories(run, work, commands=commands, repo=i.get("repoPath"))
                except capabilities.RepositoryPermission as exc:
                    if exc.pending:
                        raise
                    not_run.extend({"suite": s, "why": str(exc), "blocked": True} for s in suites)
                    suites = []
            problem = build_base(work, commit, commands, env) if suites else ""
            if problem and "functional" in suites and app.get("prepare"):
                # R045 lost every charter to one failed linker. Discard partial outputs.
                why = f"Shared preparation failed: {problem}"
                problem = build_base(work, commit, [], env)
                if not problem:
                    fallback = True
                    not_run += [{"suite": s, "why": why, "blocked": True} for s in [*suites, "preparation"]
                                if s != "functional"]
                    suites = ["functional"]
                    notes.append(why)
                    how = ("Shared preparation failed. Use the clean source snapshot for independent functional "
                           "checks. Exercise real consumers with package-local builds. Report unavailable dependencies "
                           "as blocked, never as product failures.\n" + why)
                    app = {**app, "kind": "source", "prepare": [], "start": "", "stop": "", "ports": [],
                           "url": "", "services": {}, "exclusive": False, "coverage": "none"}
                    _write_json(os.path.join(work, qa.APP_FILE), {**app, "targetUrl": "", "performance": perf,
                                "requestedSuites": suites})
            if suites and not problem and not _mapping(_mapping(_read_json(os.path.join(work, BASE_FILE), {})).get("files")):
                # Run R256 planned and worked ten charters against a commit that held no file at all.
                problem = "the commit under test holds no file: there is no code to test"
            if problem:
                not_run += [{"suite": s, "why": f"the app could not be prepared: {problem}", "blocked": True} for s in suites]
                suites = []
        if suites and not target and not fallback:
            install_runner(work)
            say("app")
            how, problem = ("", launch_problem) if launch_problem else probe_app(work, env, app)
            if not problem:
                # The shared instance is up before any tester asks for it: a tester's first `qa-run --shared` used to
                # start it, cold, and waited minutes for a build (QA run R089). Not fatal: a test that needs it asks
                # again, and the runner says why it waits.
                share = _start_shared_now(work, env)
                if share:
                    notes.append(share)
            if problem:
                # The suites that need the app running cannot run; the functional suite still can, in-process (its
                # modules imported and called). Blocking it too ended QA run R117 with "no suite" and nothing
                # tested, after its lead had planned functional checks that need no server.
                kept_suites = [s for s in suites if s == "functional"]
                not_run += [{"suite": s, "why": problem, "blocked": True} for s in suites if s not in kept_suites]
                suites = kept_suites
                notes.append(problem)
                how = (f"THE APP DID NOT START when the harness tried it: {problem}\nA test that needs it running cannot "
                       "pass here. Test the code in-process (import its modules and call them), and when you find how "
                       "it really starts, say so on the board (`board lesson`).") if suites else ""
        if launch_problem or any(n.get("blocked") for n in not_run):
            memo.forget("qa-plan", key)
        elif _structured(i.get("plan")):
            memo.put("qa-plan", key, original_plan, source=run)
        # Seal the inputs before the kept fork. All consumers use this manifest, including agents.
        from pathlib import Path
        inherited = Path(work, ".cc-cache", "qa-inherited.json")
        if not inherited.exists():
            _write_json(str(inherited), {path.parent.name: qa.read_manifest(work, path.parent.name)
                                         for path in Path(work, qa.TESTS).glob("*/" + qa.MANIFEST)})
        base = Path(work, qa.BASE)
        binaries = [str(path.relative_to(base)) for mode in ("release", "debug")
                    for path in sorted((base / "target" / mode).glob("*"))
                    if path.is_file() and os.access(path, os.X_OK)]
        kit = Path(qa_tools.KIT)
        inputs = {"cwd": ".", "runner": RUNNER_REL, "kit": "QA_KIT", "kind": app.get("kind"),
                  "adapter": hashlib.sha256(kit.read_bytes()).hexdigest() if kit.is_file() else "",
                  "executables": binaries, "platform": sys.platform, "targetGeneration": run if target else "",
                  "baselineMode": i.get("baselines") or "", "baselines": {
                      str(f.relative_to(work)): hashlib.sha256(f.read_bytes()).hexdigest()
                      for f in sorted(Path(work, qa.BASELINES).rglob("*")) if f.is_file() and not f.is_symlink()}}
        _write_json(os.path.join(work, ".cc-cache", "qa-inputs.json"), inputs)
        _write_json(os.path.join(work, ".cc-cache", "qa-request.json"), {"request": str(i.get("request") or "")})
        with open(os.path.join(work, HEAD_FILE), "w", encoding="utf-8") as fh:
            fh.write(git.head(work))
        # The kept tests are planned here and run as tasks of their own after this step (qa_runs: kept, kept_again,
        # kept); how many there are is known now, what they found once ``qa_kept`` folds them.
        kept = {"count": 0, "failed": 0, "text": "", "runs": 0, "reused": 0, "keptRun": "", "keptTasks": [], "keptInputs": {}}
        if suites and not fallback and os.path.isfile(os.path.join(work, qa.REGISTRY)):
            say("kept")
            kept.update(plan_kept(work, key=kept_key(run, str(getattr(task, "workflow_instance_id", "") or "")),
                                  exclusive=bool(target or app.get("exclusive")), suites=suites if qa.asked_suites(i.get('suites')) is not None else None))
        say("charters")
        _write_json(os.path.join(work, KEPT_FILE), {"count": kept["count"], "failed": 0, "text": ""})
        _write_json(os.path.join(work, GAPS_FILE), [])
        items = qa.charters(plan, suites, target_url=target, kept=kept["count"], restrict=fallback or qa.asked_suites(i.get('suites')) is not None)
        if scoped:
            items = qa_scope.scoped_charters(items, scope)
        if not target and not scoped:
            say("screens")
            items += [c for c in _screen_charters(work, env, suites) if c["id"] not in {x["id"] for x in items}]
        later = []
        # Preserve the charter for a targeted correction. Only previously missing IDs can be re-assigned.
        _write_json(os.path.join(work, ".cc-cache", "qa-charters.json"), items)
        if scope:
            notes.insert(0, scope["label"])
        record = {"scope": scope.get("label", ""), "suitesRun": suites, "suitesNotRun": not_run, "risks": _list(plan.get("risks")), "app": app,
                  "target": target, "performance": perf, "summary": str(plan.get("summary") or ""),
                  "kept": {"count": kept["count"], "failed": 0}, "notes": notes,
                  "charters": [{"id": c["id"], "title": c["title"], "risk": c["risk"], "from": c["from"], "risks": c["risks"], "requiredChecks": c.get("requiredChecks", [])} for c in items],
                  "deferred": later}
        if run:
            bb.post_fact(run, "harness", PLAN_KIND, record)
        return ok(task, {"items": items, "suites": suites, "notRun": not_run,
                         "specBrief": qa_scope.guide(scope) + "\n" + _spec_brief(work, plan) + ("\n\n" + how if how else ""),
                         "kept": kept["count"], "hasWork": "true" if items else "false", "notes": notes,
                         "roundCeiling": i.get("ceilingUsd") or 0, "deferred": [c["id"] for c in later],
                         "schemas": {"evaluate": qa.EVALUATE_SCHEMA}, "stageSeconds": stages,
                         "keptRun": kept["keptRun"], "keptTasks": kept["keptTasks"], "keptInputs": kept["keptInputs"],
                         "keptRuns": kept["runs"], "keptReused": kept["reused"]},
                  [f"[qa_prepare] suites: {', '.join(suites) or 'none'}; not run: "
                   + (", ".join(f"{n['suite']} ({n['why'][:80]})" for n in not_run) or "none")
                   + f"; {len(items)} charter(s); {kept['count']} kept test(s): {kept['runs']} run as tasks of their own "
                   + f"next, {kept['reused']} passed on this code already; "
                   + "stages: " + ", ".join(f"{k} {v:.0f} s" for k, v in stages.items())])
    except capabilities.RepositoryPermission as exc:
        return wait(task, 10, {"progress": str(exc), "reason": str(exc)}, [str(exc)])
    except Exception as e:  # noqa: BLE001
        return fail(task, "qa_prepare", e)
    finally:
        watch.stop()  # the heartbeat lasts as long as the step: tools, the snapshot and the app probe take minutes


@worker_task(task_definition_name="qa_kept_again")
def qa_kept_again(task):
    """After the kept tests ran: the ones that passed before and fail now, run once more, alone, as one chain."""
    i = task.input_data or {}
    try:
        out = kept_again(str(i["workdir"]), str(i.get("keptRun") or ""))
        return ok(task, out, [f"[qa_kept_again] {out.get('summary') or ''}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "qa_kept_again", e)


@worker_task(task_definition_name="qa_kept")
def qa_kept(task):
    """The kept tests' results, for the testers' guide and the plan's record; their passes recorded for this code."""
    i = task.input_data or {}
    try:
        kept = fold_kept(str(i["workdir"]), str(i.get("keptRun") or ""), run=str(i.get("runId") or ""))
        return ok(task, {"count": kept["count"], "failed": kept["failed"]},
                  [f"[qa_kept] {kept['count']} kept test(s), {kept['failed']} failing"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "qa_kept", e)


# ─────────────────────────────── qa_measure ───────────────────────────────────
def _round_reports(run: str, rnd: int) -> list[dict]:
    """Each charter's report of the round, across its attempts: a reworked charter reports more than once, and
    its tests are the newest version of every test any attempt reported. An attempt that returned nothing (its
    session ran out of its cap) erases nothing: taking only the last report dropped four of the six tests of
    QA run R007, and the report said "its charters returned no test"."""
    from swarm import tasks as st
    merged: dict[str, dict] = {}
    for rep in st._round_facts(run, rnd, st.REPORT_KIND):
        if rep.get("flow") != qa.FLOW:
            continue
        seen = merged.setdefault(str(rep.get("item")), {**rep, "tests": {}, "verdicts": {}, "survivors": [], "candidates": []})
        seen.update({k: rep[k] for k in ("kind", "accepted", "hypothesis", "reviewRung") if rep.get(k) is not None})
        for t in _list(rep.get("tests")):
            seen["tests"][str(_mapping(t).get("id"))] = _mapping(t)
        for v in _list(rep.get("verdicts")):
            seen["verdicts"][str(_mapping(v).get("test"))] = _mapping(v)
        seen["survivors"] += [s for s in _list(rep.get("survivors")) if s not in seen["survivors"]]
        seen["candidates"] += [c for c in _list(rep.get("candidates")) if c not in seen["candidates"]]
    return [{**r, "tests": list(r["tests"].values()), "verdicts": list(r["verdicts"].values())} for r in merged.values()]


def _root_cause_problem(work: str, cause: dict) -> str:
    path = str(cause.get("file") or "").strip()
    if not path:
        return "it names no file"
    full = os.path.normpath(os.path.join(work, qa.BASE, path))
    if not full.startswith(os.path.join(work, qa.BASE)) or not os.path.isfile(full):
        return f"`{path}` is not a file of the code under test"
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            lines = sum(1 for _ in fh)
    except OSError:
        return f"`{path}` cannot be read"
    line = int(cause.get("line") or 0)
    return "" if 1 <= line <= lines else f"`{path}` has {lines} lines, not a line {line}"


def _is_perf(test: dict) -> bool:
    return str(test.get("suite")) == "performance" or str(test.get("technique")) in ("load", "soak")


def measure_key(run: str, workflow_id: str, rnd: int) -> str:
    """The name of a round's measurement (its plan and every run's result, qa_runs.STATE_DIR)."""
    return f"{run or workflow_id or 'qa'}-round-{rnd}"


def _perf_seconds(test: dict, perf_plan: dict) -> int:
    soak = str(test.get("technique")) == "soak"
    return int((perf_plan.get("soakSeconds") if soak else perf_plan.get("seconds")) or
               (qa.SOAK_DEFAULT_S if soak else qa.LOAD_DEFAULT_S))


def _tail_file(path: str, keep: int = 3000) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()[-keep:]
    except OSError:
        return ""


def _contract(work, test):
    """A plan or a test cannot cite itself as authority for a product defect."""
    from pathlib import Path
    ref, quote = (str(test.get(k) or "").strip() for k in ("contract", "quote"))
    if not ref or not quote or test.get("source") == "inferred":
        return False
    if ref == "request":
        text = _mapping(_read_json(os.path.join(work, ".cc-cache", "qa-request.json"), {})).get("request", "")
    else:
        base = Path(work, qa.BASE).resolve()
        path = (base / ref).resolve()
        if (not path.is_relative_to(base) or not path.is_file()
                or path.relative_to(base).as_posix().startswith((".cc/qa/", ".cc-cache/", ".git/"))
                or path.suffix.lower() not in (".md", ".txt", ".rst", ".adoc", ".feature", ".yaml", ".json", ".yml", ".tla")):
            return False
        text = path.read_text(errors="replace")
    return " ".join(quote.split()) in " ".join(str(text).split())


def plan_measure(i: dict, *, measurement: str) -> dict:
    """Everything before a run: the snapshot checked, what the testers left removed, and every run of every test the
    round's testers wrote decided, as two dynamic forks of ``qa_test_run`` tasks (swarm/qa_runs.py). The first is every
    run that is not a load test: side by side, each in its own copy with its own ports and state (one after another, 83
    tests at five runs each took 23 of a round's 46 measuring minutes, QA run R253), except that an app that runs
    one instance, or a deployed target, takes its runs one at a time, as one chain; a run against the run's shared
    instance waits for no start-up and no turn whatever the app. The second is the load and soak runs, one chain after
    the first: alone, so that what is measured is the code. A retried step answers with the plan it made."""
    work, run, rnd = str(i["workdir"]), str(i.get("runId") or ""), int(i.get("round") or 0)
    prior = qa_runs.read_state(work, measurement)
    if prior.get("fork"):
        return _mapping(prior["fork"])
    qa_runs.prune(work)
    app = _mapping(_read_json(os.path.join(work, qa.APP_FILE), {}))
    target = str(app.get("targetUrl") or "")
    perf_plan = _mapping(app.get("performance"))
    update = str(i.get("baselines") or "").strip().lower() == "update"
    env = _env(work)
    notes = [n for n in [check_base(work, env)] if n]
    install_runner(work)
    left = sweep_copies(work)  # the testers are done: anything of theirs still up was cut off mid-test
    if left:
        notes.append("stacks a cut-off test had left running were removed: " + ", ".join(left))
    reports = _round_reports(run, rnd) if run else [_mapping(r) for r in _list(i.get("reports"))]
    if app.get('requestedSuites') is not None:
        reports = [{**report, 'tests':[test for test in _list(report.get('tests')) if qa.in_scope(_mapping(test), app['requestedSuites'])]} for report in reports]
    for rep in reports:
        rep["tests"] = [qa.submitted_test(_mapping(t), str(rep.get("item")), work) for t in _list(rep.get("tests"))]
    jobs, perf_jobs = [], []
    ledger = read_ledger(work)
    prior = {} if target else _prior(work)
    before: dict[str, list] = {}
    for rep in reports:
        for n, test in enumerate(_list(rep.get("tests"))[:qa.MAX_TESTS_PER_CHARTER]):
            raw = _mapping(test)
            shared = qa.is_shared(raw, app) and not target
            test = {**raw, "command": qa.inner_command(raw.get("command"))}
            tid = f"{rep.get('item')}/{qa._slug(test.get('id') or n)}"
            if qa.script_problem(test, str(rep.get("item")), work):
                continue
            if _is_perf(test):
                soak = str(test.get("technique")) == "soak"
                perf_jobs += [{"key": f"p{len(perf_jobs) + k}", "id": tid, "label": f"{qa._slug(tid, 60)}-{k}",
                               "command": str(test.get("command")), "perf": True, "seconds": _perf_seconds(test, perf_plan),
                               "baselinesUpdate": update}
                              for k in range(1 if soak else qa.PERF_RUNS)]
                continue
            # A terminal worker receipt for these inputs is reusable. Agent trials
            # and files in the checkout are diagnostic only.
            earlier = earlier_runs(ledger, work, str(rep.get("item")), str(test.get("command")), shared)
            if not earlier and (match := prior.get(_attempt(work, raw, app))):
                earlier = [match]
            before[tid] = earlier
            if earlier:
                continue
            jobs += [{"key": f"j{len(jobs)}", "id": tid, "label": qa._slug(tid, 60),
                      "command": str(test.get("command")), "shared": shared, "baselinesUpdate": update}]
    side, chained = qa_runs.split(jobs, one_at_a_time=bool(target or app.get("exclusive")))
    # The round is in every reference name, as in the swarm's round graph (graph_r<n>): the forks run once per round of
    # the same DO_WHILE, and a reference names one task of the run.
    run_tasks, run_inputs = qa_runs.fork(work, measurement, side, chained, prefix=f"test_r{rnd}")
    perf_tasks, perf_inputs = qa_runs.fork(work, measurement, [], perf_jobs, prefix=f"load_r{rnd}")
    out = {"measurement": measurement, "runTasks": run_tasks, "runInputs": run_inputs,
           "perfTasks": perf_tasks, "perfInputs": perf_inputs, "runs": len(jobs), "perfRuns": len(perf_jobs),
           "tests": len({j["id"] for j in jobs + perf_jobs}),
           "summary": (f"{len(jobs)} run(s) of {len({j['id'] for j in jobs})} test(s): {len(side)} side by side, "
                       f"{len(chained)} one at a time; {len(perf_jobs)} load run(s) after them, alone")}
    qa_runs.write_state(work, measurement, {"run": run, "round": rnd, "target": target, "reports": reports, "jobs": jobs,
                                            "perfJobs": perf_jobs, "before": before, "notes": notes,
                                            "fork": out})
    return out


def fold_measure(i: dict, *, measurement: str) -> dict:
    """Every test of the round with its runs (each run's result as its ``qa_test_run`` task kept it), classified, its
    evidence and new baselines kept for the round's commit; the output ``qa_measure`` always gave (``results``,
    ``brief``, ``gaps``, ``summary``, ``survivors``, ``candidates``, ``signals``, ``counts``, ``notes``). A run whose task
    never finished counts as not run. A retried step answers as it did."""
    from common import blackboard as bb, retrospective
    work = str(i["workdir"])
    state = qa_runs.read_state(work, measurement)
    if state.get("final"):
        return _mapping(state["final"])
    if not state:
        raise ValueError(f"measurement {measurement} has no plan: qa_measure_plan did not run for it")
    run, rnd, target = str(state.get("run") or ""), int(state.get("round") or 0), str(state.get("target") or "")
    app = _mapping(_read_json(os.path.join(work, qa.APP_FILE), {}))
    perf_plan = _mapping(app.get("performance"))
    reports = [_mapping(r) for r in _list(state.get("reports"))]
    before = _mapping(state.get("before"))
    checked = _mapping(state.get("checked"))
    notes = [str(n) for n in _list(state.get("notes"))]
    prerun: dict[str, list] = {}
    perf_ran: dict[str, list] = {}
    for jobs_of, into in ((state.get("jobs"), prerun), (state.get("perfJobs"), perf_ran)):
        for job in _list(jobs_of):
            r = qa_runs.read_result(work, measurement, str(job["key"])) or qa_runs.not_run("its task did not finish")
            into.setdefault(str(job["id"]), []).append(r)
    results, survivors, candidates, signals, outs, issues = [], [], [], [], [], []
    for rep in reports:
        charter = str(rep.get("item"))
        if _list(rep.get("overflow")):
            over = [str(t) for t in _list(rep.get("overflow"))]
            notes.append(f"charter {charter} listed {qa.MAX_TESTS_PER_CHARTER + len(over)} tests; the harness runs "
                         f"{qa.MAX_TESTS_PER_CHARTER} per charter, so {len(over)} did not run: {', '.join(over[:10])}. "
                         f"Give them a charter of their own.")
        ids = [str(t.get("id") or "") for t in _list(rep.get("tests"))]
        issues += [f"{charter}/{tid}" for tid in _list(rep.get("overflow")) + ids[qa.MAX_TESTS_PER_CHARTER:]]
        issues += [f"{charter}/{issue}" for issue in _list(rep.get("idIssues"))]
        issues += [f"{charter}/{tid} invalid test ID" for tid in ids if tid != qa._slug(tid) or ids.count(tid) != 1]
        verdicts = {str(v.get("test")): _mapping(v) for v in _list(rep.get("verdicts"))}
        issues += [f"{charter}/{key} unknown challenge ID" for key in verdicts if key not in ids]
        for text in _list(rep.get("survivors")):
            survivors.append({"item": charter, "text": str(text), "suite": str(rep.get("kind") or "").removeprefix(qa.KIND_PREFIX)})
        candidates += [f"{charter}: {c}" for c in _list(rep.get("candidates")) if str(c).strip()]
        for n, test in enumerate(_list(rep.get("tests"))[:qa.MAX_TESTS_PER_CHARTER]):
            test = {**_mapping(test), "shared": qa.is_shared(_mapping(test), app) and not target,
                    "command": qa.inner_command(_mapping(test).get("command"))}
            tid = f"{charter}/{qa._slug(test.get('id') or n)}"
            entry = {**{k: test.get(k) for k in ("suite", "technique", "requirement", "source", "contract", "quote", "file", "command",
                                                 "shared", "result", "expected", "observed", "minimal", "rootCause")},
                     "id": tid, "item": charter, "round": rnd, "runs": [], "evidence": []}
            entry["supported"] = _contract(work, test)
            challenge = verdicts.get(str(test.get("id"))) or {}
            entry["verdict"], entry["challenge"] = str(challenge.get("verdict") or ""), str(challenge.get("why") or "")
            problem = qa.script_problem(test, charter, work)
            if problem:
                entry.update(status="unrunnable", problem=problem)
                results.append(entry)
                continue
            label = qa._slug(tid, 60)
            if _is_perf(test):
                seconds = _perf_seconds(test, perf_plan)
                ran = perf_ran.get(tid) or []
                baseline = _mapping(_read_json(os.path.join(work, qa.BASELINES, "perf.json"), {})).get(tid)
                measured = qa.perf_verdict([r["perf"] for r in ran if r.get("perf")],
                                           [_mapping(t) for t in _list(perf_plan.get("thresholds"))],
                                           _mapping(baseline) or None, host=retrospective.host())
                entry["performance"] = {**measured, "host": retrospective.host(), "seconds": seconds,
                                        "load": max((r.get("load") or 0) for r in ran) if ran else 0}
            else:
                ran = checked.get(tid) or prerun.get(tid) or []
                entry["runsBefore"] = len(before.get(tid) or [])
            entry["runs"] = ([{**{k: r.get(k) for k in ("attempt", "purpose", "sha", "kind", "reused", "outcome")}, "exitCode": r["exitCode"], "stalled": False, "seconds": r["seconds"],
                               "by": "the harness" if r.get("own") else "its tester or challenger"} for r in before.get(tid) or []]
                             + [{**{k: r.get(k) for k in ("attempt", "purpose", "sha", "kind", "reused", "outcome")}, "exitCode": r["exitCode"], "stalled": r.get("stalled", False), "seconds": r.get("seconds")}
                                for r in ran])
            entry["status"] = qa.classify(test, entry["runs"], entry["verdict"])
            measured_numbers = _mapping(entry.get("performance")).get("numbers") or {}
            if any(v is not None for v in measured_numbers.values()):
                # A load test is a finding by the harness's own rule (every run past a stated limit, or a regression on
                # this machine), not by one run's exit code: one slow run is a measurement.
                # Preserve missing samples. A threshold can only be applied to a real measurement.
                entry["runs"] = [({**r, "exitCode": 1, "kind": "assertion", "outcome": "ASSERTION_FAILED"}
                                  if entry["performance"]["finding"] and qa._ran([r]) else r)
                                 for r in entry["runs"]]
                entry["status"] = qa.classify({**test, "result": "fail" if entry["performance"]["finding"] else "pass"},
                                              entry["runs"], entry["verdict"])
            if not _is_perf(test):
                current = _attempt(work, test, app)
                if any(row.get("attempt") != current for row in entry["runs"]):
                    entry.update(status="unrunnable", problem="Missing or changed test inputs")
            entry["runsText"] = qa.runs_text(entry["runs"])
            outs += [r["out"] for r in (ran or before.get(tid, [])) if r.get("out")]
            if not ran:
                # Decided by its tester's runs alone: what the last of them printed, and its evidence, are what is shown.
                ran_by_tester = [{**r, "output": _tail_file(os.path.join(str(r.get("out") or ""), "output.txt"))
                                  if r.get("out") else str(r.get("output") or "")}
                                 for r in before.get(tid) or [] if r.get("out") or r.get("output")]
            else:
                ran_by_tester = []
            failing = [r for r in (ran or ran_by_tester) if r["exitCode"] not in (0, None) and not r.get("stalled")]
            # Every run it needed had already been made and written down: nothing new to show from this step.
            shown = (failing or ran or ran_by_tester or [{"output": "", "out": "", "signals": []}])[-1]
            entry["output"] = str(shown.get("output") or "")
            if entry["status"] == "unrunnable":
                lines = entry["output"].strip().splitlines() or ["no output"]
                said = [x for x in lines if x.startswith(("NOT RUN:", "qa-run:"))]  # the kit's or the runner's own line
                entry["problem"] = "Missing or invalid adapter evidence: " + (said or lines)[-1][:400]
            entry["evidence"] = (_keep(os.path.join(shown["out"], "evidence"), os.path.join(work, PENDING_EVIDENCE, label))
                                 if shown.get("out") else [])
            entry["evidence"] = [f"{qa.EVIDENCE}/{label}/{rel}" for rel in entry["evidence"]]
            for r in ran:
                if r.get("out"):
                    _keep(os.path.join(r["out"], "baselines-new"), os.path.join(work, PENDING_BASELINES))
            if entry["status"] in ("confirmed", "intermittent", "partial", "disputed"):
                cause_problem = _root_cause_problem(work, _mapping(test.get("rootCause"))) if not target else ""
                if cause_problem:
                    entry["rootCauseProblem"] = cause_problem
            else:
                signals += list(dict.fromkeys(_signal_lines(tid, [s for r in (ran or ran_by_tester) for s in _list(r.get("signals"))])))
            results.append(entry)
    # A plan under which no test could run at all (the app or its services never started) is not kept for reuse: QA run
    # R104's plan published its database on a port this host already used, and reusing it would have made the next
    # run on the same code just as empty.
    if results and all(r.get("status") == "unrunnable" for r in results):
        from common import memo
        memo.forget("qa-plan", _read_text_file(os.path.join(work, PLAN_KEY_FILE)))
    # A test the harness passed on this code is kept for the next QA run on the same code (a deployed target is not the
    # code under test, so its reads are never kept).
    if not target:
        _remember(work, [(r["command"], r["runs"][0], r.get("output")) for r in results
                         if r.get("status") in ("passed", "confirmed") and len(r.get("runs", [])) == 1])
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    if run:
        from common import rung_policy
        key = rung_policy.repo_key(work)
        for rep in reports:
            charter = str(rep.get("item"))
            held = qa.challenger_held(
                {f"{charter}/{qa._slug(v.get('test'))}": str(v.get("verdict") or "") for v in _list(rep.get("verdicts"))
                 if isinstance(v, dict)},
                {r["id"]: r["status"] for r in results if r["item"] == charter})
            if held is not None:
                rung_policy.record(key, role="review", kind=str(rep.get("kind") or "item"),
                                   rung=int(rep.get("reviewRung") or 0), ok=held, item=charter, run=run)
    gaps = update_gaps(work, outs)
    brief = _brief(results, survivors, candidates, signals, gaps, notes)
    record = {"round": rnd, "results": results, "idIssues": issues, "survivors": survivors, "candidates": candidates[:30],
              "signals": signals[:40], "counts": counts, "notes": notes}
    if run:
        bb.post_fact(run, "harness", MEASURE_KIND, record)
    out = {**record, "brief": brief, "gaps": gaps[:20],
           "testIds": list(dict.fromkeys(r["id"] for r in results)),
           "charterSummaries": [{"item": rep.get("item"), "summary": str(rep.get("summary") or "")[:500],
                                 "blockers": rep.get("blockers", [])} for rep in reports],
           "summary": ", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "no test to run"}
    qa_runs.write_state(work, measurement, {**state, "final": out})   # a retry answers the same, running nothing again
    return out


@worker_task(task_definition_name="qa_measure_plan")
def qa_measure_plan(task):
    """Decide every harness run of the round's tests: the runs side by side, the runs one at a time, the load runs."""
    i = task.input_data or {}
    try:
        measurement = measure_key(str(i.get("runId") or ""), str(task.workflow_instance_id or ""), int(i.get("round") or 0))
        out = plan_measure(i, measurement=measurement)
        return ok(task, out, [f"[qa_measure_plan] round {i.get('round')}: {out.get('summary') or ''}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "qa_measure_plan", e)


@worker_task(task_definition_name="qa_measure")
def qa_measure(task):
    """The round's tests with the harness's own runs of each (its ``qa_test_run`` tasks): what the lead reviews."""
    i = task.input_data or {}
    try:
        measurement = str(i.get("measurement") or "") or measure_key(
            str(i.get("runId") or ""), str(task.workflow_instance_id or ""), int(i.get("round") or 0))
        out = fold_measure(i, measurement=measurement)
        return ok(task, out, [f"[qa_measure] round {out.get('round')}: {len(_list(out.get('results')))} test(s): "
                              + (", ".join(f"{n} {k}" for k, n in sorted(_mapping(out.get("counts")).items())) or "none")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "qa_measure", e)


def _brief(results, survivors, candidates, signals, gaps, notes) -> str:
    """The round as the lead reads it before its review."""
    out = ["WHAT THIS ROUND'S TESTS DID, each run through the runner on a fresh copy of the code (by its tester, or by "
           "the harness for a test its tester did not run):"]
    for r in results:
        line = f"- {r['id']} [{r.get('suite')}/{r.get('technique')}] {r['status'].upper()}"
        if r.get("runsText"):
            line += f" (failed {r['runsText']})"
        if r.get("status") == "passed":
            line += (f" | requirement {str(r.get('requirement'))[:180]} | expected {str(r.get('expected'))[:160]}"
                     f" | observed {str(r.get('observed'))[:160]}")
        else:
            line += (f" | expected {str(r.get('expected') or '')[:400]} | receipt {str(r.get('output') or '')[-500:]}"
                     f" | verified quote={r.get('supported')} {r.get('contract')}: {str(r.get('quote') or '')[:400]}")
        if r.get("problem"):
            line += f": {r['problem']}"
        elif r["status"] != "passed":
            line += f": {str(r.get('observed') or '')[:300]}"
            if r.get("rootCause"):
                line += f" | cause {str(r['rootCause'])[:350]}"
            if r.get("verdict"):
                line += f" | challenger: {r['verdict']} ({str(r.get('challenge') or '')[:200]})"
            if r.get("rootCauseProblem"):
                line += f" | its root cause is not usable: {r['rootCauseProblem']}"
        if r.get("performance"):
            line += f" | numbers: {json.dumps(_mapping(r['performance']).get('numbers'))}"
        out.append(line)
    for title, rows in (("BUGS A CHALLENGER SAYS THE TESTS WOULD LET THROUGH", [f"{s['item']}: {s['text']}" for s in survivors]),
                        ("SEEN BUT NOT CHASED", candidates), ("SIGNALS ON TESTS THAT PASSED", signals),
                        ("CODE NO TEST HAS RUN", gaps), ("NOTES", notes)):
        if rows:
            out += ["", title + ":"] + [f"- {row}" for row in rows[:20]]
    return "\n".join(out)


# ─────────────────────────────── qa_round ─────────────────────────────────────
def _facts(run: str, kind: str) -> list[dict]:
    from common import blackboard as bb
    return [_mapping(f.get("data")) for f in bb.read_facts(run, kind=kind)] if run else []


def _earlier_defects(run: str) -> list[dict]:
    """The defects the lead named in earlier rounds, newest first: a later round's naming of a test wins."""
    return [_mapping(d) for record in reversed(_facts(run, DECIDE_KIND)) for d in _list(record.get("defects"))]


def restore_product(work: str, base: str) -> list[str]:
    """Before the commit: a QA run changes nothing but ``.cc/qa``. Put back every tracked file a tester changed
    outside it, and undo a commit a tester made (a shell can write and commit anywhere in the shared tree).
    Returns what was put back, for the report."""
    put_back = []
    ours = _read_text(os.path.join(work, HEAD_FILE)).strip() or base
    if git.head(work) != ours:
        git.git(work, "reset", "--quiet", "--mixed", ours)
        put_back.append("a commit made by a session (undone; its files are still in the tree)")
    for line in git.git(work, "status", "--porcelain", "--untracked-files=no", check=False).stdout.splitlines():
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        if not path or path == qa.ROOT or path.startswith(qa.ROOT + "/"):
            continue
        git.git(work, "reset", "--quiet", "HEAD", "--", path, check=False)
        git.git(work, "checkout", "--quiet", "HEAD", "--", path, check=False)
        put_back.append(path)
    return put_back


def commit_qa(work: str, message: str) -> str:
    """Commit ``.cc/qa`` and nothing else; fail by name if anything else is staged."""
    # Build R216 deliberately ignores .cc on its product branch. The QA branch owns its report there.
    # On a retry its files can already be staged. Git otherwise hides the matching rule (QA R258).
    ignored = git.git(work, "check-ignore", "--no-index", "-q", "--", qa.ROOT, check=False).code == 0
    git.git(work, "add", *(["--force"] if ignored else []), "--", qa.ROOT)
    staged = git.git(work, "diff", "--cached", "--name-only", check=False).stdout.split("\n")
    outside = [p for p in staged if p.strip() and not p.startswith(qa.ROOT + "/")]
    if outside:
        raise ValueError(f"a QA commit holds only {qa.ROOT}/, and these are staged outside it: {', '.join(outside[:8])}")
    if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
        git.git(work, "commit", "--quiet", "--no-verify", "-m", message)
    head = git.head(work)
    with open(os.path.join(work, HEAD_FILE), "w", encoding="utf-8") as fh:
        fh.write(head)
    return head


def _harvest(work: str, update_baselines: bool, *, first_round: bool) -> list[str]:
    """Evidence replaces the last QA run's (a run's own rounds add to each other); a baseline is recorded when
    there was none, or when the person asked to accept the current look (``baselines: update``)."""
    from common import fs
    notes = []
    pending = os.path.join(work, PENDING_EVIDENCE)
    if first_round:
        fs.remove_tree(os.path.join(work, qa.EVIDENCE), must=False)
    if os.path.isdir(pending):
        shutil.copytree(pending, os.path.join(work, qa.EVIDENCE), dirs_exist_ok=True)
        fs.remove_tree(pending, must=False)
    new = os.path.join(work, PENDING_BASELINES)
    if os.path.isdir(new):
        total = sum(os.path.getsize(os.path.join(b, n)) for b, _d, names in os.walk(os.path.join(work, qa.BASELINES)) for n in names)
        for base, _dirs, files in os.walk(new):
            for name in sorted(files):
                rel = os.path.relpath(os.path.join(base, name), new)
                target = os.path.join(work, qa.BASELINES, rel)
                if os.path.exists(target) and not update_baselines:
                    continue
                size = os.path.getsize(os.path.join(base, name))
                if total + size > MAX_BASELINE_BYTES:
                    # Baselines are committed: a repository must not grow by a screenshot of every page.
                    notes.append(f"baseline NOT recorded: {rel} (the baselines would pass {MAX_BASELINE_BYTES // 2**20} MB)")
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(os.path.join(base, name), target)
                total += size
                notes.append(f"baseline recorded: {rel}")
        fs.remove_tree(new, must=False)
    return notes


def _perf_baselines(work: str, results: list[dict], update: bool, *, host: str) -> list[str]:
    """A load test's numbers become its baseline the first time it is measured on this machine, or when the
    person accepts the current speed (``baselines: update``). Numbers from another machine are never compared."""
    path = os.path.join(work, qa.BASELINES, "perf.json")
    kept = _mapping(_read_json(path, {}))
    notes = []
    for r in results:
        numbers = _mapping(_mapping(r.get("performance")).get("numbers"))
        if not any(v is not None for v in numbers.values()):
            continue
        tid = str(r.get("id"))
        if update or _mapping(kept.get(tid)).get("host") != host:
            kept[tid] = {"host": host, "numbers": numbers}
            notes.append(f"performance baseline recorded for {tid} on {host}")
    if notes:
        _write_json(path, kept)
    return notes


def _publish(task, directory, run, revision):
    """Retry from the same frozen revision, including a crash after the commit or board write."""
    from common import blackboard as bb
    record, registry = revision["record"], revision["registry"]
    report, rnd, stop = record["report"], record["round"], record["stop"]
    posted = next((r for r in _facts(run, DECIDE_KIND) if r.get("round") == rnd), None)
    if posted:
        if posted.get("report") != report:
            raise ValueError("Conflicting QA decision for this round")
        head = posted["commit"]
    else:
        _write_json(os.path.join(directory, qa.REGISTRY), registry)
        _write_json(os.path.join(directory, qa.REPORT_JSON), report)
        with open(os.path.join(directory, qa.REPORT_MD), "w", encoding="utf-8") as fh:
            fh.write(qa.render(report))
        head = commit_qa(directory, f"QA round {rnd}: {qa.summary_line(report)}"[:200])
        if run:
            bb.post_fact(run, "harness", DECIDE_KIND, {**record, "commit": head})
    nxt = [] if stop else record["next"]
    return ok(task, {"stop": stop, "items": nxt, "verdict": report["verdict"], "report": qa.summary_line(report),
                     "roundCeiling": task.input_data.get("ceilingUsd") or 0,
                     "assessment": report["assessment"], "qa": report, "spentUsd": report["spendUsd"],
                     "delivered": "true" if report["complete"] else "false", "commit": head},
              [f"[qa_round] round {rnd}: {qa.summary_line(report)}; next: {len(nxt)} charter(s)"])


@worker_task(task_definition_name="qa_round")
def qa_round(task):
    """Settle a round after the lead's review: what stands, what the next round digs into, whether to stop,
    and the commit."""
    i = task.input_data or {}
    try:
        from common import blackboard as bb, budget_gate, retrospective
        work, run, rnd = str(i["workdir"]), str(i.get("runId") or ""), int(i.get("round") or 0)
        revision_path = os.path.join(work, ".cc-cache", f"qa-publication-{rnd}.json")
        if os.path.isfile(revision_path):
            return _publish(task, work, run, _read_json(revision_path, {}))
        review = _structured(i.get("evaluation"))
        measured = _mapping(i.get("measure"))
        plan = (_facts(run, PLAN_KIND) or [_mapping(i.get("plan"))])[-1]
        app = _mapping(_read_json(os.path.join(work, qa.APP_FILE), {}))
        target = str(app.get("targetUrl") or "")
        rows = _list(measured.get("results"))
        ids = [str(r.get("id")) for r in rows]
        issues = list(_list(measured.get("idIssues")))
        rulings = {}
        for ruling in _list(review.get("rulings")):
            tid = str(ruling.get("test") or "")
            if tid not in ids or tid in rulings:
                issues.append(f"{tid} unknown or duplicate ruling ID")
                continue
            rulings[tid] = ruling
        for defect in _list(review.get("defects")):
            issues += [f"{tid} unknown defect ID" for tid in _list(defect.get("tests")) if tid not in ids]
        results = []
        for r in rows:
            r = dict(_mapping(r))
            ruling = rulings.get(str(r.get("id"))) or {}
            if r.get("status") not in ("unrunnable",):
                # A load test is judged by the harness's own rule (qa_measure), never by its tester's claim: reclassified
                # from the tester's "p95 under 200 ms: fail" against the harness's passing measurement, QA run R090's
                # one performance test became "not reproduced" and the suite read as never run.
                perf = _mapping(r.get("performance"))
                judged = ({**r, "result": "fail" if perf.get("finding") else "pass"}
                          if any(v is not None for v in _mapping(perf.get("numbers")).values()) else r)
                r["status"] = qa.classify(judged, _list(r.get("runs")), str(r.get("verdict") or ""), str(ruling.get("ruling") or ""))
            if r.get("status") in ("confirmed", "intermittent", "partial") and not (
                    r.get("supported") and ruling.get("ruling") == "stands" and str(ruling.get("why") or "").strip()):
                r["status"] = "disputed"
            if ruling:
                r["ruling"] = f"{ruling.get('ruling')}: {ruling.get('why')}"
            results.append(r)
        earlier = [r for d in _facts(run, DECIDE_KIND) for r in _list(d.get("results"))]
        kept = _list(_mapping(_read_json(os.path.join(work, KEPT_FILE), {})).get("results"))
        for entry in kept:
            if entry.get("status") in ("confirmed", "intermittent", "partial") and not _contract(work, entry):
                entry["status"] = "disputed"
        everything = {}
        for row in kept + earlier + results:
            tid = str(row.get("id"))
            previous = everything.get(tid, {})
            if (previous.get("status") in ("confirmed", "partial", "intermittent") and row.get("status") == "passed"
                    and {r.get("attempt") for r in previous.get("runs", [])}
                    & {r.get("attempt") for r in row.get("runs", [])}):
                issues.append(f"{tid} conflicting observations for one attempt")
                continue
            everything[tid] = row
        findings = [r for r in everything.values() if r.get("status") in ("confirmed", "intermittent", "partial", "disputed")]
        new_findings = [r for r in results if r.get("status") in ("confirmed", "partial", "disputed")]
        new_intermittent = [{**r, "runs": r.get("runsText")} for r in results if r.get("status") == "intermittent"]
        scope = qa_scope.load(work)
        review = qa_scope.restrict(review, scope, known=_list(plan.get("risks")))
        risks = _list(plan.get("risks")) + [_mapping(r) for r in _list(review.get("risks"))]
        tried = [_mapping(c) for d in [plan] for c in _list(d.get("charters"))] + [
            c for d in _facts(run, DECIDE_KIND) for c in _list(d.get("next"))]
        suites = [str(s) for s in _list(plan.get("suitesRun"))]
        gaps = [str(g) for g in _list(measured.get("gaps"))]
        from common import permissions
        ceiling = permissions.ceiling(run, i.get("ceilingUsd"))
        spent = budget_gate.read_spend(run)["usd"] if run else 0.0
        out_of_money = ceiling > 0 and spent >= ceiling
        # Nothing more to charter when the ceiling is reached, or when no suite could run at all (the app could
        # not be prepared): the run reports what it has.
        nxt = [] if not suites else qa.next_charters(
            review, risks=risks, tried=tried, findings=new_findings, intermittent=new_intermittent,
            survivors=[_mapping(s) for s in _list(measured.get("survivors"))],
            # Code no test has run is worth a charter while the lead is still digging, not once it says it is done.
            gaps=[] if review.get("done") is True else gaps, suites=suites, target_url=target, restrict=app.get('requestedSuites') is not None)
        if scope.get("mode") == "changes":
            nxt = qa_scope.scoped_charters(nxt, scope)
        # Charters that waited: the ones the plan (or an earlier round) put off for want of budget, and the ones
        # this round never started because its budget ran out. They come after the lead's own.
        from swarm import tasks as st
        waited = [_mapping(c) for c in _list((_facts(run, DECIDE_KIND) or [plan])[-1].get("deferred"))]
        started = {str(r.get("item")) for r in st._round_facts(run, rnd, st.REPORT_KIND)} if run else set()
        graph = (st._round_facts(run, rnd, st.ROUND_KIND) or [{}])[-1] if run else {}
        waited += [_mapping(c) for c in _list(graph.get("items")) if _mapping(c).get("flow") == qa.FLOW
                   and str(_mapping(c).get("id")) not in started]
        have = {str(c.get("id")) for c in nxt}
        nxt += [c for c in waited if suites and str(c.get("id")) not in have and not have.add(str(c.get("id")))]
        last = rnd >= int(i.get("maxRounds") or 1)
        if not last and not target:
            original = _list(_read_json(os.path.join(work, ".cc-cache", "qa-charters.json"), []))
            corrections = []
            for charter in original + [c for d in _facts(run, DECIDE_KIND) for c in _list(d.get("next"))]:
                cid = str(charter.get("id"))
                if cid in {c.get("id") for c in corrections + waited}:
                    continue
                missing = [name for name in _list(charter.get("requiredChecks"))
                           if everything.get(f"{cid}/{name}", {}).get("status") in (None, "withdrawn", "unrunnable")]
                if missing:
                    corrections.append({**charter, "requiredChecks": missing, "dependsOn": [],
                                        "brief": "Only correct missing evidence for " + ", ".join(missing)
                                        + ". All other checks are already recorded. Original scope: " + charter["brief"]})
            if corrections:
                nxt = corrections + [c for c in nxt if not any(
                    set(c.get("requiredChecks", [])) & set(fix["requiredChecks"]) and
                    set(c.get("risks", [])) & set(fix.get("risks", [])) for fix in corrections)]
        # A person may ask a running QA run to finish with the round it is in: it then reports, hands its branch
        # back and has its retrospective, like a run that reached its last round. Stopping the run instead keeps
        # the report on the board and loses the branch (a five-round run, an hour and a half in, QA run R249).
        asked = bool(run) and bool(bb.read_facts(run, kind=FINISH_KIND))
        # Out of money with charters left and rounds to work them: an approver is asked for more and the run carries
        # on, its charters each starting when the money is there (swarm/tasks.py _budget_gate); it ends with what it
        # has only on the approver's no. It ended at once, the charters it could not pay for "never worked" in the
        # report and nobody asked (the person's rule, 2026-12-04: nobody is ever stuck because of funding).
        wants_money = bool(run) and ceiling > 0 and bool(nxt) and not last and not asked and review.get("done") is not True \
            and (out_of_money or permissions.budget_denied(run, ceiling))
        money_ask = {}
        if wants_money:
            from swarm.approval import repo_key as approval_repo_key
            money_ask = permissions.ask_budget(
                run, rnd, spent=spent, limit=ceiling, repo_key=approval_repo_key(i.get("target"), str(i.get("repoPath") or work)),
                why=(
                    f"The QA run spent ${spent:.2f} of its ${ceiling:.2f} with {len(nxt)} charter(s) still to work. Add money "
                    "and it carries on from here; hand over and it reports what it has."))
            out_of_money = (permissions.decisions(run).get(money_ask["id"]) or {}).get("decision") == "deny"
        elif run:
            permissions.withdraw_budget(run, note=f"QA round {rnd} ended with no work waiting for money")
        stop = out_of_money or not nxt or last or asked
        later: list[dict] = []
        # What this run could have worked and did not: the charters a round deferred, and, when the ceiling stopped
        # it with rounds left, the round it could not pay for. Charters a LAST round proposes are leads for a next QA
        # run, never part of this one: counted as "never worked", they made every one-round report read as 80-odd
        # charters short (QA runs R061, R201, R241).
        # Charters a round set aside because its share of the ceiling did not pay for them, with no round left to
        # take them, are leads too, and say so; a routine suite among them is still a suite not run (below).
        set_aside = {str(c.get("id")) for c in waited}
        ended = stop and (last or asked) and not out_of_money
        leads = [{**c, "why": "the budget did not pay for it" if str(c.get("id")) in set_aside else "proposed by the last round"}
                 for c in nxt if ended]
        unworked = [str(c.get("id")) for c in (later if not stop else [] if ended else nxt)]
        lead_ids = [str(c.get("id")) for c in leads]
        # The registry: every test worth running again. A test its lead rejected, or that cannot run, is not kept.
        registry = {str(_mapping(t).get("id")): _mapping(t) for t in _list(_read_json(os.path.join(work, qa.REGISTRY), []))}
        for r in everything.values():
            if r.get("status") in ("passed", "confirmed", "intermittent"):
                # Its status as this run left it: a kept test that passed here and fails in a later run is confirmed
                # once before it counts as failing (kept_again).
                charter = next((c for c in tried if c.get("id") == r.get("item")), {})
                covered = {path for risk in risks if risk.get("id") in charter.get("risks", []) for path in risk.get("files", [])}
                entry = {k: r.get(k) for k in ("id", "item", "suite", "technique", "requirement",
                                               "source", "contract", "quote", "file", "command", "shared", "status")}
                entry["coversFiles"] = sorted(covered) or registry.get(str(r["id"]), {}).get("coversFiles", [])
                registry[str(r["id"])] = entry
            else:
                registry.pop(str(r.get("id")), None)
        not_run = [dict(_mapping(n)) for n in _list(plan.get("suitesNotRun"))]
        # A suite none of whose tests could be run did not run: a report that says "no findings" over tests that
        # never executed is not a pass (run R256: QA_PASSED with 0 tests passed, on a tree with no code).
        # The same holds for the report of a round that is not the last: with one test run in one suite, the report
        # of QA run R051's first round read "QA_PASSED ... suites run: functional, browser, visual, a11y,
        # chaos, performance".
        counted = ("passed", "confirmed", "intermittent", "partial", "disputed")
        for suite in suites:
            mine = [r for r in everything.values() if r.get("suite") == suite]
            if not any(r.get("status") in counted for r in mine):
                broken = len([r for r in mine if r.get("status") not in counted])
                not_run.append({"suite": suite, "blocked": True,
                                "why": (f"none of its {broken} test(s) could be run or stood" if broken
                                        # Its charter waited for a round that never came: say that, not that it
                                        # returned nothing (run face0110: one round, performance never started).
                                        else "its charter was planned and never worked: the rounds and the ceiling "
                                             "paid for the charters before it" if f"suite-{suite}" in unworked + lead_ids
                                        else "its charters returned no test")
                                       + ("" if stop else f" so far (round {rnd})")})
        if out_of_money and review.get("done") is not True and not last:
            not_run.append({"suite": "further rounds", "why": f"the spend ceiling (${ceiling:g}) was reached", "blocked": True})
        notes = [str(n) for n in _list(plan.get("notes")) + _list(measured.get("notes"))]
        if stop and unworked:
            notes.append(f"{len(unworked)} charter(s) were planned and never worked ("
                         + ("the spend ceiling was reached" if out_of_money else "the last round ended")
                         + "): " + ", ".join(unworked[:12]))
        put_back = restore_product(work, str(i.get("base") or ""))
        if put_back:
            notes.append("QA changes nothing but .cc/qa; put back: " + ", ".join(put_back[:10]))
        update = str(i.get("baselines") or "").strip().lower() == "update"
        notes += _harvest(work, update, first_round=rnd <= 1)
        notes += _perf_baselines(work, results, update, host=retrospective.host())
        # The load test whose numbers the report shows: the last one that measured any (a soak has none).
        perf = next((r["performance"] for r in reversed(list(everything.values()))
                     if any(v is not None for v in _mapping(_mapping(r.get("performance")).get("numbers")).values())), {})
        cores = os.cpu_count() or 1
        if perf and float(perf.get("load") or 0) > cores:
            notes.append(f"performance was measured while this machine was busy (load {perf.get('load')} on {cores} cores): "
                         "the numbers are pessimistic")
        counts: dict[str, int] = {}
        for r in everything.values():
            counts[str(r.get("status"))] = counts.get(str(r.get("status")), 0) + 1
        defects = qa.group_defects(findings, [_mapping(d) for d in _list(review.get("defects"))] + _earlier_defects(run))
        no_changes = (scope.get("mode") == "changes" and scope.get("files") == []
                      and bool(scope.get("end")) and not tried and not everything and not suites)
        required = set(everything)
        for charter in tried:
            cid = str(charter.get("id"))
            names = _list(charter.get("requiredChecks"))
            required.update(f"{cid}/{name}" for name in names)
            if not names and not any(r.get("item") == cid for r in everything.values()):
                required.add(f"{cid}/(no test)")
        issues += [f"{tid} duplicate measurement" for tid in set(ids) if ids.count(tid) > 1]
        if not no_changes and not required:
            issues.append("no required test produced evidence")
        if rnd and not isinstance(review.get("done"), bool):
            issues.append("missing lead decision")
        if stop and unworked:
            issues.extend(unworked)
        gap_ids = sorted({tid for tid in required if everything.get(tid, {}).get("status")
                          not in ("passed", "confirmed", "intermittent")} | set(issues))
        if gap_ids:
            not_run.append({"suite": "coverage", "blocked": True, "why": "Unresolved: " + ", ".join(gap_ids)})
        complete = not any(n.get("blocked") for n in not_run)
        verdict = "NO_CHANGES" if no_changes and complete else qa.verdict(findings, not_run)
        assessment = (f"{verdict}. {counts.get('passed', 0)} passed, {len(findings)} findings, "
                      f"{len(gap_ids)} unresolved checks or decisions.")
        if gap_ids:
            assessment += " Unresolved: " + ", ".join(gap_ids)
        # Keep enough to rebuild the selection after checkout cleanup without sending every path to Conductor.
        report = {"scope": {k: v for k, v in scope.items() if k != "files"},
                  "testedCommit": scope.get("head") or str(i.get("base") or ""),
                  "verdict": verdict, "complete": complete, "required": sorted(required), "gaps": gap_ids,
                  "decisions": {tid: {"status": r.get("status"), "runs": r.get("runs", [])}
                                for tid, r in everything.items()},
                  "learningAllowed": complete and bool(required) and not issues, "round": rnd, "target": target,
                  'keptEvidence': _mapping(_read_json(os.path.join(work, KEPT_FILE), {})).get('evidence', []),
                  "leads": [{"id": c.get("id"), "title": c.get("title"), "from": c.get("from"), "why": c.get("why")}
                            for c in leads][:40],
                  "suitesRun": suites, "suitesNotRun": not_run, "counts": counts,
                  "suiteCounts": qa.suite_counts(list(everything.values()), defects),
                  "findings": sorted(findings, key=lambda f: ("confirmed", "intermittent", "partial", "disputed").index(f["status"])),
                  "defects": defects,
                  "tests": len(everything), "performance": perf, "signals": list(dict.fromkeys(_list(measured.get("signals")))),
                  "notes": notes, "assessment": assessment, "spendUsd": round(spent, 2),
                  "host": retrospective.host(), "stopped": ("the spend ceiling was reached" if out_of_money else
                                                            "a person asked it to finish with this round" if asked and not last
                                                            else "the last round" if last and nxt else "")}
        record = {"round": rnd, "results": results, "next": nxt, "stop": stop, "verdict": report["verdict"],
                  "counts": counts, "report": report, "defects": defects, "deferred": later}
        revision = {"record": record, "registry": sorted(registry.values(), key=lambda t: str(t.get("id")))}
        _write_json(revision_path, revision)
        # Publish the persisted representation on both paths. A retry after a
        # commit must produce identical bytes even if field order changed.
        return _publish(task, work, run, _read_json(revision_path, {}))
    except Exception as e:  # noqa: BLE001
        return fail(task, "qa_round", e)

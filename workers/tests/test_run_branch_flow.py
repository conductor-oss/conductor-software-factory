"""After a run: its branch is the result. A follow-up run continues on it, a finished run lets go of
its checkout, and the branch is merged locally only when that is safe."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from common import git

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"


def _commit(repo, rel, content, msg):
    (Path(repo) / rel).write_text(content)
    git.git(str(repo), "add", rel)
    git.git(str(repo), "commit", "-m", msg)


def _run_branch(repo, name="swarm/pg-abc", run="abc"):
    wt = Path(repo) / git.WORKTREES / f"run-{run}"
    git.git(str(repo), "worktree", "add", "-b", name, str(wt))
    _commit(wt, "db.py", "db\n", "work")
    return wt


def test_branch_slug_reads_as_the_request():
    assert git.branch_slug("Build a Postgres-compatible database in Rust") == "swarm/postgres-compatible-database-rust"
    assert git.branch_slug("") == "swarm/run"
    assert git.branch_slug("x" * 200).startswith("swarm/") and len(git.branch_slug("x" * 200)) <= 54
    # The run id is still appended, so two runs asked the same thing never share a branch.
    assert git.run_specific_branch(git.branch_slug("add docs"), "face0004-b243") != git.run_specific_branch(
        git.branch_slug("add docs"), "face0128-0000")


def test_continuation_checkout_takes_the_branch_from_a_finished_runs_worktree(tmp_git_repo):
    wt = _run_branch(tmp_git_repo)
    path = git.continuation_checkout(str(tmp_git_repo), "swarm/pg-abc")
    assert not wt.exists() and Path(path, "db.py").exists()
    assert Path(path).name == "continue-swarm-pg-abc"
    # Asking again reuses the checkout that holds the branch.
    assert git.continuation_checkout(str(tmp_git_repo), "swarm/pg-abc") == path
    # A branch the user has checked out in their own checkout is continued there, untouched.
    assert git.continuation_checkout(str(tmp_git_repo), "main") == str(Path(tmp_git_repo).resolve())
    with pytest.raises(ValueError, match="does not exist"):
        git.continuation_checkout(str(tmp_git_repo), "nope")


def test_continuation_never_discards_uncommitted_work_in_a_runs_worktree(tmp_git_repo):
    wt = _run_branch(tmp_git_repo)
    (wt / "scratch.py").write_text("unsaved\n")
    with pytest.raises(ValueError, match="uncommitted changes"):
        git.continuation_checkout(str(tmp_git_repo), "swarm/pg-abc")
    assert (wt / "scratch.py").exists()


def test_branch_summary_and_safe_merge(tmp_git_repo):
    repo = str(tmp_git_repo)
    _run_branch(tmp_git_repo)
    s = git.branch_summary(repo, "swarm/pg-abc", "main")
    assert (s["commits"], s["files"], s["insertions"], s["merged"]) == (1, 1, 1, False)
    assert git.branch_summary(repo, "nope", "main") == {"branch": "nope", "exists": False}
    out = git.merge_branch(repo, "swarm/pg-abc", "main")
    assert out["merged"] and out["fastForward"] and Path(repo, "db.py").exists()
    assert git.merge_branch(repo, "swarm/pg-abc", "main")["already"] is True
    assert git.branch_summary(repo, "swarm/pg-abc", "main")["merged"] is True


def test_merge_conflict_is_aborted_and_reported(tmp_git_repo):
    repo = str(tmp_git_repo)
    wt = _run_branch(tmp_git_repo)
    _commit(wt, "README.md", "run side\n", "run edits readme")
    _commit(repo, "README.md", "main side\n", "main edits readme")
    before = git.git(repo, "rev-parse", "HEAD").stdout.strip()
    with pytest.raises(ValueError, match="conflicts; nothing was changed"):
        git.merge_branch(repo, "swarm/pg-abc", "main")
    assert git.git(repo, "rev-parse", "HEAD").stdout.strip() == before
    assert not git.git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip()


def _state(repo):
    return (git.git(repo, "rev-parse", "HEAD").stdout.strip(), git.git(repo, "status", "--porcelain").stdout,
            git.git(repo, "stash", "list").stdout)


def test_uncommitted_changes_to_files_the_run_did_not_touch_go_through_the_merge(tmp_git_repo):
    """A tracked log the running app rewrites, a script being edited: any uncommitted change used to refuse
    every merge ("has uncommitted changes; commit or stash them first")."""
    repo = str(tmp_git_repo)
    _commit(repo, "start.sh", "run\n", "a script")
    wt = _run_branch(tmp_git_repo)
    Path(repo, "start.sh").write_text("run --debug\n")          # unstaged
    Path(repo, "README.md").write_text("notes\n")
    git.git(repo, "add", "README.md")                             # staged
    out = git.merge_branch(repo, "swarm/pg-abc", "main")           # a fast-forward
    assert out["merged"] and out["fastForward"] and sorted(out["carried"]) == ["README.md", "start.sh"]
    assert Path(repo, "db.py").exists() and "setAside" not in out and "unapplied" not in out
    assert Path(repo, "start.sh").read_text() == "run --debug\n" and Path(repo, "README.md").read_text() == "notes\n"
    assert git.git(repo, "stash", "list").stdout == ""
    # The same when main has moved and it takes a merge commit.
    _commit(wt, "db2.py", "more\n", "more work")
    git.git(repo, "stash")
    _commit(repo, "other.txt", "x\n", "main moves")
    git.git(repo, "stash", "pop")
    out = git.merge_branch(repo, "swarm/pg-abc", "main")
    assert out["merged"] and not out["fastForward"] and Path(repo, "db2.py").exists()
    assert Path(repo, "start.sh").read_text() == "run --debug\n" and git.git(repo, "stash", "list").stdout == ""


def test_uncommitted_changes_to_files_the_run_also_changed_stop_the_merge_until_set_aside(tmp_git_repo):
    repo = str(tmp_git_repo)
    _commit(repo, "worker.log", "old\n", "a log, tracked")
    _commit(repo, "start.sh", "run\n", "a script")
    wt = _run_branch(tmp_git_repo)
    _commit(wt, "worker.log", "the run's log\n", "run rewrote the log")
    Path(repo, "worker.log").write_text("my log\n")
    Path(repo, "start.sh").write_text("run --debug\n")
    before = _state(repo)
    with pytest.raises(git.MergeBlocked, match="1 file\\(s\\) this run also changed: worker.log") as blocked:
        git.merge_branch(repo, "swarm/pg-abc", "main")
    assert blocked.value.files == ["worker.log"] and _state(repo) == before
    out = git.merge_branch(repo, "swarm/pg-abc", "main", set_aside=True)
    assert out["merged"] and out["setAside"] == ["worker.log"] and out["carried"] == ["start.sh"]
    assert Path(repo, "worker.log").read_text() == "the run's log\n"           # the run's version is kept
    assert Path(repo, "start.sh").read_text() == "run --debug\n"               # the unrelated edit is still there
    listed = git.git(repo, "stash", "list").stdout
    assert listed.count("\n") == 1 and "before merging swarm/pg-abc" in listed   # theirs, and only that file
    shown = git.git(repo, "stash", "show", "-p", "stash@{0}").stdout
    assert "+my log" in shown and "start.sh" not in shown


def test_a_merge_that_conflicts_puts_every_uncommitted_change_back(tmp_git_repo):
    repo = str(tmp_git_repo)
    _commit(repo, "worker.log", "old\n", "a log, tracked")
    _commit(repo, "start.sh", "run\n", "a script")
    wt = _run_branch(tmp_git_repo)
    _commit(wt, "README.md", "run side\n", "run edits readme")
    _commit(wt, "worker.log", "the run's log\n", "run rewrote the log")
    _commit(repo, "README.md", "main side\n", "main edits readme")
    Path(repo, "worker.log").write_text("my log\n")
    Path(repo, "start.sh").write_text("run --debug\n")
    before = _state(repo)
    with pytest.raises(ValueError, match="conflicts; nothing was changed"):
        git.merge_branch(repo, "swarm/pg-abc", "main", set_aside=True)
    assert _state(repo) == before
    assert Path(repo, "worker.log").read_text() == "my log\n" and Path(repo, "start.sh").read_text() == "run --debug\n"


def test_an_untracked_file_the_run_would_overwrite_refuses_the_merge_and_is_named(tmp_git_repo):
    repo = str(tmp_git_repo)
    _run_branch(tmp_git_repo)
    Path(repo, "db.py").write_text("my own db\n")               # untracked here, created by the run
    with pytest.raises(ValueError, match="(?s)git refused to merge .* nothing was changed: .*db.py"):
        git.merge_branch(repo, "swarm/pg-abc", "main")
    assert Path(repo, "db.py").read_text() == "my own db\n"


def test_merge_into_a_branch_nobody_has_checked_out_fast_forwards_or_merges_in_a_worktree_of_its_own(tmp_git_repo):
    """A pull request's branch is usually checked out nowhere. Once a branch that had moved on could only be refused
    ("has moved"), and the console's merge into a pull request's branch stopped on it (PR #4335)."""
    repo = str(tmp_git_repo)
    git.git(repo, "branch", "release")
    git.git(repo, "checkout", "-b", "elsewhere")
    _run_branch(tmp_git_repo)
    out = git.merge_branch(repo, "swarm/pg-abc", "release")
    assert out["fastForward"] and git.branch_summary(repo, "swarm/pg-abc", "release")["merged"]
    git.git(repo, "branch", "-f", "release", "main")
    _commit(repo, "other.txt", "x\n", "elsewhere moves")
    git.git(repo, "branch", "-f", "release", "elsewhere")
    before = git.git(repo, "worktree", "list").stdout
    out = git.merge_branch(repo, "swarm/pg-abc", "release")
    assert out["merged"] and not out["fastForward"]
    for tip in ("swarm/pg-abc", "elsewhere"):          # both lines are in it
        assert git.git(repo, "merge-base", "--is-ancestor", tip, "release", check=False).code == 0
    assert git.git(repo, "worktree", "list").stdout == before   # the scratch worktree is gone


def test_remote_info_names_a_github_remote_and_its_default_branch(tmp_git_repo):
    repo = str(tmp_git_repo)
    assert git.remote_info(repo) is None
    git.git(repo, "remote", "add", "origin", "git@github.com:acme/pg.git")
    git.git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert git.remote_info(repo) == {"name": "origin", "url": "git@github.com:acme/pg.git",
                                     "defaultBranch": "main", "github": "acme/pg"}



def test_ship_run_pushes_then_opens_the_pull_request_through_pr_create():
    w = json.loads((WORKFLOWS / "ship_run.json").read_text())
    # No model step: nothing in shipping reads a model policy.
    assert w["version"] == 1 and [t["name"] for t in w["tasks"]] == ["git_push", "pr_create"]

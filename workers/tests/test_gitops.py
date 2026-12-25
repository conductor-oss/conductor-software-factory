
from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from common import git
from gitops.tasks import git_push, pr_create


def _completed(result) -> bool:
    return result.status.value == "COMPLETED"


def _commit_file(repo: str, rel: str, content: str, message: str) -> None:
    (Path(repo) / rel).write_text(content)
    git.git(repo, "add", rel)
    git.git(repo, "commit", "-m", message)


def test_commit_always_returns_a_canonical_full_object_id(tmp_git_repo):
    repo = str(tmp_git_repo)
    (tmp_git_repo / "candidate.py").write_text("answer = 42\n")

    created = git.commit(repo, "create candidate")
    no_op = git.commit(repo, "nothing else to commit")

    assert created["commit"] == git.head(repo)
    assert len(created["commit"]) == 40
    assert no_op["commit"] == created["commit"]


def test_candidate_bound_push_uses_the_verified_sha_and_rejects_a_moved_branch(tmp_git_repo, tmp_path: Path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True, text=True)
    repo = str(tmp_git_repo)
    git.git(repo, "remote", "add", "origin", str(remote))
    candidate = git.head(repo)

    pushed = git.push(repo, branch_name="main", remote="origin", expected_head=candidate)

    assert pushed["candidateBound"] is True
    assert pushed["head"] == candidate
    assert git.git(str(remote), "rev-parse", "main").stdout.strip() == candidate
    assert git.git(repo, "rev-parse", "--abbrev-ref", "main@{upstream}").stdout.strip() == "origin/main"

    _commit_file(repo, "later.py", "value = 2\n", "move branch after verification")
    with pytest.raises(ValueError, match="moved after candidate verification"):
        git.push(repo, branch_name="main", remote="origin", expected_head=candidate)


def test_clone_can_use_a_clean_environment(monkeypatch):
    calls = []

    def fake_run(cmd, *, check, env=None, clean_env=False, **_kwargs):
        calls.append({"cmd": cmd, "check": check, "env": env, "clean_env": clean_env})
        return type("Result", (), {"stdout": "", "stderr": "", "code": 0})()

    monkeypatch.setattr("common.git.run", fake_run)
    monkeypatch.setattr("common.git._current_branch", lambda _repo: "main")
    monkeypatch.setattr("common.git.head", lambda _repo: "a" * 40)

    out = git.clone("/source", "/clone", no_local=True, env={"PATH": "/bin"}, clean_env=True)

    assert out["repoPath"] == "/clone"
    assert calls == [{"cmd": ["git", "clone", "--no-local", "/source", "/clone"],
                      "check": True, "env": {"PATH": "/bin"}, "clean_env": True}]


# --- core path 1: branch / worktree naming + placement ----------------------


def test_run_specific_branch_is_stable_per_run_and_unique_between_runs():
    first = git.run_specific_branch("harness/issue-132", "face0233-1111")
    second = git.run_specific_branch("harness/issue-132", "face0033-2222")

    assert first == "harness/issue-132-face0233"
    assert second == "harness/issue-132-face0033"
    assert first != second
    assert git.run_specific_branch(first, "face0233-1111") == first


# --- core path 2: merge_worktrees -------------------------------------------


# --- core path 3: reconcile_branch_drift (publish_verified_pr's branch-drift path) ---

def _clone_with_origin(source: Path, dest: Path) -> str:
    subprocess.run(["git", "clone", str(source), str(dest)], check=True, capture_output=True)
    git.git(str(dest), "config", "user.name", "Conductor Test")
    git.git(str(dest), "config", "user.email", "test@conductor.local")
    git.git(str(dest), "config", "commit.gpgsign", "false")
    return str(dest)


def test_within_write_roots_normalizes_like_the_agent_guard():
    assert git.within_write_roots("src/a.py", ["./src/a.py"])
    assert git.within_write_roots("src/a.py", ["."])
    assert git.within_write_roots("src/a.py", ["src/"])
    assert git.within_write_roots("./src/a.py", ["src"])
    assert not git.within_write_roots("srcx/a.py", ["src"])
    assert not git.within_write_roots("src/a.py", ["../src"])


def test_a_stacked_pull_requests_base_is_pushed_only_when_the_remote_lacks_it(tmp_git_repo, tmp_path: Path, monkeypatch,
                                                                              fake_task_input):
    """A follow-up's pull request goes into the branch it started from: one the remote does not have yet is pushed with
    the run's branch; one it has is left alone (it may have moved on there)."""
    import gitops.tasks as gt
    monkeypatch.setattr(gt.github, "ensure_git_auth", lambda: None)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True, text=True)
    repo = str(tmp_git_repo)
    git.git(repo, "remote", "add", "origin", str(remote))
    git.git(repo, "branch", "swarm/first-run")
    git.git(repo, "checkout", "-q", "-b", "swarm/follow-up")
    _commit_file(repo, "more.py", "more = 1\n", "the follow-up")
    result = git_push(fake_task_input({"repoPath": repo, "branch": "swarm/follow-up", "alsoPush": "swarm/first-run"}))
    assert _completed(result) and result.output_data["alsoPushed"] == "swarm/first-run"
    assert git.git(str(remote), "rev-parse", "swarm/first-run").stdout.strip()
    # The remote has it now: not pushed again.
    result = git_push(fake_task_input({"repoPath": repo, "branch": "swarm/follow-up", "alsoPush": "swarm/first-run"}))
    assert _completed(result) and "alsoPushed" not in result.output_data


def test_a_merge_into_a_branch_no_checkout_holds_that_moved_on_is_a_merge_commit_and_a_conflict_changes_nothing(tmp_git_repo):
    """The only answer used to be "check it out and merge there": the console's merge into a pull request's moved
    branch stopped on it."""
    repo = str(tmp_git_repo)
    base = git.head(repo)
    git.git(repo, "branch", "target")
    git.git(repo, "checkout", "-q", "-b", "work")
    _commit_file(repo, "work.py", "work = 1\n", "work")
    git.git(repo, "checkout", "-q", "target")
    _commit_file(repo, "other.py", "other = 1\n", "moved on")
    git.git(repo, "checkout", "-q", "-b", "elsewhere")  # nothing holds `target` now
    out = git.merge_branch(repo, "work", "target")
    assert out["merged"] and out["fastForward"] is False
    assert git.git(repo, "merge-base", "--is-ancestor", "work", "target", check=False).code == 0
    assert git.git(repo, "show", "target:other.py").stdout.strip() == "other = 1"
    # A conflicting merge changes nothing and says where.
    git.git(repo, "checkout", "-q", "-b", "clash", base)
    _commit_file(repo, "other.py", "other = 2\n", "clash")
    git.git(repo, "checkout", "-q", "elsewhere")
    before = git.git(repo, "rev-parse", "target").stdout.strip()
    with pytest.raises(ValueError, match="conflicts in other.py"):
        git.merge_branch(repo, "clash", "target")
    assert git.git(repo, "rev-parse", "target").stdout.strip() == before


def test_asking_whether_a_branch_holds_rebased_work_writes_nothing_into_the_repository(tmp_git_repo):
    """holds_work_of runs a three-way merge on run pages; the merged tree goes to a throwaway object directory."""
    repo = str(tmp_git_repo)
    git.git(repo, "switch", "-qc", "work")
    _commit_file(repo, "work.py", "work\n", "work")
    git.git(repo, "switch", "-q", "main")
    _commit_file(repo, "other.py", "other\n", "other")
    git.git(repo, "cherry-pick", "work")  # the same change, as another commit
    assert git.holds_work_of(repo, "work") == "rebased"
    git.git(repo, "switch", "-qc", "more", "work")
    _commit_file(repo, "more.py", "more\n", "a change main does not have")
    git.git(repo, "switch", "-q", "main")
    objects = git.git(repo, "count-objects", "-v").stdout
    assert git.holds_work_of(repo, "more") == ""  # its merge makes a tree no commit has
    assert git.git(repo, "count-objects", "-v").stdout == objects

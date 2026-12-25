"""The swarm's first step on a repository (repo_memory_read) makes a fresh directory a git repository."""
import os

import common  # noqa: F401 -- sys.path shim

from common import git


def test_a_program_in_a_fresh_directory_is_initialized_before_planning(tmp_path, fake_task_input):
    """Run edc1c893 was started on an empty directory: the planner failed four times on
    `git rev-parse HEAD` and the run ended before planning. The program's first step on the repo makes
    it a repository: an empty base commit, the directory's own files left exactly as they were."""
    from swarm.memory import repo_memory_read
    from common import git
    repo = tmp_path / "pg2"
    repo.mkdir()
    (repo / "notes.txt").write_text("keep me\n")
    out = repo_memory_read(fake_task_input(repoPath=str(repo))).output_data
    assert out["initializedRepo"] is True
    assert git.git(str(repo), "rev-parse", "--verify", "HEAD", check=False).code == 0
    assert (repo / "notes.txt").read_text() == "keep me\n"
    assert "notes.txt" in git.git(str(repo), "status", "--porcelain").stdout  # untouched, uncommitted
    assert repo_memory_read(fake_task_input(repoPath=str(repo))).output_data["initializedRepo"] is False


def _workflow(name):
    import json
    from pathlib import Path
    return json.loads((Path(__file__).resolve().parents[1] / "workflows" / f"{name}.json").read_text())



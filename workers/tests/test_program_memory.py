import os

import common  # noqa: F401 -- sys.path shim

from swarm.memory import repo_memory_read, repo_memory_write
from common import git, repo_memory


# ─────────────────────────── repo_memory decay (G5 / H10) ──────────────────────
def test_decay_invalidates_lessons_whose_refs_vanished(tmp_path):
    repo = str(tmp_path / "r")
    os.makedirs(repo)
    open(os.path.join(repo, "alive.py"), "w").close()
    mem = repo_memory.merge_lessons(repo_memory._default(), [
        {"text": "alive module", "refs": ["alive.py"], "confidence": "high"},
        {"text": "ghost module", "refs": ["gone.py"], "confidence": "high"},
        {"text": "opinion, no refs", "refs": []},
    ])
    decayed = repo_memory.decay_lessons(mem, repo)
    assert decayed["invalidated"] == 1
    live = {les["text"] for les in repo_memory.live_lessons(decayed["memory"])}
    assert "alive module" in live and "ghost module" not in live and "opinion, no refs" in live
    # The digest a next run sees contains the live lesson, not the stale one.
    dg = repo_memory.digest(decayed["memory"])
    assert "alive module" in dg and "ghost module" not in dg


def test_old_builds_can_finish_their_branch_write_while_new_builds_read_the_board(tmp_path, fake_task_input):
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    open(os.path.join(repo, "core.py"), "w").close()
    git.git(repo, "add", "-A"); git.git(repo, "commit", "-m", "base")

    # Run 1 persists a lesson about core.py (refs it).
    w = repo_memory_write(fake_task_input(repoPath=repo, lessons=[
        {"text": "core.py holds the registry", "refs": ["core.py"], "confidence": "high"}])).output_data
    assert w["written"] is True and w["lessons"] == 1
    assert os.path.exists(os.path.join(repo, repo_memory.MEMORY_PATH))

    assert w["commit"] == git.head(repo)
    # A new build uses the board. Only an execution with the old graph still calls the writer.
    r = repo_memory_read(fake_task_input(repoPath=repo)).output_data
    assert "core.py holds the registry" not in r["digest"]

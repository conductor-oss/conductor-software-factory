from __future__ import annotations

import json
import os
from pathlib import Path


WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"


def _load(name: str) -> dict:
    return json.loads((WORKFLOWS / f"{name}.json").read_text())


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _task(workflow: dict, ref: str) -> dict:
    return next(node for node in _walk(workflow)
                if node.get("taskReferenceName") == ref)


def test_transient_publication_workers_use_three_exponential_retries():
    for name in ("git_clone", "git_push", "pr_create"):
        definition = json.loads((WORKFLOWS / "taskdefs" / f"{name}.json").read_text())
        assert definition["retryCount"] >= 3
        assert definition["retryLogic"] == "EXPONENTIAL_BACKOFF"


# --- run a87e9ddb: a truncated `git status` hid six written files from the commit and the audit ---------

def test_harness_parsed_output_is_never_cut(tmp_path):
    """The check runner keeps a 1 MB tail of a check's log. The harness's own commands are parsed, so
    they are kept whole: a 2.8 MB `git status` cut to its tail lost every backend path (run a87e9ddb)."""
    from common import exec as exec_mod
    from common.check_execution import execute, inherited_environment
    script = "import sys; sys.stdout.write('x' * 2_500_000)"
    assert len(exec_mod.run(["python3", "-c", script], cwd=str(tmp_path)).stdout) == 2_500_000
    logged = execute(["python3", "-c", script], cwd=str(tmp_path), env=inherited_environment())
    assert logged.output_truncated and len(logged.stdout) == 1_000_000


def test_generated_directories_stay_out_of_gits_view(tmp_git_repo):
    """An empty frontend/.gitignore and a team's `npm install` put 15,000 untracked node_modules files in
    a shared tree (run a87e9ddb). The harness excludes generated directories itself; a tracked file under
    such a directory stays tracked."""
    from common import git
    (tmp_git_repo / "build").mkdir()
    (tmp_git_repo / "build" / "kept.txt").write_text("v1\n")
    git.git(str(tmp_git_repo), "add", "-f", "build/kept.txt")
    git.git(str(tmp_git_repo), "commit", "-m", "tracked build file")
    (tmp_git_repo / "frontend" / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_git_repo / "frontend" / "node_modules" / "pkg" / "index.js").write_text("x\n")
    (tmp_git_repo / "backend").mkdir()
    (tmp_git_repo / "backend" / "pom.xml").write_text("<project/>\n")
    (tmp_git_repo / "build" / "kept.txt").write_text("v2\n")
    git.exclude_generated(str(tmp_git_repo))
    assert git.status_files(str(tmp_git_repo)) == {"backend/pom.xml", "build/kept.txt"}


def test_rejected_paths_travel_as_a_count_and_a_sample(tmp_git_repo):
    """15,000 rejected node_modules paths rode in every attempt's output, joins copied them, and the team
    workflow passed Conductor's 10 MB payload limit (run a87e9ddb)."""
    from common import git
    from common.results import FIELD_BYTES_LIMIT, oversized_fields
    nm = tmp_git_repo / "node_modules"
    nm.mkdir()
    for n in range(50):
        (nm / f"f{n}.js").write_text("x\n")
    out = git.commit(str(tmp_git_repo), "nothing real")
    assert out["noOp"] and out["rejectedCount"] == 50 and len(out["rejectedPaths"]) == git.PATH_SAMPLE
    assert oversized_fields({"small": [1, 2], "big": "y" * (FIELD_BYTES_LIMIT + 1)}) == [
        {"field": "big", "bytes": FIELD_BYTES_LIMIT + 3}]



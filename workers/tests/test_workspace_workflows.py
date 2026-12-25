from __future__ import annotations

import json
from pathlib import Path


WF = Path(__file__).resolve().parents[1] / "workflows"
# The swarm works in a private clone (its agents' git data must sit inside their sandbox) and fetches
# its branch into the repository when it finishes: it owns a branch without the linked-worktree
# workspace contract.
CLONE_BRANCH_OWNERS = {"swarm"}


def _load(name: str) -> dict:
    return json.loads((WF / f"{name}.json").read_text())


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def test_a_clone_branch_owner_names_its_branch_after_the_run_and_hands_it_back():
    for name in CLONE_BRANCH_OWNERS:
        workflow = _load(name)
        setup = next(t for t in workflow["tasks"] if t["name"] == "swarm_setup")
        assert setup["inputParameters"]["runId"] == "${workflow.workflowId}"
        names = [t["name"] for t in workflow["tasks"]]
        # finish hands the branch back; only publication (push, pull request, CI) and the start of the run's
        # retrospective may follow it.
        assert "swarm_finish" in names
        assert set(names[names.index("swarm_finish") + 1:]) <= {"swarm_publish", "swarm_ci", "after_ci", "retrospective"}
        assert workflow["outputParameters"]["sourceHandoff"] == "${finish.output.sourceHandoff}"

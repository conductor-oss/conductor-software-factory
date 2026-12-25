"""Model-policy context must survive every orchestration boundary."""

import json
from pathlib import Path

from common.model_policy import select_role_tier


ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / "workers" / "workflows"
ENVELOPE = {
    "modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256",
    "modelsConfig", "modelOverrides",
}


def _walk(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _load(path: Path):
    return json.loads(path.read_text())


def test_every_coding_agent_receives_a_role_and_preflight_resolution():
    for path in sorted(WORKFLOWS.glob("*.json")):
        for task in _walk(_load(path)):
            if task.get("type") == "SIMPLE" and task.get("name") == "coding_agent":
                inputs = task["inputParameters"]
                # A swarm item's role comes from swarm_item_prep: "design" for a design item, else "code"
                # (tests/test_swarm_team.py); no other workflow picks a role at run time.
                assert inputs["modelRole"] in {"design", "plan", "code", "review", "judge"} or (
                    path.name == "swarm_item.json" and inputs["modelRole"] == "${prep.output.modelRole}")
                assert inputs["modelResolution"] == "${model_policy.output}"
                assert ENVELOPE <= set(inputs)


def test_subworkflows_and_started_workflows_forward_the_envelope():
    for path in sorted(WORKFLOWS.glob("*.json")):
        for task in _walk(_load(path)):
            if task.get("type") == "SUB_WORKFLOW":
                assert ENVELOPE <= set(task.get("inputParameters", {})), path.name
            if task.get("type") == "START_WORKFLOW":
                child = task["inputParameters"]["startWorkflow"]
                assert "version" not in child, path.name
                if path.stem == "factory_a2a_start":
                    # The native dispatcher forwards the entire validated factory launch payload.
                    assert child["input"] == "${workflow.input.settings}"
                else:
                    assert ENVELOPE <= set(child["input"]), path.name



import json
import shutil
from pathlib import Path

from mlpipeline import validate

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "mlpipeline"


def test_the_workflows_keep_the_templates_rules() -> None:
    assert validate.problems(ROOT, PACKAGE) == []


def test_a_register_task_outside_the_gate_and_a_timeout_are_named(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "workflows", tmp_path / "workflows")
    path = tmp_path / "workflows" / "ml_pipeline.json"
    workflow = json.loads(path.read_text())
    gate = next(t for t in workflow["tasks"] if t["type"] == "SWITCH")
    workflow["tasks"].append(gate["decisionCases"].pop("register")[0])
    path.write_text(json.dumps(workflow))
    definition = tmp_path / "workflows" / "tasks" / "ml_train.json"
    definition.write_text(json.dumps({**json.loads(definition.read_text()), "responseTimeoutSeconds": 3600}))
    found = "\n".join(validate.problems(tmp_path, PACKAGE))
    assert "ml_register must run only in the `register` case of a SWITCH" in found
    assert "ml_train.json: responseTimeoutSeconds must be 0" in found

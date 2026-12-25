import json
import shutil
from pathlib import Path

from pipeline import validate

ROOT = Path(__file__).resolve().parents[1]


def test_the_workflows_keep_the_templates_rules() -> None:
    assert validate.problems(ROOT, ROOT / "src" / "pipeline") == []


def test_a_timeout_a_missing_retry_and_an_unserved_task_are_named(tmp_path: Path) -> None:
    shutil.copytree(ROOT / "workflows", tmp_path / "workflows")
    definition = tmp_path / "workflows" / "tasks" / "orders_load.json"
    data = json.loads(definition.read_text())
    data.update(retryCount=0, timeoutSeconds=600)
    definition.write_text(json.dumps(data))
    workflow = tmp_path / "workflows" / "daily_orders.json"
    flow = json.loads(workflow.read_text())
    flow["tasks"].append({"name": "orders_extra", "taskReferenceName": "extra", "type": "SIMPLE"})
    workflow.write_text(json.dumps(flow))
    found = "\n".join(validate.problems(tmp_path, ROOT / "src" / "pipeline"))
    assert "orders_load.json: retryCount must be at least 1" in found
    assert "orders_load.json: timeoutSeconds must be 0" in found
    assert "orders_extra, which has no workflows/tasks/orders_extra.json" in found
    assert "orders_extra, which no worker in workers.py serves" in found

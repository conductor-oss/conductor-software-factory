"""Run against a local Conductor with measure v1 registered: workers/.venv/bin/python scripts/prove_targeted_repairs.py."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from common import blackboard, conductor_config, git
from conductor.client.http.api.task_resource_api import TaskResourceApi
from conductor.client.http.api_client import ApiClient
from swarm import measure


def main():
    domain = "proof-" + uuid.uuid4().hex[:12]
    api = TaskResourceApi(ApiClient(configuration=conductor_config.configuration_from_env()))
    with tempfile.TemporaryDirectory(prefix="targeted-repair-") as tmp:
        # The proof's worker and board are isolated from the operator's fleet.
        os.environ.update(FACTORY_STORAGE="files", SWARM_BLACKBOARD_DIR=tmp + "/board", STATE_DIR=tmp + "/state",
                          SWARM_MEASUREMENTS_DIR=tmp + "/measurements")
        root = Path(tmp) / "repo"
        git.ensure_ready(str(root))
        (root / ".cc").mkdir()
        log = Path(tmp) / "ran"
        for name in ("regression", "unrelated"):
            (root / f"{name}.test.cjs").write_text(
                f"const fs = require('node:fs'); fs.appendFileSync({json.dumps(str(log))}, '{name}\\n');\n"
                + ("require('node:assert/strict').equal(require('./price.cjs'), 12);\n"
                   if name == "regression" else "throw Error('unrelated sentinel');\n"))
        (root / "price.cjs").write_text("module.exports = 10;\n")
        check = {"id": "unit", "command": "node --test", "fixCommand": "node --test regression.test.cjs"}
        manifest = root / ".cc/checks.json"
        # The sentinel is part of the broad suite. A separately registered obligation
        # must be accounted for as well, even if the repair does not name it (below).
        manifest.write_text(json.dumps([check]))
        (root / ".cc-cache").mkdir(exist_ok=True)
        (root / ".cc-cache/targeted-repair").touch()
        (root / ".cc/build.json").write_text(json.dumps({"command": "node --test unrelated.test.cjs"}))
        blackboard.post_fact(domain, "harness", "swarm_round", {"round": 1, "compiled": True,
                             "items": [{"id": "repair-price", "kind": "fix", "fixes": ["unit"]}]})
        # Warm the isolated domain's poll records before the server assigns any work.
        workers = {name: getattr(measure, name) for name in (
            "measure_prepare", "measure_build", "check_run", "measure_alone", "measure_settle", "measure_finish")}
        for name in workers:
            api.poll(name, workerid=domain, domain=domain)

        def execute(label, stage="measure", previous=None):
            wid = conductor_config.api("POST", "/workflow", {"name": "measure", "taskToDomain": {"*": domain},
                "input": {"run": domain, "round": 1, "workdir": str(root), "label": label,
                          "stage": stage, "previous": previous or {}}})
            while True:
                wf = conductor_config.api("GET", f"/workflow/{wid}?includeTasks=true")
                if wf["status"] != "RUNNING":
                    assert wf["status"] == "COMPLETED", (wid, wf["status"])
                    output = wf["output"]
                    print(label, wid, output["summary"], flush=True)
                    return output
                pending = list(wf["tasks"])
                while pending:
                    task = pending.pop()
                    if task.get("subWorkflowId") and task["status"] == "IN_PROGRESS":
                        child = conductor_config.api("GET", f"/workflow/{task['subWorkflowId']}?includeTasks=true")
                        pending.extend(child["tasks"])
                    name = task["taskType"]
                    if name in workers and task["status"] == "SCHEDULED":
                        claimed = api.poll(name, workerid=domain, domain=domain)
                        if claimed and claimed.task_id:
                            # Fork siblings can be polled in any order.
                            assert claimed.workflow_instance_id == task["workflowInstanceId"]
                            api.update_task(workers[name](claimed))
                time.sleep(.15)

        # Prove the sentinel really fails when invoked, then observe the repair separately.
        control = subprocess.run(["node", "--test", "unrelated.test.cjs"], cwd=root, capture_output=True)
        assert control.returncode and log.read_text().splitlines() == ["unrelated"]
        log.unlink()
        red = execute("before fix")
        assert red["allGreen"] is False and log.read_text().splitlines() == ["regression"]
        (root / "price.cjs").write_text("module.exports = 12;\n")
        green = execute("after fix", previous=red)
        assert green["allGreen"] is True
        review = execute("post-review", "remeasure", green)
        assert review["allGreen"] is True and log.read_text().splitlines() == ["regression", "regression"]
        del check["fixCommand"]
        manifest.write_text(json.dumps([check]))
        missing = execute("missing selector", previous=review)
        assert missing["allGreen"] is False and "Test target unresolved" in missing["summary"]
        assert log.read_text().splitlines() == ["regression", "regression"]
        print("Target ran twice (red, green). Unrelated local tests during repair: 0.")
        check["fixCommand"] = "node --test regression.test.cjs"
        manifest.write_text(json.dumps([check, {"id": "other", "command": "node --test unrelated.test.cjs"}]))
        both = execute("additional mandatory check", previous=missing)
        assert not both["allGreen"] and any(r["id"] == "other" and r["exitCode"] for r in both["results"])
        assert "unrelated" in log.read_text().splitlines()[2:]


if __name__ == "__main__":
    main()

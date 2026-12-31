"""Check the Receipt Rollup evaluation from live Conductor records and its delivered Git commit."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from common import round_graph
from common.conductor_config import api


def verify(run_id):
    def execution(rid):
        return api("GET", "/workflow/" + rid)

    run = execution(run_id)
    assert run["status"] == "COMPLETED" and run["output"]["delivered"], run.get("reasonForIncompletion")
    tasks = {t["referenceTaskName"]: t for t in run["tasks"]}
    plans = [t for ref, t in tasks.items() if ref.startswith(("lead_plan__", "plan__"))]
    result = plans[-1]["outputData"]
    plan = result.get("result", result)["structured"]
    items = plan["items"]
    producers = [it for it in items if not it["dependsOn"]]
    assert len(items) == 3 and len(producers) == 2
    consumer, = [it for it in items if it["dependsOn"]]
    assert set(consumer["dependsOn"]) == {it["id"] for it in producers}
    assert tasks["authoring"]["outputData"]["authors"] == 0
    native = [t for t in run["tasks"] if t["taskType"] == "SUB_WORKFLOW" and
              t["taskDefName"] in round_graph.WORK_GRAPH_NAMES]
    if tasks["rounds"]["taskType"] == "DO_WHILE":
        link = native[-1]
        graph = execution(link["subWorkflowId"])
        assert graph["parentWorkflowId"] == run_id and graph["parentWorkflowTaskId"] == link["taskId"]
        assert tasks["rounds"]["endTime"] >= graph["endTime"]
    else:
        graph = execution(tasks["rounds"]["outputData"]["revisionWorkflow"])
    assert graph["status"] == "COMPLETED"
    assert all(t.get("domain") == run["taskToDomain"]["*"] for t in graph["tasks"] if t["taskType"] in
               ("coding_agent", "swarm_item_prep", "swarm_item_release", "check_run", "swarm_coder_evidence"))
    work = [t for t in graph["tasks"] if t["taskType"] == "coding_agent" and t["referenceTaskName"] != "architect_review"]
    starts = {t["inputData"]["feedbackItem"]: t for t in work}
    pair = [starts[it["id"]] for it in producers]
    assert max(t["startTime"] for t in pair) < min(t["endTime"] for t in pair)
    checks = [t for t in graph["tasks"] if t["taskType"] == "check_run"]
    passed = {t["inputData"]["group"]["workstream"]["id"]: t for t in checks if t["outputData"]["passed"]}
    assert set(passed) == set(starts)
    assert max(passed[it["id"]]["endTime"] for it in producers) <= starts[consumer["id"]]["startTime"]
    reviews = [t for t in run["tasks"] if t["referenceTaskName"].split("__")[0] == "architect_review"]
    if not reviews:
        reviews = [t for t in graph["tasks"] if t["referenceTaskName"] == "architect_review"]
    assert len(reviews) == 1 and reviews[0]["inputData"]["readOnlyVerdict"] is True
    assert max(t["endTime"] for t in passed.values()) <= reviews[0]["startTime"]
    assert reviews[0]["outputData"]["structured"]["delivered"] is True
    assert set(tasks["finish"]["outputData"]["passedChecks"]) == {
        cid for it in items for cid in it["checks"]}
    handoff = run["output"]["sourceHandoff"]
    with TemporaryDirectory() as folder:
        for filename in ("receipt_parser.py", "receipt_totals.py", "receipt_cli.py",
                         "test_parser.py", "test_totals.py", "test_cli.py"):
            content = subprocess.check_output(["git", "-C", handoff["repoPath"], "show", handoff["commit"] + ":" + filename])
            (Path(folder) / filename).write_bytes(content)
        def cli(stdin):
            return subprocess.run([sys.executable, "receipt_cli.py"], cwd=folder, input=stdin, text=True,
                                  capture_output=True, check=True).stdout
        assert json.loads(cli("food,120\nbooks,200\nfood,-20\n")) == {"food": 100, "books": 200}
        assert json.loads(cli("tools,-5\ntools,2\n")) == {"tools": -3}
        for invalid in [",100\n", "cat,1.5\n"]:
            result = subprocess.run([sys.executable, "receipt_cli.py"], cwd=folder,
                                    input=invalid, text=True, capture_output=True)
            assert result.returncode and not result.stdout.strip()
    # The 9f8e1eba execution retains only the last two planning iterations.
    # Count the completed loop, not just the task records Conductor kept.
    planning = tasks.get("planning") or {}
    passes = (planning.get("outputData") or {}).get("iteration") or planning.get("iteration") or len(plans)
    print(json.dumps({"run": run_id, "revision": graph["workflowId"], "seconds": (run["endTime"] - run["startTime"]) / 1000,
                      "spendUsd": run["output"]["spendUsd"], "planningPasses": passes, "checks": len(checks), "head": handoff["commit"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run_id")
    verify(parser.parse_args().run_id)

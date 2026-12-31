"""Audit an actual local Build v2 delivery, including restored harness files and owner test results."""
import argparse
import json
import subprocess
from urllib.parse import urlparse
from urllib.request import urlopen
from uuid import UUID

from common.conductor_config import api


def verify(run, expected, console):
    workflow = api("GET", f"/workflow/{run}")
    tasks = workflow["tasks"]
    output = workflow["output"]
    assert workflow["status"] == "COMPLETED" and output["delivered"] and output["delivery"]["delivered"]
    assert workflow["workflowName"] == "swarm_coder"
    stages = {t["referenceTaskName"]: t for t in tasks}
    assess = stages["assess"]
    assert stages["setup"]["endTime"] <= assess["startTime"] <= assess["endTime"] <= stages["plan"]["startTime"]
    change = assess["outputData"]["change"]
    assert change == output["changeAssessment"] == stages["plan"]["inputData"]["promptContext"]["specChoice"]
    assert change["action"] == expected == output["spec"]["action"]
    assert output["spec"]["kind"] == change["kind"]
    if expected == "UPDATE":
        assert change["contractChanges"]
        assert all(d["current"] != d["required"] and d["request"] for d in change["contractChanges"])
    else:
        assert not change.get("contractChanges")
    assert not assess["outputData"]["filesChangedTotal"]
    gates = [t for t in tasks if t["taskType"] == "swarm_formal" and t["status"] == "COMPLETED"]
    assert gates and gates[-1]["outputData"]["ok"]
    for t in tasks:
        if t["taskType"] in ("swarm_formal", "swarm_coder_assemble", "swarm_coder_sections"):
            assert t["inputData"]["assessment"] == change
    writers = [ref for ref in stages if ref.startswith(("model_tla", "model_openspec"))]
    setup = stages["setup"]["outputData"]
    if setup["specs"] != "auto":
        assert setup["specs"] == change["kind"]
    if setup["design"] != "auto":
        assert change["writeDesign"] == (setup["design"] == "always")
    repo = workflow["input"]["repoPath"]
    baseline = workflow["input"].get("restoreHarnessFrom") or setup["base"]
    head = output["head"]

    def tree(ref, *paths):
        return subprocess.check_output(["git", "-C", repo, "ls-tree", "-r", ref, "--", *paths])

    roots = (".cc/spec", ".cc/openspec")
    before, after = tree(baseline, *roots), tree(head, *roots)
    if expected in ("PRESERVE", "NONE"):
        assert not writers and before == after
        assert expected != "PRESERVE" or before
        for gate in gates:
            proof = gate["outputData"]
            assert not {"transitions", "states", "mutants", "requirements", "scenarios"} & proof.keys()
            assert "spec" not in proof["repairParts"]
    else:
        assert writers and after and before != after
        assert expected != "UPDATE" or before
        assert gates[-1]["outputData"].get("states") or gates[-1]["outputData"].get("requirements")
    if change["writeDesign"]:
        assert tree(head, "design/workstreams.md")
    else:
        assert tree(baseline, ".cc/design.md") == tree(head, ".cc/design.md")
        assert tree(setup["base"], "design/workstreams.md") == tree(head, "design/workstreams.md")

    children = [t["subWorkflowId"] for t in tasks if t["taskType"] == "SUB_WORKFLOW"
                and t["referenceTaskName"].startswith("graph__")]
    results = {}
    for child_id in children:
        child = api("GET", f"/workflow/{child_id}")
        assert child["status"] == "COMPLETED"
        for task in child["tasks"]:
            if task["taskType"] == "check_run":
                for row in task["outputData"]["results"]:
                    results[row["id"]] = row["exitCode"]
    assert children and child["output"]["allGreen"]
    obligations = set(stages["authoring"]["outputData"]["obligations"])
    assert obligations and obligations <= {name for name, code in results.items() if code == 0}, results
    with urlopen(f"{console.rstrip('/')}/api/board?run={run}") as response:
        nodes = {n["id"]: n for n in json.load(response)["runGraph"]["items"]}
    assert nodes["@flow/assess"]["result"] == expected
    assert nodes["@flow/plan"]["dependsOn"] == ["@flow/assess"]
    assert nodes["@flow/delivery"]["state"] == "done"
    if not writers:
        assert "@flow/section/spec" not in nodes
        assert not any(node["title"] == "Revise specification" for node in nodes.values())
    print(json.dumps(dict(run=str(run), action=expected, spec=change["kind"], writers=writers,
                          iterations=stages["planning"]["outputData"]["iteration"], children=children,
                          checks=results, head=head, seconds=(workflow["endTime"] - workflow["startTime"]) / 1000,
                          spendUsd=output["spendUsd"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=UUID)
    parser.add_argument("action", choices=["NONE", "PRESERVE", "CREATE", "UPDATE"])
    parser.add_argument("--console", default="http://localhost:8750")
    args = parser.parse_args()
    if urlparse(args.console).hostname not in ("localhost", "127.0.0.1", "::1"):
        parser.error("Use the local console serving the evaluation checkout.")
    verify(args.run, args.action, args.console)

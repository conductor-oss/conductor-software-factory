"""Reject dynamic operators in build definitions and optionally verify a live execution tree."""
import argparse
import json
from itertools import combinations
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / "workers" / "workflows"
FORBIDDEN = {"DYNAMIC", "FORK_JOIN_DYNAMIC"}


def nodes(tasks):
    for task in tasks:
        yield task
        for branch in [*task.get("forkTasks", []), *task.get("decisionCases", {}).values(),
                       task.get("defaultCase", []), task.get("loopOver", [])]:
            yield from nodes(branch)
        child = (task.get("subWorkflowParam") or {}).get("workflowDefinition")
        if isinstance(child, dict):
            yield from nodes(child["tasks"])


def check(task, source):
    if task.get("type") in FORBIDDEN:
        raise ValueError(f"{source} / {task['taskReferenceName']} uses {task['type']}")


def audit_source():
    pending = [path.stem for path in WORKFLOWS.glob("swarm_coder*.json")]
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        definition = json.loads((WORKFLOWS / (name + ".json")).read_text())
        for task in nodes(definition["tasks"]):
            check(task, name)
            if task["type"] == "SUB_WORKFLOW":
                pending.append(task["subWorkflowParam"]["name"])
            elif task["type"] == "START_WORKFLOW":
                pending.append(task["inputParameters"]["startWorkflow"]["name"])
    return sorted(seen)


def audit_execution(root, expect_parallel):
    from common.conductor_config import api, session
    connection = session()
    pending = [root]
    seen = set()
    families = {}
    overlaps = []
    while pending:
        run = pending.pop()
        if run in seen:
            continue
        seen.add(run)
        flow = api("GET", "/workflow/" + run, session_=connection)
        for task in nodes(flow["workflowDefinition"]["tasks"]):
            check(task, run)
        family = flow["parentWorkflowId"] if flow["workflowName"] == "swarm_coder_coding_loop" else run
        owners = families.setdefault(family, [])
        tasks = flow["tasks"]
        for task in tasks:
            check(task["workflowTask"], run)
            ref = task["referenceTaskName"]
            if task["taskType"] in FORBIDDEN:
                raise ValueError(f"{run} / {ref} executed {task['taskType']}")
            data = task["outputData"]
            generated = data.get("workflowDefinition")
            if isinstance(generated, dict):
                for step in nodes(generated["tasks"]):
                    check(step, f"{run} / {ref}")
            child = task.get("subWorkflowId")
            if task["taskType"] == "START_WORKFLOW":
                child = data.get("workflowId")
            if child:
                pending.append(child)
            if (task["taskType"] == "coding_agent" and ref.endswith("_work")
                    and data.get("status") == "success" and task.get("endTime")):
                owners.append(task)
        print(flow["workflowName"], run, flow["status"], len(tasks), "executed tasks")
        if run == root and expect_parallel and flow.get("output", {}).get("verdict") != "DELIVERED":
            raise ValueError("Expected a delivered build")
    for family, owners in families.items():
        for left, right in combinations(owners, 2):
            overlap = min(left["endTime"], right["endTime"]) - max(left["startTime"], right["startTime"])
            if overlap > 0:
                overlaps.append((family, left["referenceTaskName"], right["referenceTaskName"], overlap / 1000))
    for row in overlaps:
        print("Concurrent coding tasks (seconds)", *row)
    if expect_parallel and not overlaps:
        raise ValueError("No completed coding workstreams overlapped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execution", help="Read a Conductor execution and all children")
    parser.add_argument("--expect-parallel", action="store_true", help="Require a delivered build with concurrent coding")
    args = parser.parse_args()
    if args.expect_parallel and not args.execution:
        parser.error("--expect-parallel requires --execution")
    print("Source definitions checked:", ", ".join(audit_source()))
    if args.execution:
        audit_execution(args.execution, args.expect_parallel)

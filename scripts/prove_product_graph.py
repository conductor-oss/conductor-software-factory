#!/usr/bin/env python3
"""Exercise the production Product graph on Conductor. Signal only this replay's model-facing leaves."""
import argparse
import json
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from common.conductor_config import api
from swarm.tasks import _dispatch


def validate_charter_forks(sequence):
    """Every static fork owns the next join and that join consumes each complete branch once."""
    for index, task in enumerate(sequence):
        kind = task["type"]
        if kind == "FORK_JOIN":
            branches = task["forkTasks"]
            if len(branches) < 2 or not all(branches):
                raise ValueError(f"{task['taskReferenceName']} needs at least two nonempty branches")
            join = sequence[index + 1] if index + 1 < len(sequence) else {}
            tails = [branch[-1]["taskReferenceName"] for branch in branches]
            if (join.get("type") != "JOIN" or sorted(tails) != sorted(join.get("joinOn", []))
                    or len(set(tails)) != len(tails)):
                raise ValueError(f"{task['taskReferenceName']} must join its branch ends {tails}")
            for branch in branches:
                validate_charter_forks(branch)
        elif kind == "JOIN" and (index == 0 or sequence[index - 1]["type"] != "FORK_JOIN"):
            raise ValueError(f"Unpaired join {task['taskReferenceName']}")
        for branch in [*task.get("decisionCases", {}).values(), task.get("defaultCase", []), task.get("loopOver", [])]:
            if branch:
                validate_charter_forks(branch)


def proof(deps, exercise):
    items = [dict(id=k, flow="product", dependsOn=v) for k, v in deps.items()]
    output, _ = _dispatch(dict(flow="product", inlineWorkflow=True), items, 1, protect=False)
    definition = output["workflowDefinition"]
    validate_charter_forks(definition["tasks"])
    controls = []

    def instrument(sequence):
        for t in sequence:
            if t["name"] in ("swarm_item_build", "swarm_item"):
                # Keep the production subworkflow node and its inputs visible in the Conductor diagram.
                ref = t["taskReferenceName"]
                fixture = dict(name=t["name"], version=1, schemaVersion=2, tasks=[
                    dict(name="await_fixture", type="WAIT", taskReferenceName=ref,
                         inputParameters={"item": "${workflow.input.item}"})],
                    outputParameters={key: "${" + ref + ".output." + key + "}" for key in ("prep", "work")})
                t["subWorkflowParam"] = dict(name=t["name"], workflowDefinition=fixture)
            else:
                controls.append(t["type"])
                for branch in [*t.get("forkTasks", []), *t.get("decisionCases", {}).values(), t.get("defaultCase", [])]:
                    instrument(branch)
                if t["type"] == "SUB_WORKFLOW":
                    instrument(t["subWorkflowParam"]["workflowDefinition"]["tasks"])

    instrument(definition["tasks"])
    assert not {"DYNAMIC", "FORK_JOIN_DYNAMIC"}.intersection(controls)
    if exercise is saved_plan:
        assert definition["tasks"][0]["taskReferenceName"] == "item_contract_r1"
    parent = json.loads((Path(__file__).resolve().parents[1] / "workers/workflows/product.json").read_text())
    launch = next(t for t in parent["tasks"] if t["taskReferenceName"] == "rounds")["loopOver"][1]
    unpack = dict(name="inline", type="INLINE", taskReferenceName="dispatch",
                  inputParameters={"evaluatorType": "graaljs", "expression": "JSON.parse($.source)",
                                   "source": "${workflow.input.source}"})
    launch = {**launch, "subWorkflowParam": {**launch["subWorkflowParam"], "workflowDefinition": "${dispatch.output.result}"}}
    wrapper = dict(name="csf_prove_product_graph", version=1, schemaVersion=2, tasks=[unpack, launch])
    root = api("POST", "/workflow", dict(name=wrapper["name"], workflowDef=wrapper,
                                         input={"source": json.dumps(definition)}, taskToDomain={"*": "saturn"}))
    print(exercise.__name__, root, flush=True)

    def state():
        active, seen = {}, {}
        def visit(wid):
            run = api("GET", "/workflow/" + wid)
            for t in run["tasks"]:
                if t.get("subWorkflowId"):
                    visit(t["subWorkflowId"])
                if t["taskType"] == "WAIT":
                    key = (t["inputData"]["item"]["id"], t["referenceTaskName"])
                    assert key not in seen, key
                    seen[key] = t
                    if t["status"] == "IN_PROGRESS":
                        active[key] = t
            return run["status"]
        return visit(root), active, seen

    def await_state(expected, status="RUNNING"):
        until = time.monotonic() + 40
        while True:
            actual, active, seen = state()
            if actual == status and set(active) == set(expected):
                return active, seen
            if actual not in ("RUNNING", status) or time.monotonic() > until:
                raise AssertionError((root, status, expected, actual, list(active)))
            time.sleep(.15)

    def signal(key, done=True):
        t = state()[1][key]
        api("POST", "/tasks", dict(workflowInstanceId=t["workflowInstanceId"], taskId=t["taskId"], status="COMPLETED",
                                   outputData=dict(prep={"prepared": "yes"}, work={"structured": {"done": done}})))

    try:
        exercise(await_state, signal)
        child = api("GET", "/workflow/" + root)["tasks"][-1]["subWorkflowId"]
        print("  completed graph", child, flush=True)
    finally:
        if api("GET", "/workflow/" + root + "?includeTasks=false")["status"] == "RUNNING":
            api("DELETE", "/workflow/" + root + "?reason=Product%20graph%20replay%20finished")


def review(key):
    return key, f"item_{key}_r1"


def saved_plan(wait, finish):
    contract, personas, journeys, ux, roadmap = map(review, ("contract", "personas", "journeys", "ux-decisions", "roadmap"))
    wait([contract])
    finish(contract)
    wait([personas])
    finish(personas)
    wait([journeys, ux])
    finish(ux)
    wait([journeys])
    finish(journeys)
    wait([roadmap])
    finish(roadmap)
    _, seen = wait([], "COMPLETED")
    assert set(seen) == {contract, personas, journeys, ux, roadmap}


def crossing(wait, finish):
    a, b, x, y = map(review, ("a", "b", "x", "y"))
    wait([a, b])
    finish(a)
    wait([b])
    finish(b)
    wait([x, y])
    finish(x)
    wait([y])
    finish(y)
    wait([], "COMPLETED")


def empty(wait, finish):
    wait([], "COMPLETED")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Read the five-charter regression plan from a saved child execution")
    parser.add_argument("--validate-execution", metavar="ID", help="Validate fork/joins in a saved round graph")
    args = parser.parse_args()
    if args.validate_execution:
        definition = api("GET", "/workflow/" + args.validate_execution + "?includeTasks=false")["workflowDefinition"]
        validate_charter_forks(definition["tasks"])
        print(f"{args.validate_execution}: every fork joins all its branch ends")
        sys.exit(0)
    deps = {"contract": [], "personas": ["contract"], "journeys": ["contract", "personas"],
            "ux-decisions": ["contract", "personas"], "roadmap": ["contract", "journeys", "ux-decisions"]}
    if args.source:
        values = api("GET", "/workflow/" + args.source + "?includeTasks=false")["input"]
        saved = {v["item"]["id"]: v["item"]["dependsOn"] for v in values.values() if isinstance(v, dict) and "item" in v}
        assert saved == deps, saved
        deps = saved
    proof(deps, saved_plan)
    proof(dict(a=[], b=[], x=["a"], y=["a", "b"]), crossing)
    proof({}, empty)

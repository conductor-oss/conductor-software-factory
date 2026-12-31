"""Run the storefront dependency graph and inspect exactly which tasks Conductor releases."""
import argparse
import json
import time

from common import round_graph, worker_domain
from common.conductor_config import api
from swarm.coder_graph import compile_graph


PREREQUISITES = {
    "setup": [],
    "catalog-api": ["setup"],
    "auth-api": ["setup"],
    "cart-api": ["setup", "auth-api"],
    "order-checkout-api": ["setup", "cart-api", "auth-api"],
    "admin-api": ["setup", "auth-api"],
    "server-integration": ["catalog-api", "auth-api", "cart-api", "order-checkout-api", "admin-api"],
    "web-storefront": ["setup"],
    "web-account-checkout": ["setup", "web-storefront"],
    "web-integration": ["web-storefront", "web-account-checkout"],
}


def observe(uid, predicate):
    deadline = time.monotonic() + 30
    while True:
        workflow = api("GET", "/workflow/" + uid)
        if predicate(workflow):
            return workflow
        if workflow["status"] != "RUNNING" or time.monotonic() >= deadline:
            raise AssertionError((uid, workflow["status"], workflow.get("reasonForIncompletion"),
                                  [(t["referenceTaskName"], t["status"]) for t in workflow["tasks"]]))
        time.sleep(.1)


def prove(domain):
    parent = api("GET", "/metadata/workflow/swarm_coder?version=1")
    loop = next(task["loopOver"] for task in parent["tasks"] if task["taskReferenceName"] == "rounds")
    graph_call = next(task for task in loop if task["taskReferenceName"] == "graph")
    assert graph_call["type"] == "SUB_WORKFLOW"
    assert not any(task["type"] == "FORK_JOIN_DYNAMIC" for task in loop)
    # Signal fixture steps individually so a fast machine cannot conceal an unrelated wait.
    streams = [dict(id=name, dependsOn=deps, tasks=[
        dict(name=name, taskReferenceName=name, type="WAIT", inputParameters={})])
        for name, deps in PREREQUISITES.items()]
    definition = dict(name=round_graph.WORK_GRAPH, version=1, schemaVersion=2,
                      description="Storefront scheduling evaluation", tasks=compile_graph(streams))
    compiler = dict(type="INLINE", name="compile", taskReferenceName="compile", inputParameters={
        "definition": "${workflow.input.definition}", "expression": "JSON.parse($.definition)",
        "evaluatorType": "graaljs"})
    # Match the production compiler's output key at the parent/child boundary.
    from copy import deepcopy
    call = deepcopy(graph_call)
    call["subWorkflowParam"]["workflowDefinition"] = "${compile.output.result.workflowDefinition}"
    workflow = dict(name="csf_verify_storefront_dependencies", version=1, schemaVersion=2, tasks=[compiler, call])
    body = dict(name=workflow["name"], workflowDef=workflow,
                input={"definition": json.dumps({"workflowDefinition": definition})})
    uid = api("POST", "/workflow", worker_domain.start_body(body, domain))
    print("Parent", uid, flush=True)
    parent = observe(uid, lambda w: any(t.get("subWorkflowId") for t in w["tasks"]))
    child = next(t["subWorkflowId"] for t in parent["tasks"] if t.get("subWorkflowId"))
    print("Storefront graph", child, flush=True)
    finished = set()
    # Keep catalog pending while the other two branches progress to their join.
    order = ["setup", "auth-api", "cart-api", "web-storefront", "order-checkout-api", "admin-api",
             "web-account-checkout", "web-integration", "catalog-api", "server-integration"]
    for name in order:
        ready = {k for k, deps in PREREQUISITES.items() if k not in finished and finished.issuperset(deps)}
        def has_ready(w):
            active = {t["referenceTaskName"] for t in w["tasks"] if t["taskType"] == "WAIT"
                      and t["status"] == "IN_PROGRESS"}
            assert active <= ready, ("started before prerequisite", active - ready)
            return active == ready
        observe(child, has_ready)
        assert name in ready
        api("POST", f"/tasks/{child}/{name}/COMPLETED", {"workstream": name})
        print("Released", name, "with eligible work", sorted(ready), flush=True)
        finished.add(name)
    execution = observe(child, lambda w: w["status"] == "COMPLETED")
    observe(uid, lambda w: w["status"] == "COMPLETED")
    tasks = {t["referenceTaskName"]: t for t in execution["tasks"] if t["taskType"] == "WAIT"}
    assert set(tasks) == finished
    for name, deps in PREREQUISITES.items():
        assert all(tasks[name]["startTime"] >= tasks[dep]["endTime"] for dep in deps)
    assert tasks["cart-api"]["startTime"] < tasks["catalog-api"]["endTime"]
    assert tasks["web-integration"]["endTime"] <= tasks["catalog-api"]["endTime"]
    print("Verified all 19 dependencies and independent progress across all ten steps.", flush=True)


def prove_crossing(domain):
    needs = {"A": [], "B": [], "X": ["A"], "Y": ["A", "B"]}
    streams = [dict(id=name, dependsOn=parents, tasks=[
        dict(type="WAIT", name=name, taskReferenceName=name, inputParameters={})])
        for name, parents in needs.items()]
    graph = dict(name="csf_verify_crossing_dependencies", version=1, schemaVersion=2,
                 tasks=compile_graph(streams))
    uid = api("POST", "/workflow", worker_domain.start_body(
        dict(name=graph["name"], workflowDef=graph, input={}), domain))
    print("Crossing dependencies", uid, flush=True)
    def active(w):
        return {t["referenceTaskName"] for t in w["tasks"] if t["taskType"] == "WAIT"
                and t["status"] == "IN_PROGRESS"}
    for ready, name in (({"A","B"}, "A"), ({"X","B"}, "X"), ({"B"}, "B"), ({"Y"}, "Y")):
        observe(uid, lambda w: active(w) == ready)
        api("POST", f"/tasks/{uid}/{name}/COMPLETED", {"released":name})
    execution = observe(uid, lambda w:w["status"] == "COMPLETED")
    tasks = {t["referenceTaskName"]:t for t in execution["tasks"]}
    assert tasks["X"]["endTime"] <= tasks["B"]["endTime"] <= tasks["Y"]["startTime"]
    print("X finished while B was held. Y waited for both.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", default=worker_domain.local())
    domain = parser.parse_args().domain
    prove(domain)
    prove_crossing(domain)

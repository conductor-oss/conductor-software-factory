"""Exercise integration admission and its outcome in the execution loop on a live fleet.

An iteration's outcome admits integration only when every planned item is delivered. A failed
integration check returns its owner to the architect with the failure, and the iteration's
decision asks for another iteration. The integration check itself runs for real.
"""
import copy
import json
from pathlib import Path
import tempfile
from uuid import uuid4

from common import conductor_config, git, worker_domain
from prove_workstream_recovery import finish, start
from swarm.coder import _simple


def checkpoint(ref, stage, **params):
    return _simple("swarm_coder_checkpoint", ref,
                   dict(stage=stage, phase="execution", number=1, runId="${workflow.workflowId}", **params))


def execution(folder, domain, failing_component, failing_integration):
    work = str(folder)
    checks = [dict(id="assembled", file="test_join.py", command="python3 test_join.py", level="integration")]
    (folder / ".cc").mkdir()
    (folder / ".cc/checks.json").write_text(json.dumps(checks))
    (folder / "value.py").write_text(f"value = {0 if failing_integration else 1}\n")
    (folder / "test_join.py").write_text("from value import value\nassert value == 1, value\n")
    git.ensure_ready(work)
    items = [dict(id="value", title="Supply value", brief="Implement the value", owns=["value.py"], checks=[],
                  dependsOn=[], kind="implementation"),
             dict(id="joining", title="Verify assembled value", brief="Check the value", owns=["test_join.py"],
                  checks=["assembled"], dependsOn=["value"], kind="integration")]
    plan = {"items": items}
    # Controlled component evidence: both scheduling decisions without a model introducing a bug.
    component = dict(allGreen=not failing_component, tree=git.working_tree(work), deferred=[], results=[],
                     workstreamIds=["value", "joining"], reports=[
                         dict(item=i["id"], round=1, accepted=i["id"] != "value" or not failing_component,
                              summary="A controlled component result") for i in items])
    from swarm.coder import revision_graph
    inputs = dict(workdir=work, runId=str(uuid4()), round=1, baseTree=component["tree"], plan=plan,
                  parentIntegration=True, boundedPass=True, plannedChecks=["assembled"], contract={})
    definition, bindings = revision_graph(inputs, items, items, integration_stage=True)
    evidence = definition["tasks"][-1]["inputParameters"]
    evidence.update(itemIds=[], reports=component["reports"])
    definition["inputTemplate"] = bindings
    live = conductor_config.api("GET", "/metadata/workflow/swarm_coder?version=1")
    loop = next(t["loopOver"] for t in live["tasks"] if t["taskReferenceName"] == "rounds")
    nodes = {t["taskReferenceName"]: t for t in loop}
    common = dict(plan=plan, request="Exercise integration admission", workdir=work)
    outcome = checkpoint("outcome", "outcome", graph=component, requiresIntegration=True, **common)
    gate = copy.deepcopy(nodes["integration_if_ready"])
    call, after = gate["decisionCases"]["integrate"]
    call["subWorkflowParam"]["workflowDefinition"] = definition
    after["inputParameters"] = checkpoint("integration_outcome", "integration_outcome",
                                          graph="${integration.output}", **common)["inputParameters"]
    end = checkpoint("decision", "decision", requiresIntegration=True, opened=[], usedPasses=0, **common)
    wf = finish(start(dict(name="csf_verify_build_admission", version=1, schemaVersion=2,
                           tasks=[outcome, gate, end]), {}, domain))
    rows = {t["referenceTaskName"]: t for t in wf["tasks"]}
    assert ("integration" in rows) == (not failing_component)
    result = rows["decision"]["outputData"]
    if not failing_component:
        child = conductor_config.api("GET", "/workflow/" + rows["integration"]["subWorkflowId"])
        check = next(t for t in child["tasks"] if t["taskType"] == "check_run")
        assert check["startTime"] >= rows["outcome"]["endTime"]
        observed = check["outputData"]["results"][0]["outcome"]
        assert observed == ("ASSERTION_FAILED" if failing_integration else "PASS"), observed
    if failing_component or failing_integration:
        owner = "value" if failing_component else "joining"
        notes = {row["id"]: row for row in result["items"]}
        assert result["action"] == "retry" and set(notes) == {owner}, result
        assert notes[owner]["status"] == "not_delivered", notes
    else:
        assert result["action"] == "accepted" and result["delivered"], result
    print("component failure", failing_component, "integration failure", failing_integration,
          "decision", result["action"], "notes", [r["id"] for r in result["items"]], flush=True)


if __name__ == "__main__":
    for component, integration in ((True, False), (False, False), (False, True)):
        with tempfile.TemporaryDirectory(prefix="csf-build-contract-") as root:
            execution(Path(root), worker_domain.local(), component, integration)

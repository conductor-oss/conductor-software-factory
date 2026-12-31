"""Run the build's item, review routing and delivery bindings on disposable local Conductor."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workers"))
from common import blackboard, conductor_config, git, team_board
from conductor.client.http.api.task_resource_api import TaskResourceApi
from conductor.client.http.api_client import ApiClient
import swarm


def definition():
    build = json.loads((ROOT / "workers/workflows/swarm.json").read_text())
    top = {t["taskReferenceName"]: t for t in build["tasks"]}
    steps = {t["taskReferenceName"]: t for t in top["rounds"]["loopOver"]}
    # Start at the implementer's handoff. Supply a known reviewer response so the same
    # assertion, counterexample and gaps can be evaluated repeatedly on real measurements.
    data = {"workdir": "${workflow.input.workdir}", "runId": "${workflow.workflowId}", "round": 1,
            "itemId": "price", "item": "${workflow.input.item}", "work": "${workflow.input.work}"}
    graph = [
        {"name": "swarm_item_reviewing", "type": "SIMPLE", "taskReferenceName": "reviewing",
         "inputParameters": data},
        {"name": "swarm_item_release", "type": "SIMPLE", "taskReferenceName": "release",
         "inputParameters": {**data, "reviewing": "${reviewing.output.review}", "review": "${workflow.input.review}"}},
        top["initial_fold"], top["measure"],
        *(steps[k] for k in ("fold", "lead_review", "review_edits", "decide", "permissions", "gate_switch")),
        top["finish"]]
    for name in ("repair", "repairEvidence"):
        steps["fold"]["inputParameters"].pop(name)
    graph = json.loads(json.dumps(graph).replace("setup.output.", "workflow.input.")
                       .replace("intake.output.", "workflow.input.").replace("formal.output.", "workflow.input.")
                       .replace("authoring.output.obligations", "workflow.input.obligations")
                       .replace("lead_plan.output.result.structured.verification", "workflow.input.verification")
                       .replace("model_policy.output", "workflow.input.resolution")
                       .replace("memory_read.output.", "workflow.input.").replace("baseline.output", "workflow.input.baseline")
                       .replace('${rounds.output.iteration}', '1'))
    return {"name": "verification_evaluation", "version": 1, "schemaVersion": 2,
            "ownerEmail": "evaluation@example.org", "tasks": graph}


def main():
    url = urlsplit(os.environ.get("CONDUCTOR_SERVER_URL", ""))
    if url.hostname not in ("127.0.0.1", "localhost") or url.port in (None, 8080):
        raise SystemExit("Use a disposable local server on a separate port")
    domain = "proof-" + uuid.uuid4().hex[:12]
    api = TaskResourceApi(ApiClient(configuration=conductor_config.configuration_from_env()))
    graph = definition()
    conductor_config.api("PUT", "/metadata/workflow", [graph])
    workers = {key: getattr(swarm, key) for key in (
        "swarm_item_reviewing", "swarm_item_release", "swarm_round", "measure_prepare", "measure_build",
        "measure_settle", "measure_alone", "measure_finish", "check_run", "swarm_permissions", "swarm_verify_fork",
        "swarm_finish")}
    for key in workers:
        api.poll(key, workerid=domain, domain=domain)
    with tempfile.TemporaryDirectory(prefix="verification-") as tmp:
        os.environ.update(FACTORY_STORAGE="files", SWARM_BLACKBOARD_DIR=tmp + "/board", STATE_DIR=tmp + "/state",
                          SWARM_MEASUREMENTS_DIR=tmp + "/measurements")

        def observe(label, expected, *, wrong=False, weak=False, changed=False, missing=False, risk=None,
                    verifiers="auto", exception=False, accepted=True):
            repo, work = tmp + "/" + label, tmp + "/" + label + "-work"
            git.ensure_ready(repo)
            git.clone(repo, work)
            git.ensure_ready(work)
            git.git(work, "checkout", "-b", "candidate")
            root = Path(work)
            (root / ".cc/checks").mkdir(parents=True)
            script = ".cc/checks/price.cjs"
            check = {"id": "discount", "file": script, "command": "node " + script, "level": "unit"}
            (root / ".cc/checks.json").write_text(json.dumps([check]))
            (root / "price.cjs").write_text("module.exports = (n, member) => "
                                            + ("n" if wrong else "member ? n * 0.9 : n") + ";\n")
            log = Path(tmp) / (label + "-calls")
            assertion = "assert.equal(price(100, true), 90)"
            (root / script).write_text(
                "const price = require('../../price.cjs'), assert = require('node:assert/strict');\n"
                + f"require('node:fs').appendFileSync({json.dumps(str(log))}, '1');\n"
                + "assert.equal(price(100), 100);\n" + ("" if weak else assertion + ";\n"))
            item = {"id": "price", "title": "Apply the member discount", "kind": "feature", "checks": ["discount"]}
            review = {"accepted": accepted, "fixed": [], "notes": "Reviewed the membership condition.",
                      "coverage": {"discount": {"assertion": assertion, "counterexample": "Always full price"}}}
            inputs = {"repoPath": repo, "workdir": work, "branch": "candidate", "item": item, "maxRounds": 3,
                      "description": item["title"], "work": {"status": "success", "structured": {
                          "done": True, "summary": "Implemented price", "files": ["price.cjs"]}},
                      "review": {"structured": review}, "verifiers": verifiers,
                      "contract": {"requiredChecks": ["missing"] if missing else []}, "obligations": ["discount"],
                      "verification": {"focuses": ["seams", "security", "checks"], "risks": [risk] if risk else []}}
            wid = conductor_config.api("POST", "/workflow", {"name": graph["name"], "taskToDomain": {"*": domain},
                                                            "input": inputs})
            print(label, wid, flush=True)
            blackboard.post_fact(wid, "harness", "swarm_round", {"round": 1, "compiled": True, "items": [item]})
            team_board.post_item(wid, "architect", item)
            if exception:
                team_board.post_exception(wid, "review", "price", "conflict", "Two owners disagree on rounding")
            while True:
                wf = conductor_config.api("GET", f"/workflow/{wid}?includeTasks=true")
                tasks = {t["referenceTaskName"]: t for t in wf["tasks"]}
                scheduled = [k for k, t in tasks.items() if t["taskType"] == "coding_agent"]
                if scheduled or wf["status"] != "RUNNING":
                    assert wf["status"] in ("RUNNING", "COMPLETED"), wf.get("reasonForIncompletion")
                    decision = tasks["measure"]["outputData"]
                    print(" ", tasks["reviewing"]["outputData"]["review"], decision.get("reviewReason"),
                          scheduled or wf["status"], flush=True)
                    assert sorted(scheduled) == sorted(expected), (scheduled, expected)
                    assert tasks["reviewing"]["outputData"]["review"] == "run"
                    assert "remeasure" not in tasks
                    # A first failure can be confirmed alone by the existing measurement policy.
                    attempts = log.read_text()
                    assert attempts in (("1", "11") if wrong and not weak else ("1",)), attempts
                    if weak:
                        assert decision["allGreen"] and "cited assertion" in decision["reviewReason"]
                    facts = blackboard.read_facts(wid, kind="round_review")
                    assert facts[-1]["data"]["review"] == ("lead" if "evaluate" in expected else "none")
                    if scheduled:
                        # The scheduled agent is the observable result. Never answer on the agent's behalf.
                        conductor_config.api("DELETE", f"/workflow/{wid}?reason=Routing%20observed")
                    else:
                        assert tasks["decide"]["outputData"]["reviewSkipped"] is True
                        assert tasks["finish"]["outputData"]["delivered"] is True
                    return
                pending = list(wf["tasks"])
                while pending:
                    task = pending.pop()
                    if task.get("subWorkflowId") and task["status"] == "IN_PROGRESS":
                        sub = conductor_config.api("GET", f"/workflow/{task['subWorkflowId']}?includeTasks=true")
                        pending.extend(sub["tasks"])
                    key = task["taskType"]
                    if key in workers and task["status"] == "SCHEDULED":
                        claimed = api.poll(key, workerid=domain, domain=domain)
                        if claimed and claimed.task_id:
                            assert claimed.workflow_instance_id == task["workflowInstanceId"]
                            result = workers[key](claimed)
                            if changed and key == "swarm_item_release":
                                with (root / script).open("a") as f:
                                    f.write("// edited after review\n")
                            api.update_task(result)
                            assert "FAILED" not in str(result.status), (wid, key, result.reason_for_incompletion)
                time.sleep(.15)

        risk = {"focus": "security", "requirement": "Only members get a discount", "gap": "Forged membership input"}
        observe("ordinary", [])
        observe("weak", ["evaluate"], weak=True, wrong=True)
        observe("red", ["evaluate"], wrong=True)
        observe("edited", ["evaluate"], changed=True)
        observe("missing", ["evaluate"], missing=True)
        observe("conflict", ["evaluate"], exception=True)
        observe("rejected", ["evaluate"], accepted=False)
        observe("specific", ["verify_security"], risk=risk)
        observe("resolved", [], risk={**risk, "coveredBy": "discount"})
        observe("forced", ["verify_seams"], verifiers=1)
        observe("disabled", [], risk=risk, verifiers=0)


if __name__ == "__main__":
    main()

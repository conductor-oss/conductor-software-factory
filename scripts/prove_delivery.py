"""Exercise the build's real measurement and delivery tasks on a disposable local Conductor server."""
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
from common import conductor_config, git
from conductor.client.http.api.task_resource_api import TaskResourceApi
from conductor.client.http.api_client import ApiClient
from swarm import link, measure, tasks


def definition(name):
    build = json.loads((ROOT / "workers/workflows/swarm.json").read_text())
    by_ref = {t["taskReferenceName"]: t for t in build["tasks"]}
    measuring = {"name": "measure", "taskReferenceName": "measurement", "type": "SUB_WORKFLOW",
                 "subWorkflowParam": {"name": "measure", "version": 1},
                 "inputParameters": {"workdir": "${workflow.input.workdir}", "round": 1, "stage": "measure",
                                     "run": "${workflow.workflowId}", "label": "delivery evaluation"}}
    graph = [by_ref["intake"], measuring, *(by_ref[key] for key in ("finish", "publish", "ci", "after_ci", "delivery"))]
    # Supply the handoff that planning and implementation normally produce, then use the actual workflow bindings.
    graph = json.loads(json.dumps(graph).replace("setup.output.", "workflow.input.")
                       .replace("formal.output.", "workflow.input.").replace("rounds.output.", "workflow.input.")
                       .replace("workflow.variables.delivered", "measurement.output.allGreen")
                       .replace("authoring.output.obligations", "workflow.input.obligations"))
    return {"name": name, "version": 1, "schemaVersion": 2, "ownerEmail": "evaluation@example.org",
            "tasks": graph, "outputParameters": build["outputParameters"]}


def main():
    url = urlsplit(os.environ.get("CONDUCTOR_SERVER_URL", ""))
    if url.hostname not in ("127.0.0.1", "localhost") or url.port in (None, 8080):
        raise SystemExit("Set CONDUCTOR_SERVER_URL to a disposable local server on a separate port")
    name = "delivery_evaluation"
    domain = "proof-" + uuid.uuid4().hex[:12]
    api = TaskResourceApi(ApiClient(configuration=conductor_config.configuration_from_env()))
    workers = {n: getattr(measure, n) for n in ("measure_prepare", "measure_build", "check_run", "measure_alone",
                                               "measure_settle", "measure_finish")}
    workers.update(swarm_intake=link.swarm_intake, swarm_finish=tasks.swarm_finish, swarm_publish=link.swarm_publish,
                   swarm_ci=link.swarm_ci, swarm_delivery=link.swarm_delivery)
    for key in workers:
        api.poll(key, workerid=domain, domain=domain)
    conductor_config.api("PUT", "/metadata/workflow", [definition(name)])
    with tempfile.TemporaryDirectory(prefix="delivery-") as tmp:
        os.environ.update(FACTORY_STORAGE="files", SWARM_BLACKBOARD_DIR=tmp + "/board", STATE_DIR=tmp + "/state",
                          SWARM_MEASUREMENTS_DIR=tmp + "/measurements")
        repo, work = tmp + "/repo", tmp + "/work"
        git.ensure_ready(repo)
        git.clone(repo, work)
        git.ensure_ready(work)
        git.git(work, "checkout", "-b", "candidate")
        (Path(work) / ".cc").mkdir(exist_ok=True)
        (Path(work) / ".cc/checks.json").write_text(json.dumps([{"id": "probe", "command": "node probe.cjs"}]))
        (Path(work) / "probe.cjs").write_text("require('node:assert/strict').equal(6 * 7, 42)\n")

        def observe(label, expected, reason="", **options):
            wid = conductor_config.api("POST", "/workflow", {"name": name, "taskToDomain": {"*": domain},
                "input": {"repoPath": repo, "workdir": work, "description": label, "branch": "candidate",
                          "publish": "none", "obligations": ["probe"], **options}})
            while True:
                wf = conductor_config.api("GET", f"/workflow/{wid}?includeTasks=true")
                if wf["status"] != "RUNNING":
                    assert wf["status"] == "COMPLETED", (wid, wf.get("reasonForIncompletion"))
                    output = wf["output"]
                    result = output["delivery"]
                    print(label, wid, output["verdict"], result["reason"], flush=True)
                    assert result["delivered"] is output["delivered"] is expected
                    assert output["sourceHandoff"]["commit"] == output["head"]
                    assert output["verdict"] == ("DELIVERED" if expected else "INCOMPLETE")
                    assert reason in result["reason"] and result["checks"] == ["probe"], result
                    return result
                pending = list(wf["tasks"])
                while pending:
                    t = pending.pop()
                    if t.get("subWorkflowId") and t["status"] == "IN_PROGRESS":
                        sub = conductor_config.api("GET", f"/workflow/{t['subWorkflowId']}?includeTasks=true")
                        pending.extend(sub["tasks"])
                    key = t["taskType"]
                    if key in workers and t["status"] == "SCHEDULED":
                        claimed = api.poll(key, workerid=domain, domain=domain)
                        if claimed and claimed.task_id:
                            assert claimed.workflow_instance_id == t["workflowInstanceId"]
                            result = workers[key](claimed)
                            api.update_task(result)
                            assert "FAILED" not in str(result.status), (wid, key, result.reason_for_incompletion)
                time.sleep(.15)

        observe("local", True)
        observe("missing CI", False, "Publication required", requireCi=True)
        observe("missing check", False, "security", requiredChecks=["security"])
        observe("lost obligation", False, "integration", obligations=["probe", "integration"])

        # Prove the actual push with Git's pushInsteadOf directed to a disposable local bare
        # repository. Disallow every network transport even if the rewrite fails.
        endpoint = "https://git.example.invalid/demo/project.git"
        remote = tmp + "/remote.git"
        git.git(repo, "init", "--bare", remote)
        os.environ.update(GIT_CONFIG_GLOBAL=tmp + "/gitconfig", GIT_CONFIG_NOSYSTEM="1",
                          GIT_ALLOW_PROTOCOL="file", CSF_GIT_HOSTS=json.dumps({"git.example.invalid": "git"}))
        git.git(repo, "config", "--global", "url." + Path(remote).as_uri() + ".pushInsteadOf", endpoint)
        git.git(repo, "remote", "add", "origin", endpoint)
        git.ensure_ready(work)
        git.ensure_ready(repo)
        base = git.head(repo)
        result = observe("branch", True, publish="branch", base=base)
        pushed = git.git(remote, "rev-parse", "refs/heads/candidate").stdout.strip()
        assert pushed == result["publishedHead"] and result["localHead"] != pushed
        assert not git.git(remote, "ls-tree", "-r", "--name-only", pushed, ".cc").stdout
        assert git.git(remote, "show", pushed + ":probe.cjs").stdout == (Path(work) / "probe.cjs").read_text()


if __name__ == "__main__":
    main()

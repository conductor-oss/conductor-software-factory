"""Run live, disposable Conductor revisions on the configured worker domain.

The fixture supplies a finished work report. Real check_run tasks, release
decisions, durable holds, re-deliveries and the dependency edges are exercised.
No foreign repository, provider session, permission grant or publication.
"""
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from common import conductor_config, git, worker_domain
from swarm import coder

api = conductor_config.api


def start(definition, data, domain):
    wid = api("POST", "/workflow", dict(name=definition["name"], workflowDef=definition,
                                       input=data, taskToDomain={"*": domain}))
    print(definition["name"], wid, flush=True)
    return wid


def observe(wid):
    workflow = api("GET", "/workflow/" + wid)
    for task in workflow["tasks"]:
        if task.get("retried") or task.get("status") in ("FAILED", "TIMED_OUT", "FAILED_WITH_TERMINAL_ERROR"):
            raise RuntimeError((task["referenceTaskName"], task.get("reasonForIncompletion")))
    if workflow["status"] not in ("RUNNING", "COMPLETED"):
        raise RuntimeError(workflow.get("reasonForIncompletion"))
    return workflow


def finish(wid):
    while (workflow := observe(wid))["status"] != "COMPLETED":
        time.sleep(1)
    return workflow


def fixture(root, domain, legacy=False):
    work = str(root)
    (root / ".cc").mkdir(parents=True)
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    checks, items = [], []
    for name, script, parents in (
            ("producer", "from prerequisite import ready\nassert ready\n", []),
            ("consumer", "from prerequisite import ready\nassert ready is True\n", ["producer"]),
            ("sibling", "print('independent')\n", [])):
        path = name + ".py"
        (root / path).write_text(script)
        checks.append(dict(id=name, level="unit", file=path, command="python3 " + path))
        owns = [path] + (["prerequisite.py"] if name == "producer" else [])
        items.append(dict(id=name, title=name, kind="build", brief="Use the completed fixture.",
                          owns=owns, checks=[name], dependsOn=parents, rung=0))
    (root / ".cc/checks.json").write_text(json.dumps(checks))
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Prepare independent work and a missing dependency")
    run = str(uuid.uuid4())
    inputs = dict(workdir=work, runId=run, repoPath=work, round=1, ceilingUsd=1,
                  description="Exercise workstream recovery", branch="local", plan={"items": items},
                  review={"promptContext": {}}, plannedChecks=[c["id"] for c in checks], contract={}, target={})
    compiler = coder._simple("swarm_coder_graph", "compile", inputs)
    wf = finish(start(dict(name="csf_recovery_compile", version=1, schemaVersion=2, tasks=[compiler]), {}, domain))
    payload = wf["tasks"][-1]["outputData"]
    definition = payload["dynamicTasks"][0]["subWorkflowParam"]["workflowDefinition"]
    values = payload["dynamicTasksInput"]["graph"]
    definition["name"] = "csf_recovery_legacy" if legacy else "csf_recovery_live"
    # Explicitly reconstruct old serialized graphs for the compatibility
    # probes. Production emits only straight-line owner tasks.
    evidence = definition["tasks"][-1]["inputParameters"]
    evidence.pop("singlePass")
    for value in values.values():
        if not isinstance(value, dict):
            continue
        for item in (value, value.get("group", {}).get("workstream", {})):
            if item.pop("coderSinglePass", None):
                item["coderLocalLoop"] = True
    fork, join = definition["tasks"][:2]
    join["joinOn"] = []
    for branch in fork["forkTasks"]:
        loops = []
        for start_index in range(0, len(branch), 4):
            prep, author, check, release = branch[start_index:start_index+4]
            check["inputParameters"].pop("deferredBy", None)
            ref = release["taskReferenceName"]
            loops.append(dict(type="DO_WHILE", name="historic", taskReferenceName=ref.removesuffix("_release"),
                              inputParameters={}, loopOver=[prep, author, check, release],
                              loopCondition="(function(){var r=$." + ref +
                                            ";return r.again===true || r.recover===true;})();"))
        branch[:] = loops
        join["joinOn"].append(loops[-1]["taskReferenceName"])
    definition["outputParameters"] = {"green": coder._out("evidence", "allGreen")}
    for branch in definition["tasks"][0]["forkTasks"]:
        for loop in branch:
            prep, author, check, release = loop["loopOver"]
            assert author["type"] == "SIMPLE" and author["name"] == "coding_agent"
            assert "worker" not in author["inputParameters"] and "dynamicTaskNameParam" not in author
            assert "again===true" in loop["loopCondition"]
            ref = release["taskReferenceName"]
            if legacy:
                loop["loopCondition"] = "(function(){return $." + ref + ".accepted !== true;})();"
                release["inputParameters"]["item"] = prep["inputParameters"]["item"]
                release["inputParameters"].pop("claim")
                prep["inputParameters"].pop("binding")
                prep["inputParameters"].pop("predecessors")
                author["inputParameters"].update(templateKey="swarm_coder_work")
                author["inputParameters"].pop("claim")
            else:
                # Restore the already-issued runtime selector only in this
                # historical fixture. Its recheck must still resolve and resume.
                author.update(type="DYNAMIC", dynamicTaskNameParam="worker")
                author["inputParameters"]["worker"] = coder._out(prep["taskReferenceName"], "worker")
            # Substitute only the precommitted implementation. Exercise the
            # real resume worker (or its old static dispatch) on recovery.
            p = prep["taskReferenceName"]
            source = dict(type="SWITCH", name="source", taskReferenceName=p + "_source",
                          evaluatorType="value-param", expression="mode",
                          inputParameters={"mode": coder._out(p, "workstreamAction")},
                          decisionCases={"recheck": [author]}, defaultCase=[])
            report = dict(type="INLINE", name="report", taskReferenceName=p + "_report",
                          inputParameters=dict(mode=coder._out(p, "workstreamAction"), claim=coder._out(p, "claim"),
                                               live=coder._out(author["taskReferenceName"]), evaluatorType="graaljs",
                                               expression="(function(){if($.mode==='recheck')return $.live;"
                                               "return {status:'success',claim:$.claim,structured:{done:true,"
                                               "summary:'Committed fixture',files:[]}};})();"))
            loop["loopOver"][1:2] = [source, report]
            release["inputParameters"]["work"] = coder._out(p + "_report", "result")
    return definition, values


def exercise(root, domain, legacy):
    definition, values = fixture(root, domain, legacy)
    wid = start(definition, values, domain)
    while True:
        wf = observe(wid)
        tasks = wf["tasks"]
        releases = [t for t in tasks if t["taskType"] == "swarm_item_release"]
        assert not any("consumer_prep" in t["referenceTaskName"] for t in tasks)
        assert not any(t.get("iteration", 0) > 1 for t in tasks)
        holds = [t for t in releases if t["outputData"].get("action") == "held"]
        if holds and any(t["outputData"].get("accepted") for t in releases):
            break
        assert wf["status"] == "RUNNING"
        time.sleep(1)
    hold, = holds
    assert hold["outputData"]["owners"] == ["harness"]
    print("Held producer, completed sibling, consumer absent", wid, flush=True)
    # Wait through a real Conductor callback with unchanged inputs.
    (root / "unrelated.txt").write_text("unrelated\n")
    while True:
        wf = observe(wid)
        assert not any(t.get("iteration", 0) > 1 or "consumer_prep" in t["referenceTaskName"] for t in wf["tasks"])
        again = next(t for t in wf["tasks"] if t["taskId"] == hold["taskId"])
        if again["pollCount"] > hold["pollCount"] and again["updateTime"] > hold["updateTime"]:
            break
        time.sleep(1)
    (root / "prerequisite.py").write_text("ready = True\n")
    completed = finish(wid)
    releases = [t for t in completed["tasks"] if t["taskType"] == "swarm_item_release"]
    assert sorted(t["outputData"]["action"] for t in releases) == ["accepted"] * 3 + ["recheck"]
    assert all(t["outputData"]["attempt"] == 1 for t in releases)
    resume, = [t for t in completed["tasks"] if t["taskType"] in ("swarm_coder_resume", "coding_agent")]
    assert resume["taskType"] == ("coding_agent" if legacy else "swarm_coder_resume")
    assert resume["outputData"]["reused"] == "workstream implementation" and resume["outputData"]["costUsd"] == 0
    passed, = [t for t in releases if "producer" in t["referenceTaskName"] and t["outputData"]["accepted"]]
    consumer, = [t for t in completed["tasks"] if t["taskType"] == "swarm_item_prep"
                 and "consumer_prep" in t["referenceTaskName"]]
    assert consumer["scheduledTime"] >= passed["endTime"]
    assert completed["output"]["green"] is True, completed["output"]
    assert not git.git(str(root), "ls-files", "unrelated.txt").stdout
    print("Resumed after relevant change, dependency passed, green evidence", wid, flush=True)
    if not legacy:
        replan_evidence(root, domain, definition, values)


def replan_evidence(root, domain, definition, values):
    """A shared input changed after its owner passed. Its consumer tested the
    changed input, so only the owner's proof is stale at the handoff."""
    (root / "prerequisite.py").write_text("ready = bool(1)\n")
    consumer = next(loop for branch in definition["tasks"][0]["forkTasks"] for loop in branch
                    if "consumer" in loop["taskReferenceName"])
    check = next(t for t in consumer["loopOver"] if t["name"] == "check_run")
    evidence = definition["tasks"][-1]
    stale = finish(start(dict(name="csf_recovery_candidate", version=1, schemaVersion=2,
                              tasks=[check, evidence]), values, domain))
    result = stale["tasks"][-1]["outputData"]
    assert result["allGreen"] is False and result["missing"] == ["producer"], result
    inputs = dict(values, round=2, corrections=[dict(id="producer", brief="Restore missing evidence")])
    compiler = coder._simple("swarm_coder_graph", "compile", inputs)
    compiled = finish(start(dict(name="csf_recovery_replan", version=1, schemaVersion=2,
                                 tasks=[compiler]), {}, domain))["tasks"][-1]["outputData"]
    graph = compiled["dynamicTasks"][0]["subWorkflowParam"]["workflowDefinition"]
    payload = compiled["dynamicTasksInput"]["graph"]
    assert all(payload["item" + str(n)].get("evidenceOnly") for n in (0, 1))
    graph.update(name="csf_recovery_evidence", outputParameters={"green": coder._out("evidence", "allGreen")})
    assert graph["tasks"][-1]["name"] == "swarm_coder_evidence"
    replay = finish(start(graph, payload, domain))
    assert replay["output"]["green"] is True
    tasks = replay["tasks"]
    assert not any(t["taskType"] == "coding_agent" for t in tasks)
    resumed = [t for t in tasks if t["taskType"] == "swarm_coder_resume"]
    assert len(resumed) == 2
    assert all(t["workflowTask"]["type"] == "SIMPLE" and "worker" not in t["inputData"]
               and t["outputData"]["costUsd"] == 0 for t in resumed)
    rows = [t["outputData"]["results"][0] for t in tasks if t["taskType"] == "check_run"]
    assert {r["id"]: bool(r.get("reused")) for r in rows} == {"producer": False, "consumer": True}
    print("Stale evidence refreshed, current consumer reused, no coding sessions", replay["workflowId"], flush=True)


def workspace_lock(root, domain, missing=False):
    """A temporary dependency projection can prove behavior but cannot certify the lock."""
    work = str(root)
    (root / ".cc").mkdir(parents=True)
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    (root / "package.json").write_text(json.dumps(dict(private=True, workspaces=["packages/*"],
                                                            scripts={"test": "node entry.cjs"})))
    check = dict(id="workspace", file="entry.cjs", command="npm test" if missing else "node entry.cjs", level="unit")
    (root / ".cc/checks.json").write_text(json.dumps([check]))
    (root / "entry.cjs").write_text("require.resolve('@fixture/web/package.json')\n")
    lock = ["npm", "install", "--package-lock-only", "--ignore-scripts", "--offline", "--no-audit", "--no-fund"]
    for name in ("core", "web"):
        path = root / "packages" / name
        path.mkdir(parents=True)
        (path / "package.json").write_text(json.dumps(dict(name="@fixture/" + name, version="1.0.0")))
        if name == "core" and not missing:
            subprocess.run(lock, cwd=root, check=True)
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Second workspace added after the first lock")
    base = git.working_tree(work)
    item = dict(id="workspace", title="workspace", checks=[check["id"]], attempt=1, kind="build",
                owns=["package.json", "package-lock.json", "packages", "entry.cjs"],
                workstreamChecks=True, coderLocalLoop=True)
    run = str(uuid.uuid4())
    for synced in (False, True):
        if synced:
            subprocess.run(lock, cwd=root, check=True)
        group = dict(run=run, workstream=item, checks=[dict(check, n=1)], baseTree=base, inputPaths=item["owns"])
        common = dict(workdir=work, runId=run, round=1 + int(synced))
        work_report = dict(status="success", structured=dict(done=True, summary="Committed fixture", files=[]))
        steps = [coder._simple("check_run", "verify", dict(workdir=work, measurement="select", group=group)),
                 coder._simple("swarm_item_release", "release", dict(**common, item=item, work=work_report,
                                rung=0, ownChecks={"verify": coder._out("verify")})),
                 coder._simple("swarm_coder_evidence", "evidence", dict(**common, itemIds=[item["id"]],
                                baseTree=base, plannedChecks=[check["id"]], contract={}))]
        execution = finish(start(dict(name="csf_workspace_lock", version=1, schemaVersion=2,
                                      tasks=steps), {}, domain))
        evidence = execution["tasks"][-1]["outputData"]
        assert evidence["results"][0]["outcome"] == "PASS"
        assert evidence["allGreen"] is synced, evidence
        expected = ["packages/web/package.json"]
        if missing:
            expected = ["package.json", "packages/core/package.json", *expected]
            assert (root / "package-lock.json").exists() == synced
        assert evidence.get("unlockedWorkspaces", []) == ([] if synced else expected)
        print("Lock synchronized", synced, "handoff eligible", evidence["allGreen"], flush=True)


def competing_dispatch(root, domain):
    """Two independent graph deliveries race for one unchanged assignment."""
    graph, values = fixture(root, domain)
    prep = graph["tasks"][0]["forkTasks"][0][0]["loopOver"][0]
    definition = dict(name="csf_recovery_claim", version=1, schemaVersion=2, tasks=[prep])
    deliveries = [start(definition, values, domain) for _ in range(2)]
    try:
        while True:
            attempts = [observe(wid)["tasks"][0] for wid in deliveries]
            if all(t["outputData"].get("claim") for t in attempts):
                break
            time.sleep(1)
        winner, = [t for t in attempts if t["status"] == "COMPLETED"]
        held, = [t for t in attempts if t["outputData"].get("action") == "held"]
        assert winner["outputData"]["claim"] == held["outputData"]["claim"]
        assert winner["outputData"]["workstreamAction"] == "implement"
        assert "worker" not in held["outputData"]
        print("One claim, one dispatch, duplicate held", *deliveries, flush=True)
    finally:
        # The second synthetic delivery intentionally has no new inputs.
        for wid in deliveries:
            workflow = api("GET", "/workflow/" + wid)
            if workflow["status"] == "RUNNING" and workflow["workflowName"] == definition["name"]:
                api("DELETE", f"/workflow/{wid}?reason=Disposable+claim+evaluation+complete")


def _interrupt_coding(task):
    from swarm import coder_recovery
    def interrupted(active):
        Path(active.input_data["worktreePath"], "partial").write_text("first edit")
        os._exit(23)
    coder_recovery.invoke(task, interrupted)


def interrupted_redelivery():
    from unittest.mock import patch
    from conductor.client.http.models.task import Task
    from common.results import ok
    from swarm import coder_recovery
    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, STATE_DIR=root):
        run, claim = str(uuid.uuid4()), str(uuid.uuid4())
        inputs = dict(spendRunId=run, feedbackItem="backend", worktreePath=root,
                      templateKey="swarm_coder_work", claim=claim)
        task = Task(workflow_instance_id=run, task_id=str(uuid.uuid4()), input_data=inputs)
        slot = coder_recovery.slot(task)
        ticket = dict(mode="implement", item={"owns": ["partial"]}, claim=claim)
        with coder_recovery.record(run, "backend") as ledger:
            ledger.update(latest=slot, issued={slot: ticket}, claims={claim: slot})
        child = multiprocessing.get_context("spawn").Process(target=_interrupt_coding, args=(task,))
        child.start()
        child.join()
        assert child.exitcode == 23
        def finish(active):
            assert Path(root, "partial").read_text() == "first edit"
            return ok(active, {"status": "success"})
        def unexpected(active):
            raise AssertionError("unexpected second coding session")
        other = Task(workflow_instance_id=run, task_id=str(uuid.uuid4()), input_data=inputs.copy())
        assert coder_recovery.invoke(other, unexpected).output_data["action"] == "held"
        assert coder_recovery.invoke(task, finish).output_data["status"] == "success"
        assert coder_recovery.invoke(task, unexpected).output_data["reused"] == "dispatch receipt"


if __name__ == "__main__":
    interrupted_redelivery()
    domain = worker_domain.local()
    if not domain or domain not in worker_domain.online(api("GET", "/tasks/queue/polldata?taskType=swarm_item_release")):
        raise SystemExit("The configured worker domain must be online")
    with tempfile.TemporaryDirectory(prefix="csf-recovery-") as directory:
        for legacy in (False, True):
            exercise(Path(directory, "old" if legacy else "new"), domain, legacy)
        competing_dispatch(Path(directory, "claims"), domain)
        workspace_lock(Path(directory, "workspace"), domain)
        workspace_lock(Path(directory, "unlocked"), domain, missing=True)

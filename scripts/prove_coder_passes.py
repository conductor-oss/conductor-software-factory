"""Exercise the registered limits and terminal reports on the current Conductor fleet."""
import argparse
import copy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from common import blackboard, worker_domain
from common.conductor_config import api


def prove(phase, template, domain, *, valid=False):
    """valid: a plan the validator accepts but the reviewer keeps rejecting. Exhausting the
    three planning passes accepts it with its open findings instead of ending the run."""
    planning = phase == "planning"
    ref, decision, limit = ("planning","plan_decision",3) if planning else ("rounds","decision",5)
    defs = {t["taskReferenceName"]:t for t in template["tasks"]}
    loop = copy.deepcopy(defs[ref])
    final = next(t for t in loop["loopOver"] if t["taskReferenceName"] == decision)
    inputs = final["inputParameters"]
    if planning and valid:
        inputs.update(formal={"ok":True,"summary":"graph valid"}, packet={"action":"review","messages":[]},
                      verdict={"issues":[{"part":"graph","field":"ownership","reason":"Move the store test to its owner"}]},
                      revision="fixture")
    elif planning:
        inputs.update(formal={"ok":False,"feedback":"Missing ownership for example","repairParts":["graph"]},
                      packet={"action":"revise","messages":[]},verdict={},revision="fixture")
    else:
        inputs.update(requiresIntegration=False, opened=[], usedPasses=0)
    if not planning:
        # Every iteration records the same controlled evidence: one item fails and its dependent is skipped.
        graph = dict(tree="fixture", workstreamIds=["api", "consumer"], results=[], reports=[
            dict(item="api", accepted=False, status="incomplete", summary="api failed its check"),
            dict(item="consumer", accepted=False, status="deferred", summary="waiting for api")])
        plan = dict(items=[dict(id="api", dependsOn=[]), dict(id="consumer", dependsOn=["api"])])
        outcome = dict(type="SIMPLE", name="swarm_coder_checkpoint", taskReferenceName="outcome", inputParameters=dict(
            stage="outcome", phase="execution", runId="${workflow.workflowId}", number="${rounds.output.iteration}",
            plan=plan, graph=graph, requiresIntegration=False))
        loop["loopOver"]=[outcome, final]
    if planning:
        loop["loopOver"]=[final]
    definition=dict(name="csf_prove_"+ref+("_valid" if valid else "")+"_limit",version=1,schemaVersion=2,
                    tasks=[loop,defs["planning_result" if planning else "execution_result"]])
    run=api("POST","/workflow",dict(name=definition["name"],workflowDef=definition,input={},taskToDomain={"*":domain}))
    print(phase,run,flush=True)
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        w=api("GET","/workflow/"+run)
        if w["status"]!="RUNNING":
            break
        time.sleep(.3)
    got=[t for t in w["tasks"] if t["referenceTaskName"].startswith(decision+"__")]
    assert max(t["iteration"] for t in got)==limit,[(t["referenceTaskName"],t["status"]) for t in w["tasks"]]
    if valid:
        last = max(got, key=lambda t: t["iteration"])["outputData"]
        assert w["status"]=="COMPLETED" and last["action"]=="accepted" and last["openFindings"], last
        assert not any(t["referenceTaskName"].startswith("end_planning_result") for t in w["tasks"])
        print(limit,"passes, accepted with",len(last["openFindings"]),"open finding(s)",flush=True)
        return
    assert w["status"]=="COMPLETED" and w["output"]["verdict"]=="INCOMPLETE",w["output"]
    assert sorted(w["output"]["passes"])==[phase+"-"+str(n) for n in range(1,limit+1)]
    if not planning:
        notes = {row["id"]: row["status"] for row in w["output"]["passes"][f"execution-{limit}"]["items"]}
        assert notes == {"api": "not_delivered", "consumer": "skipped"}, notes
    assert len(blackboard.read_facts(run,kind="build_pass"))==limit
    print(limit,"passes,",w["output"]["verdict"],flush=True)


def _fixture_repo(folder, ids):
    from common import git
    work = Path(folder)
    (work / ".cc").mkdir()
    checks = [dict(id=f"test_{n}", file=f"test_{n}.py", command=f"python3 test_{n}.py", level="unit") for n in ids]
    (work / ".cc/checks.json").write_text(__import__("json").dumps(checks))
    for n in ids:
        (work / f"{n}.py").write_text(f"VALUE = '{n}'\n")
        (work / f"test_{n}.py").write_text(f"import {n}\nassert {n}.VALUE == '{n}'\n")
    (work / "shared.py").write_text("LEFTOVER = True\n")
    git.ensure_ready(str(work))
    return checks


def prove_replan(domain):
    """a fails, x, y and z are skipped. An invalid replan is corrected once, then the next
    iteration's graph re-adds the whole chain, each item with its own attempt loop."""
    ids = ["a", "x", "y", "z"]
    deps = {"a": [], "x": ["a"], "y": ["x"], "z": ["x"]}
    with tempfile.TemporaryDirectory() as folder:
        _fixture_repo(folder, ids)
        items = [dict(id=n, title=f"Item {n}", brief=f"Implement {n}.", kind="implementation", rung=0,
                      dependsOn=deps[n], owns=[f"{n}.py", f"test_{n}.py"], checks=[f"test_{n}"]) for n in ids]
        plan = dict(items=items, checks=[])
        graph = dict(tree="fixture", workstreamIds=ids, results=[], reports=[
            dict(item="a", accepted=False, status="incomplete", summary="a.py imports shared.py, which no item owns")] + [
            dict(item=n, accepted=False, status="deferred", summary="waiting") for n in ids[1:]])
        common = dict(phase="execution", runId="${workflow.workflowId}", workdir=folder, request="Build the chain", plan=plan)

        def checkpoint(ref, **inputs):
            return dict(type="SIMPLE", name="swarm_coder_checkpoint", taskReferenceName=ref,
                        inputParameters={**common, **inputs})
        empty = dict(items=[], checks=[], retireChecks=[], reopen=[], retire=[], addressed=[], assessment="No change")
        fixed = dict(empty, assessment="Give a the leftover file it depends on.",
                     items=[dict(items[0], brief="Implement a. It owns shared.py and removes its use.",
                                 owns=["a.py", "test_a.py", "shared.py"])])
        steps = [
            checkpoint("outcome", stage="outcome", number=1, graph=graph, requiresIntegration=False),
            checkpoint("replan_check", stage="replan_check", number=2, verdict=empty),
            checkpoint("replan_final", stage="replan_final", number=2, verdict=fixed),
            dict(type="SIMPLE", name="swarm_coder_graph", taskReferenceName="compile",
                 inputParameters=dict(workdir=folder, runId="${workflow.workflowId}", round=2, plan=plan,
                                      boundedPass=True, codingLoops=True, inlineWorkflow=True))]
        definition = dict(name="csf_verify_replan", version=1, schemaVersion=2, tasks=steps)
        uid = api("POST", "/workflow", worker_domain.start_body(dict(name=definition["name"], workflowDef=definition,
                                                                     input={}), domain))
        print("Replan", uid, flush=True)
        while (workflow := api("GET", "/workflow/" + uid))["status"] == "RUNNING":
            time.sleep(.5)
        assert workflow["status"] == "COMPLETED", workflow.get("reasonForIncompletion")
        tasks = {t["referenceTaskName"]: t["outputData"] for t in workflow["tasks"]}
        assert tasks["outcome"]["notDelivered"] == ["a"] and tasks["outcome"]["skipped"] == ["x", "y", "z"]
        first = tasks["replan_check"]
        assert first["route"] == "revise" and any("a" in p and "unfinished" in p for p in first["problems"]), first
        assert tasks["replan_final"]["route"] == "ready", tasks["replan_final"]
        compiled = tasks["compile"]["workflowDefinition"]
        text = __import__("json").dumps(compiled)
        loops = [t for t in _walk(compiled["tasks"]) if t.get("type") == "SUB_WORKFLOW"]
        owners = [t["taskReferenceName"] for t in loops]
        assert len(owners) == 4, owners
        for t in loops:
            body = t["subWorkflowParam"]["workflowDefinition"]["tasks"]
            assert body[0]["type"] == "DO_WHILE" and "l.iteration<3" in body[0]["loopCondition"], body[0]
        order = [t["taskReferenceName"] for t in compiled["tasks"] if t["type"] != "JOIN"]
        print("Outcome: not delivered a, skipped x y z. First replan:", first["problems"][0][:90], flush=True)
        print("Iteration 2 graph:", order, "| attempt loops on", owners, flush=True)
        assert "shared.py" in text and "a.py imports shared.py" in text, "replanned item a lacks its fix or note"


def _walk(nodes):
    for node in nodes:
        yield node
        for branch in node.get("forkTasks") or []:
            yield from _walk(branch)


def replay_planning(run, number, domain):
    """Reproduce a saved graph correction in a new run namespace and local checkout."""
    original = api("GET", "/workflow/" + run)
    ref = "sections__" + str(number)
    previous = next(task for task in original["tasks"] if task["referenceTaskName"] == ref)
    old_jobs = previous["outputData"]["jobs"]
    if "graph" not in old_jobs.values():
        raise ValueError("Select a pass that dispatched a graph correction")
    inputs = dict(previous["inputData"])
    lead = next(task for task in original["tasks"] if task["referenceTaskName"] == "lead_plan__" + str(number))
    answer = next(v["structured"] for k, v in lead["inputData"]["parts"].items()
                  if k == "correct_graph" or k.startswith("correct_graph__"))
    scratch = str(uuid.uuid4())
    revision = "/" + inputs["revision"]
    store = blackboard.backend_from_env()
    saved_plan = store.get("coder-plans/" + inputs["runId"] + revision)
    if not saved_plan:
        raise ValueError("The selected plan revision is unavailable on this fleet")
    store.put("coder-plans/" + scratch + revision, saved_plan)
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder, "repo")
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", inputs["workdir"], work], check=True)
        source = Path(inputs["workdir"], ".cc")
        if source.is_dir():
            shutil.copytree(source, work / ".cc", dirs_exist_ok=True, symlinks=True)
        authors = {"human:evaluator", "agent:supervisor"}
        for author in sorted(authors):
            blackboard.post_fact(scratch, author, "message", {
                "from": author, "to": "all", "body": "Preserve the specified requirements."})
        inputs.update(workdir=str(work), runId=scratch, inlineWorkflow=True, steering="${messages.output.messages}")
        definition = dict(name="csf_verify_planning_dispatch", version=1, schemaVersion=2, tasks=[
            dict(type="SIMPLE", name="swarm_coder_checkpoint", taskReferenceName="messages",
                 inputParameters=dict(stage="plan_messages", runId=scratch, number=1,
                                      phase="planning", workdir=str(work))),
            dict(type="SIMPLE", name="swarm_coder_sections", taskReferenceName="parts", inputParameters=inputs),
            # The plan graph runs this after its correction. Replay it with the saved answer.
            dict(type="SIMPLE", name="swarm_coder_sections", taskReferenceName="details", inputParameters=dict(
                stage="details", request="${parts.output.workflowDefinition.inputTemplate.sectionsRequest}",
                graphAnswer=answer))])
        body = dict(name=definition["name"], workflowDef=definition, input={})
        execution = api("POST", "/workflow", worker_domain.start_body(body, domain))
        print("Planning dispatch", execution, flush=True)
        while True:
            result = api("GET", "/workflow/" + execution)
            if result["status"] != "RUNNING":
                break
            time.sleep(.5)
        assert result["status"] == "COMPLETED", result.get("reasonForIncompletion")
        checkpoint, dispatch, details = result["tasks"]
        assert {m["by"] for m in checkpoint["outputData"]["messages"]} == authors
        assert dispatch["inputData"]["steering"] == checkpoint["outputData"]["messages"]
        # The correction runs first. Owners are specified against the corrected graph.
        output = dispatch["outputData"]
        assert list(output["jobs"].values()) == ["graph"], output["jobs"]
        steps = output["workflowDefinition"]["tasks"]
        assert [(t["taskReferenceName"], t["type"]) for t in steps] == [
            ("correct_graph", "SIMPLE"), ("details", "SIMPLE"), ("detail_parts", "SUB_WORKFLOW")]
        after = details["outputData"]
        tasks = after["workflowDefinition"]["tasks"]
        branches = tasks[0]["forkTasks"] if tasks[0]["type"] == "FORK_JOIN" else [[tasks[0]]]
        refs = set(after["jobs"])
        assert {b[0]["taskReferenceName"] for b in branches} == refs == set(
            after["workflowDefinition"]["outputParameters"]["parts"])
        jobs = set(after["jobs"].values())
        assert jobs and all(job.startswith("owner/") or job == "spec" for job in jobs), jobs
        print("Previously scheduled:", sorted(old_jobs.values()), flush=True)
        print("Now scheduled: graph, then", sorted(jobs), flush=True)


def replay_breakdown(run, domain):
    """Break a past run's accepted plan into tasks on a scratch copy, with real architect sessions.

    Schedules the registered breakdown, task_parts and task_graph steps and the first compile.
    Reports each workstream's tasks, the dependency levels and what the compiled graph runs.
    """
    import json
    from graphlib import TopologicalSorter
    original = api("GET", "/workflow/" + run)
    done = {t["referenceTaskName"]: t for t in original["tasks"] if t["status"] == "COMPLETED"}
    lead = max((t for ref, t in done.items() if ref.startswith("lead_plan")), key=lambda t: t["endTime"])
    plan, revision = lead["outputData"]["result"]["structured"], lead["outputData"]["revision"]
    source = done["setup"]["outputData"]["workdir"]
    scratch = str(uuid.uuid4())
    store = blackboard.backend_from_env()
    saved = store.get(f"coder-plans/{original['workflowId']}/{revision}")
    if saved:
        store.put(f"coder-plans/{scratch}/{revision}", saved)
    live = api("GET", "/metadata/workflow/swarm_coder?version=1")
    nodes = {t["taskReferenceName"]: copy.deepcopy(t) for t in live["tasks"]}
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder, "repo")
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", source, work], check=True)
        if Path(source, ".cc").is_dir():
            shutil.copytree(Path(source, ".cc"), work / ".cc", dirs_exist_ok=True, symlinks=True)
        fixed = dict(runId=scratch, workdir=str(work), plan=plan, request=original["input"].get("description") or "",
                     revision=revision, modelResolution=done["model_policy"]["outputData"],
                     skills=(done["assess"]["outputData"] or {}).get("skills"))
        steps = []
        for ref in ("breakdown", "task_parts", "task_graph"):
            node = nodes[ref]
            node["inputParameters"] = {k: fixed.get(k, v) for k, v in node["inputParameters"].items()}
            steps.append(node)
        steps.append(dict(type="SIMPLE", name="swarm_coder_graph", taskReferenceName="compile", inputParameters=dict(
            workdir=str(work), runId=scratch, round=1, plan=plan, boundedPass=True, codingLoops=True,
            inlineWorkflow=True, parentIntegration=True, plannedChecks=[], contract={})))
        definition = dict(name="csf_verify_task_breakdown", version=1, schemaVersion=2, tasks=steps)
        uid = api("POST", "/workflow", worker_domain.start_body(dict(name=definition["name"], workflowDef=definition,
                                                                     input={}), domain))
        print("Task breakdown", uid, flush=True)
        while (workflow := api("GET", "/workflow/" + uid))["status"] == "RUNNING":
            time.sleep(2)
        assert workflow["status"] == "COMPLETED", workflow.get("reasonForIncompletion")
        tasks = {t["referenceTaskName"]: t for t in workflow["tasks"]}
        sessions = api("GET", "/workflow/" + tasks["task_parts"]["subWorkflowId"])["tasks"]
        agents = [t for t in sessions if t["taskType"] == "coding_agent"]
        if agents:
            print("Architect sessions:", len(agents), "| started within",
                  round((max(t["startTime"] for t in agents) - min(t["startTime"] for t in agents)) / 1000, 1),
                  "s | each took", [round((t["endTime"] - t["startTime"]) / 1000) for t in agents], "s", flush=True)
        out = tasks["task_graph"]["outputData"]
        print("Workstreams in the plan:", [(it["id"], len(it["owns"])) for it in plan["items"]])
        print("Broken down:", out["brokenDown"], "| kept whole:", out["keptWhole"])
        graph = out["graph"]
        order = TopologicalSorter(graph)
        order.prepare()
        level = 0
        while order.is_active():
            ready = sorted(order.get_ready())
            level += 1
            print(f"  level {level}:", ready)
            order.done(*ready)
        compiled = tasks["compile"]["outputData"]["workflowDefinition"]
        loops = [t for t in _walk(compiled["tasks"]) if t.get("type") == "SUB_WORKFLOW"]
        assert len(loops) == out["tasks"], (len(loops), out["tasks"])
        looped = sum(t["subWorkflowParam"]["workflowDefinition"]["tasks"][0]["type"] == "DO_WHILE" for t in loops)
        print("Compiled graph:", len(loops), "task workflows for", out["tasks"], "tasks,", looped,
              "with a build, test and review loop", flush=True)
        final = json.loads(Path(work, ".cc/checks.json").read_text())
        print("Registered checks:", len(final), flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay-planning", metavar="RUN_ID")
    parser.add_argument("--pass-number", type=int, default=2)
    parser.add_argument("--replay-breakdown", metavar="RUN_ID")
    args = parser.parse_args()
    domain=worker_domain.local()
    live=api("GET","/metadata/workflow/swarm_coder?version=1")
    assert domain and domain in worker_domain.online(api("GET","/tasks/queue/polldata?taskType=swarm_coder_checkpoint"))
    if args.replay_breakdown:
        replay_breakdown(args.replay_breakdown, domain)
    elif args.replay_planning:
        replay_planning(args.replay_planning, args.pass_number, domain)
    else:
        for name in ("planning", "execution"):
            prove(name, live, domain)
        prove("planning", live, domain, valid=True)
        prove_replan(domain)

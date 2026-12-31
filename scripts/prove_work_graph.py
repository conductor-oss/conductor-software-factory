"""Exercise the registered single-pass work graph with real checks and prewritten code."""
from pathlib import Path
import json
import sys
import tempfile
import time
import uuid

from prove_workstream_recovery import api, coder, git, observe, start, worker_domain


def finish(wid):
    deadline = time.monotonic() + 90
    while True:
        w = observe(wid)
        if w["status"] == "COMPLETED":
            return w
        if time.monotonic() >= deadline:
            raise RuntimeError([(t["referenceTaskName"], t["status"], t["outputData"].get("reason"))
                                for t in w["tasks"][-5:]])
        time.sleep(.5)


def nodes(tasks):
    for t in tasks:
        yield t
        for branch in t.get("forkTasks", []):
            yield from nodes(branch)
        child = (t.get("subWorkflowParam") or {}).get("workflowDefinition")
        if isinstance(child, dict):
            yield from nodes(child["tasks"])


def exercise(root, domain):
    from common import team_board
    work, run = str(root), str(uuid.uuid4())
    (root / ".cc").mkdir()
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    checks, items = [], []
    for name, parents, tests in (("base", [], []), ("api", ["base"], ["a", "b"]),
                                 ("ui", ["base"], ["c", "d"]), ("join", ["api", "ui"], ["e"])):
        path = name + ".txt"
        (root / path).write_text("broken" if name == "api" else "ready")
        item = dict(id=name, title=name, brief="Use the supplied artifact.", core=name == "base",
                    kind="integration" if name == "join" else "implement", owns=[path],
                    checks=tests, dependsOn=parents, rung=0)
        items.append(item)
        for cid in tests:
            script = cid + ".py"
            item["owns"].append(script)
            checks.append(dict(id=cid, level="unit", file=script, command="python3 " + script))
            (root / script).write_text("from pathlib import Path\nimport time\ntime.sleep(1.8)\n" +
                 ("assert Path('api.txt').read_text() == 'ready'\n" if cid in ("a", "e") else
                  "assert Path('base.txt').read_text() == 'ready'\n"))
    (root / ".cc/checks.json").write_text(json.dumps(checks))
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Exercise a failed prerequisite")
    data = dict(workdir=work, runId=run, repoPath=work, ceilingUsd=2, description="Check the work graph",
                branch="local", plan=dict(items=items, checks=checks), target={}, contract={},
                plannedChecks=[c["id"] for c in checks])
    wf = api("GET", "/metadata/workflow/swarm_coder?version=1")
    loop = next(t for t in wf["tasks"] if t["taskReferenceName"] == "rounds")["loopOver"]
    graph_call = next(t for t in loop if t["taskReferenceName"] == "graph")
    assert graph_call["type"] == "SUB_WORKFLOW"
    for rnd in (1, 2):
        if rnd == 2:
            (root / "api.txt").write_text("ready")
            data["corrections"] = [dict(id="api", brief="Correct the demonstrated mismatch")]
        task = coder._simple("swarm_coder_graph", "compile", dict(data, round=rnd, inlineWorkflow=True, codingLoops=True))
        result = finish(start(dict(name="csf_single_pass_compile", version=1, schemaVersion=2, tasks=[task]), {}, domain))
        compiled = result["tasks"][0]["outputData"]
        graph = compiled["workflowDefinition"]
        flat = list(nodes(graph["tasks"]))
        assert graph["name"] == "swarm_coder_work_graph"
        assert not any(t["type"] in {"DO_WHILE", "DYNAMIC", "FORK_JOIN_DYNAMIC"} for t in flat)
        assert all(t["taskReferenceName"] != "architect_review" for t in flat)
        assert not any(t["taskReferenceName"].startswith("s0_base_test") for t in flat)
        assert graph["tasks"][-1]["name"] == "swarm_coder_evidence"
        assert sum(t["name"] == "swarm_item_prep" for t in flat) == (4 if rnd == 1 else 2)
        # Supply fixture code to the independent owners. Exercise the real coding
        # task for the blocked dependent and verify that it starts no session.
        for t in flat:
            if t["name"] != "coding_agent" or (rnd == 1 and t["inputParameters"]["feedbackItem"] == "join"):
                continue
            ref = t["taskReferenceName"]
            claim = t["inputParameters"]["claim"]
            t.clear()
            t.update(type="INLINE", name="report", taskReferenceName=ref, inputParameters=dict(
                evaluatorType="graaljs", claim=claim, expression="(function(){return {status:'success',"
                "claim:$.claim,structured:{done:true,summary:'Supplied artifact',files:[]}};})();"))
            release = next(node for node in flat if node["taskReferenceName"] == ref[:-5] + "_release")
            release["inputParameters"]["work"] = coder._out(ref, "result")
        call = {**graph_call, "subWorkflowParam": {**graph_call["subWorkflowParam"],
                "workflowDefinition": "${workflow.input.workflowDefinition}"}}
        driver = dict(name="csf_single_pass_parent", version=1, schemaVersion=2, tasks=[call],
                      outputParameters={"passed": "${graph.output.allGreen}"})
        parent = finish(start(driver, compiled, domain))
        link, = [t for t in parent["tasks"] if t["taskType"] == "SUB_WORKFLOW"]
        execution = observe(link["subWorkflowId"])
        print(graph["name"], execution["workflowId"], flush=True)
        assert parent["output"]["passed"] is (rnd == 2)
        output = execution["output"]
        results = {r["id"]: r.get("outcome") for r in output["results"]}
        print("round", rnd, results, "deferred", output["deferred"], "green", output["allGreen"], flush=True)
        assert output["allGreen"] is (rnd == 2)
        assert output["deferred"] == (["join"] if rnd == 1 else [])
        recorded = list(execution["tasks"])
        for op in execution["tasks"]:
            if op.get("taskDefName") == "swarm_coder_coding_loop":
                recorded.extend(observe(op["subWorkflowId"])["tasks"])
        recorded.sort(key=lambda t: t["scheduledTime"])
        releases = [t["outputData"] for t in recorded if t["taskType"] == "swarm_item_release"]
        assert len(releases) == (4 if rnd == 1 else 2) and all(not r["again"] and not r["recover"] for r in releases)
        tests = [t for t in recorded if t["taskType"] == "check_run"]
        if rnd == 1:
            assert results["a"] == "ASSERTION_FAILED"
            dependent = next(t for t in recorded if t["referenceTaskName"].endswith("_join_work"))
            assert dependent["workflowTask"]["type"] == "SIMPLE" and dependent["taskType"] == "coding_agent"
            assert dependent["outputData"]["status"] == "deferred" and dependent["outputData"]["costUsd"] == 0
            assert tests[-1]["outputData"]["deferredBy"] == ["api"]
            assert not tests[-1]["outputData"]["results"]
            for owner in ("api", "ui"):
                pair = [t for t in tests if t["inputData"]["group"]["workstream"]["id"] == owner]
                overlap = min(t["endTime"] for t in pair) - max(t["startTime"] for t in pair)
                print(owner, "overlap ms", overlap)
                assert len(pair) == 2 and overlap > 0
        else:
            assert set(results.values()) == {"PASS"}
            assert len(tests) == 3 and tests[-1]["startTime"] >= max(t["endTime"] for t in tests[:-1])
        print("board", {k:v["state"] for k,v in team_board.fold_board(run)["items"].items()})


def verify_board(run):
    """Read a real first round and compare the console projection with Conductor."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from console.app import board_json
    parent = observe(run)
    link, = [t for t in parent["tasks"] if t["taskType"] == "SUB_WORKFLOW"
             and t["taskDefName"] == "swarm_coder_work_graph"]
    graph = observe(link["subWorkflowId"])
    assert graph["input"]["round"] == 1
    view = board_json(run, workflow=parent, fetch=observe)["runGraph"]
    assert view["revision"] == graph["workflowId"]
    cards = {n["id"]: n for n in view["items"]}
    sections = next(t for t in parent["tasks"] if t["referenceTaskName"] == "sections__1")
    jobs = set(sections["outputData"]["jobs"].values())
    assert {k.removeprefix("@flow/section/") for k in cards if k.startswith("@flow/section/")} == jobs
    native_plan = next((t for t in parent["tasks"] if t["referenceTaskName"] == "plan_parts__1"
                        and t.get("subWorkflowId")), None)
    if native_plan:
        assignments = {t["referenceTaskName"]: t for t in observe(native_plan["subWorkflowId"])["tasks"]}
        for ref, job in sections["outputData"]["jobs"].items():
            task = assignments[ref]
            assert task["workflowTask"]["type"] == "SIMPLE" and task["taskType"] == "coding_agent"
            assert cards["@flow/section/" + job]["seconds"] == (task["endTime"] - task["startTime"]) / 1000
    for key, item in graph["input"].items():
        if not key.startswith("item") or not key[4:].isdigit():
            continue
        owner = item["id"]
        assert cards[owner]["phase"] == ("Integrate" if item["kind"] == "integration" else "Build")
        tests = {n["testId"]: n for n in cards.values() if n.get("testId") and n["owner"] == owner}
        assert set(tests) == {cid for batch in item["testBatches"] for cid in batch}
        if item.get("setupOnly"):
            assert not tests
        prior = {owner}
        for batch in item["testBatches"]:
            for cid in batch:
                predecessors = prior
                if cid in item.get("integrationChecks", []) and prior == {owner}:
                    predecessors = {key for key in cards if key.startswith("@flow/review/")}
                assert set(tests[cid]["dependsOn"]) == predecessors, (owner, cid, predecessors)
            prior = {tests[cid]["id"] for cid in batch}
        print(owner, cards[owner]["phase"], item["testBatches"])
    print("Checked", run, view["revision"])


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", help="Only verify the board for an existing first-round build ID")
    args = parser.parse_args()
    if args.board:
        verify_board(args.board)
        raise SystemExit(0)
    domain = worker_domain.local()
    if not domain or domain not in worker_domain.online(api("GET", "/tasks/queue/polldata?taskType=check_run")):
        raise SystemExit("Select the existing online worker domain")
    with tempfile.TemporaryDirectory(prefix="csf-single-pass-") as folder:
        exercise(Path(folder), domain)

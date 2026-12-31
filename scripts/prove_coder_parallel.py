"""Live Conductor graph and check verification on a disposable checkout. No model or remote Git calls."""
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))

from common import conductor_config, git, worker_domain
from swarm import coder, spec


def execute(definition, inputs, domain):
    api = conductor_config.api
    wid = api("POST", "/workflow", dict(name=definition["name"], workflowDef=definition,
                                       input=inputs, taskToDomain={"*": domain}))
    print(definition["name"], wid, flush=True)
    while True:
        wf = api("GET", f"/workflow/{wid}")
        if wf["status"] != "RUNNING":
            break
        if definition["name"] == "csf_planning_corrections" and wf.get("variables", {}).get("attempt", 0) > 5:
            api("DELETE", f"/workflow/{wid}?reason=Disposable+fixture+failed+its+expected+sequence")
            raise AssertionError([t["outputData"].get("feedback") for t in wf["tasks"]
                                  if t["taskType"] == "swarm_formal"][-1:])
        time.sleep(1)
    assert wf["status"] == "COMPLETED", wf.get("reasonForIncompletion")
    return wf


def scripted_parent_review(rounds, expression):
    """Keep the live JOIN and decision. Substitute only the paid reviewer."""
    tasks = rounds["loopOver"]
    index = next(n for n,t in enumerate(tasks) if t["taskReferenceName"] == "architect_review")
    source = tasks[index]["inputParameters"]
    tasks[index] = dict(type="INLINE", name="review", taskReferenceName="architect_review",
                        inputParameters=dict(joined=source["workGraph"], n=source["promptContext"]["round"],
                                             evaluatorType="graaljs", expression=expression))
    tasks[index+1]["inputParameters"]["verdict"] = coder._out("architect_review", "result")


def prove_revision(data, domain):
    """Exercise the deployed compiler and native parent/child contract on a disposable checkout."""
    api = conductor_config.api
    source = api("GET", "/metadata/workflow/swarm_coder?version=1")
    rounds = next(t for t in source["tasks"] if t["taskReferenceName"] == "rounds")
    compiler = rounds["loopOver"].pop(0)
    assert compiler["name"] == "swarm_coder_graph"
    compiler["inputParameters"] = data
    compiled = execute(dict(name="csf_compile_proof", version=1, schemaVersion=2, tasks=[compiler]), {}, domain)
    payload = compiled["tasks"][-1]["outputData"]
    child, = payload["dynamicTasks"]
    assert child["type"] == "SUB_WORKFLOW" and child["taskReferenceName"] == "graph"
    definition = child["subWorkflowParam"]["workflowDefinition"]
    assert child["name"] == child["subWorkflowParam"]["name"] == definition["name"] == "swarm_coder_work_graph"
    assert definition["description"] == f"Work graph · Round {data['round']}"
    prep, author, *checks, release, evidence = definition["tasks"]
    assert (prep["name"], author["type"], release["name"], evidence["name"]) == (
        "swarm_item_prep", "SIMPLE", "swarm_item_release", "swarm_coder_evidence")
    assert not any(t["type"] == "DO_WHILE" for t in checks)
    for task in checks:
        for branch in [*task.get("forkTasks", []), [task]]:
            for check in branch:
                check.get("inputParameters", {}).pop("deferredBy", None)
    scripted_parent_review(rounds, "(function(){return {delivered:true,assessment:'Reviewed',items:[]};})();")
    # Simulate a pre-existing graph whose smoke fixture was named only in
    # the command. An unassigned shell edit must stay out of the same handoff.
    work = data["workdir"]
    Path(work, "fixtures", "example.txt").write_text("tested input\n")
    Path(work, "unowned.txt").write_text("never delivered\n")
    evidence["inputParameters"].update(itemIds=[], reports=[dict(item="integration", round=1, accepted=True)])
    definition.update(tasks=[*checks, evidence])
    fork = rounds["loopOver"][0]
    assert fork["inputParameters"] == dict(dynamicTasks="${compile.output.dynamicTasks}",
                                         dynamicTasksInput="${compile.output.dynamicTasksInput}")
    fork["inputParameters"] = {key: "${workflow.input." + key + "}" for key in fork["inputParameters"]}
    parent = execute(dict(name="csf_check_parallelism", version=1, schemaVersion=2, tasks=[rounds],
                          outputParameters=dict(delivered="${decision.output.result.delivered}",
                                                assessment=source["outputParameters"]["assessment"],
                                                rounds=source["outputParameters"]["rounds"])),
                     {key: payload[key] for key in fork["inputParameters"]}, domain)
    link, = [t for t in parent["tasks"] if t["taskType"] == "SUB_WORKFLOW"]
    wf = api("GET", "/workflow/" + link["subWorkflowId"])
    assert wf["workflowName"] == "swarm_coder_work_graph"
    print("Native work graph", wf["workflowId"], domain, flush=True)
    assert wf["parentWorkflowId"] == parent["workflowId"] and wf["parentWorkflowTaskId"] == link["taskId"]
    assert wf["taskToDomain"]["*"] == domain and wf["status"] == "COMPLETED"
    assert parent["output"] == dict(delivered=True, assessment="Reviewed", rounds=1), parent["output"]
    assert git.git(work, "show", "HEAD:fixtures/example.txt").stdout.strip() == "tested input"
    assert git.git(work, "show", "HEAD:unowned.txt").stdout.strip() == "original"
    assert Path(work, "unowned.txt").read_text() == "never delivered\n"
    return wf


def prove_planning(work, domain):
    """Run the registered loop and real validator. Supply deterministic drafts in place of paid calls."""
    api = conductor_config.api
    source = api("GET", "/metadata/workflow/swarm_coder?version=1")
    steps = {t["taskReferenceName"]: t for t in source["tasks"]}
    loop = steps["planning"]
    formal = next(t for t in loop["loopOver"] if t["taskReferenceName"] == "formal")
    formal["inputParameters"].update(workdir=work, design="none", specs="none", architects="1",
                                     team="", existingSpec="", planIssues={}, assessment={})
    route = "src/app/api/teams/[id]/route.ts"
    draft = dict(items=[dict(id="api", kind="code", owns=[route], dependsOn=[], checks=["api-unit"])],
                 checks=[dict(id="api-unit", file=route, level="unit", command="npm test")],
                 spec={"kind": "none", "why": "Route validation"}, design={"docs": [], "why": "Small change"})
    draft["items"][0]["title"] = "API"
    draft["contract"] = "Serve team records by id"
    # A missing check belongs in the existing graph editor. A complete
    # architect request cost 230e38bb another 69k tokens for this correction.
    second = dict(id="routes", kind="code", title="Routes", owns=["src/routes.ts"], dependsOn=["api"], checks=[])
    partial = dict(draft, items=[*draft["items"], second])
    inputs = dict(workdir=work, runId="${workflow.workflowId}", description="Serve team records",
                  draft=partial, specs="none", modelResolution={})
    edit = dict(name="swarm_coder_sections", type="SIMPLE", taskReferenceName="edit", inputParameters=inputs)
    reject = dict(formal, taskReferenceName="reject", inputParameters={
        **formal["inputParameters"], "plan": {"structured": partial}, "runId": "${workflow.workflowId}"})
    routed = execute(dict(name="csf_draft_assignment", version=1, schemaVersion=2, tasks=[edit, reject]), {}, domain)
    editor, gate = [t["outputData"] for t in routed["tasks"]]
    assert editor["jobs"] == {"correct_graph": "graph"}, editor["jobs"]
    assert gate["ok"] is False and "routes must own" in gate["feedback"], gate.get("feedback")
    # 182286dc had one check between two owners. An editor filling a gap
    # must not be able to take a check from another workstream.
    schema = editor["dynamicTasksInput"]["correct_graph"]["schema"]
    assert set(schema["properties"]) == {"newChecks"}
    assert schema["properties"]["newChecks"]["required"] == ["routes"]

    # de8074b1 had a check on each owner, but four registered checks were
    # unassigned. Authoring scenarios before binding them paid for two drafts.
    extra = dict(id="retained", file="src/api.test.ts", command="npm test", level="unit")
    incomplete = dict(draft, checks=[*draft["checks"], extra])
    assign = dict(edit, inputParameters=dict(inputs, draft=incomplete))
    result = execute(dict(name="csf_retained_owner", version=1, schemaVersion=2, tasks=[assign]), {}, domain)
    first = result["tasks"][0]["outputData"]
    assert first["jobs"] == {"correct_graph": "graph"}
    fields = first["dynamicTasksInput"]["correct_graph"]["schema"]["properties"]
    assert fields["assignments"]["required"] == ["retained"]

    def addition(ref, cid):
        row = dict(id=cid, file="", testFiles=["src/routes.test.ts"], level="unit", command="npm test -- src/routes.test.ts",
                   scenario="Resolve the requested team", covers=[])
        return dict(name="swarm_coder_assemble", type="SIMPLE", taskReferenceName=ref,
                    inputParameters=dict(inputs, design="none", jobs={"edit": "graph"},
                                         parts={"edit": {"structured": {"newChecks": {"routes": row}}}}))

    fixed = execute(dict(name="csf_owner_checks", version=1, schemaVersion=2,
                         tasks=[addition("collision", "api-unit"), addition("fresh", "routes-unit")]), {}, domain)
    collision, fresh = [t["outputData"] for t in fixed["tasks"]]
    assert "distinct new check" in collision["issues"]["graph"]
    assert collision["result"]["structured"]["items"] == partial["items"]
    corrected = fresh["result"]["structured"]
    assert [it["checks"] for it in corrected["items"]] == [["api-unit"], ["routes-unit"]]
    assert corrected["items"][1]["owns"] == ["src/routes.ts", "src/routes.test.ts"]
    assert "testFiles" not in corrected["checks"][1]
    assert [c["id"] for c in corrected["checks"]] == ["api-unit", "routes-unit"]

    # fddd4965: a valid spec with missing edges requires graph edits.
    # Invalid documents still go back to the specification author.
    document = Path(work, ".cc/openspec/specs/teams/spec.md")
    content = ("## Purpose\nServe teams\n## Requirements\n### Requirement: Team lookup\n"
               "The server SHALL return the team by id.\n#### Scenario: Existing team\n"
               "- **WHEN** the team exists\n- **THEN** the team is returned\n")
    spec_plan = dict(draft, spec={"kind": "openspec", "why": "Team lookup"})
    covered = dict(spec_plan, checks=[dict(draft["checks"][0], covers=["Existing team"])])
    # Persist the first revision exactly as the production planning loop does.
    save = dict(name="swarm_coder_assemble", type="SIMPLE", taskReferenceName="save",
                inputParameters=dict(workdir=work, runId="${workflow.workflowId}", design="none",
                    draft=spec_plan, jobs={"model": "spec"}, parts={"model": {"structured": {
                        "documents": [{"path": str(document.relative_to(work)), "content": content}]}}}))

    def validate(ref, plan):
        return dict(formal, taskReferenceName=ref, inputParameters={
            **formal["inputParameters"], "plan": {"structured": plan}, "specs": "openspec"})

    route_task = dict(edit, inputParameters=dict(inputs, draft=spec_plan, specs="openspec", revision="${save.output.revision}",
                      repairParts="${uncovered.output.repairParts}", feedback="${uncovered.output.feedback}"))
    path = execute(dict(name="csf_coverage_correction", version=1, schemaVersion=2, tasks=[
        save, validate("uncovered", spec_plan), route_task, validate("covered", covered)]), {}, domain)
    missing, editor, complete = [t["outputData"] for t in path["tasks"][1:]]
    assert not missing["ok"] and missing["repairParts"] == ["graph"], missing.get("feedback")
    assert editor["jobs"] == {"correct_graph": "graph"} and complete["ok"], complete.get("feedback")
    document.write_text("## Purpose\nMissing the requirement\n")
    invalid = execute(dict(name="csf_spec_correction", version=1, schemaVersion=2,
                           tasks=[validate("malformed", covered)]), {}, domain)
    issue = invalid["tasks"][0]["outputData"]
    assert not issue["ok"] and issue["repairParts"] == ["spec"], issue.get("feedback")
    document.unlink()

    def assemble(ref, check_id):
        inputs = dict(workdir=work, runId="${workflow.workflowId}", design="none",
                      draft=dict(draft, projectTests=dict(wanted=True, where="src", checkId=check_id,
                                                          why="Exercise the project routes")),
                      jobs={"api": "owner/api"}, parts={"api": {"structured": dict(
                          design="Read the team", scenarios={"api-unit": "Existing and missing team"})}})
        return dict(name="swarm_coder_assemble", type="SIMPLE", taskReferenceName=ref, inputParameters=inputs)
    result = execute(dict(name="csf_suite_binding", version=1, schemaVersion=2,
                          tasks=[assemble("unknown", "missing"), assemble("bound", "api-unit")]), {}, domain)
    unknown, bound = [t["outputData"] for t in result["tasks"]]
    assert "checkId" in unknown["issues"]["graph"] and not bound["issues"]
    draft = bound["result"]["structured"]
    assert draft["projectTests"]["command"] == "npm test" and draft["checks"][0]["projectTests"]
    # 156bac63 fell through after the third rejection. Even a fourth must stay
    # with the architect. Exercise the same literal path that previously failed.
    rejected = {**draft, "checks": [{**draft["checks"][0], "command": "npm test && npm test"}]}
    lead = dict(type="INLINE", name="lead_plan", taskReferenceName="lead_plan",
                inputParameters=dict(evaluatorType="graaljs", draft=draft, rejected=rejected,
                    attempt="${workflow.variables.attempt}", expression="(function(){var n=Number($.attempt)+1;"
                    "return {structured:n<5?$.rejected:$.draft,attempt:n};})()"))
    # Conductor prunes old iterations with keepLastN. Record the observed decisions
    # independently of the loop counter, including the specific reason for rejection.
    observe = dict(type="INLINE", name="observe", taskReferenceName="observe",
                   inputParameters=dict(evaluatorType="graaljs", previous="${workflow.variables.observed}",
                       ok="${formal.output.ok}", message="${formal.output.feedback}",
                       expression="(function(){return $.previous + ($.ok === true ? 'Y' : "
                                  "(String($.message).includes('shell operator') ? 'N' : '?'));})()"))
    feedback = dict(type="SET_VARIABLE", name="advance", taskReferenceName="advance",
                    inputParameters={"attempt": "${lead_plan.output.result.attempt}",
                                     "observed": "${observe.output.result}"})
    loop["loopOver"] = [lead, formal, observe, feedback]
    init = steps["formal_feedback_init"]
    init["inputParameters"]["attempt"] = 0
    init["inputParameters"]["observed"] = ""
    register = steps["authoring"]
    register["inputParameters"] = dict(workdir=work, runId="${workflow.workflowId}", workstreamChecks=True,
                                        plan="${lead_plan.output.result}", specKind="none")
    definition = dict(name="csf_planning_corrections", version=1, schemaVersion=2, tasks=[init, loop, register])
    wf = execute(definition, {}, domain)
    gates = [t for t in wf["tasks"] if t["taskType"] == "swarm_formal"]
    assert wf["variables"]["observed"] == "NNNNY", wf["variables"]
    assert gates[-1]["outputData"]["ok"] is True
    registrations = [t for t in wf["tasks"] if t["taskType"] == "swarm_authoring"]
    assert len(registrations) == 1 and registrations[0]["startTime"] >= gates[-1]["endTime"]
    registered, = spec.read_checks(work)
    assert registered["command"] == "npm test" and registered["projectTests"]
    print("Four rejected plans, fifth accepted, one registration")


def prove_replan(data, domain):
    """Exercise two real compiler calls and the registered return path without funding model calls."""
    source = conductor_config.api("GET", "/metadata/workflow/swarm_coder?version=1")
    tasks = {t["taskReferenceName"]: t for t in source["tasks"]}
    loop = tasks["rounds"]
    compiler, fork = loop["loopOver"][:2]
    scripted_parent_review(loop, "(function(){return ($.joined['graph__'+$.n] || $.joined.graph).verdict;})();")
    items = [dict(id=name, title=name, brief="Build " + name, kind="code", owns=[name + ".sh"],
                  checks=[name], dependsOn=["left", "right"] if name == "exclusive" else [])
             for name in ("left", "right", "exclusive")]
    # Each declared producer has its own source and check. Change only the
    # disposable registry, before Conductor takes its snapshot.
    checks = [{**check, "file": check["id"] + ".sh"} for check in data["plan"]["checks"]]
    work = Path(data["workdir"])
    (work / ".cc/checks.json").write_text(json.dumps(checks))
    compiler["inputParameters"] = dict(workdir=str(work), runId="${workflow.workflowId}",
        plan=dict(items=items, checks=checks), review={"promptContext": {}},
        **{k: compiler["inputParameters"][k] for k in ("round", "corrections")})
    # Feed the compiled inputs, including the real round number, to a tiny
    # child that requests a correction and then approves its second revision.
    verdict = dict(name="review", taskReferenceName="review", type="INLINE",
                   inputParameters=dict(n="${workflow.input.round}", evaluatorType="graaljs",
                      expression="(function(){if($.n===1)return {delivered:false,items:[{id:'left',brief:'fix input',"
                                 "additionalFiles:['README.md']}]};"
                                 "if($.n!==2)throw Error('unexpected round');return {delivered:true,items:[]};})()"))
    fixture = dict(name="csf_review_proof", version=1, schemaVersion=2, tasks=[verdict],
                   outputParameters=dict(allGreen=True, verdict="${review.output.result}"))
    child = dict(name=fixture["name"], taskReferenceName="graph", type="SUB_WORKFLOW",
                 subWorkflowParam=dict(name=fixture["name"], workflowDefinition=fixture))
    fork["inputParameters"]["dynamicTasks"] = "${workflow.input.children}"
    parent = execute(dict(name="csf_revision_proof", version=1, schemaVersion=2,
                          tasks=[tasks["formal_feedback_init"], loop],
                          outputParameters=dict(delivered="${decision.output.result.delivered}",
                                                rounds=source["outputParameters"]["rounds"])),
                     {"children": [child]}, domain)
    assert parent["output"] == dict(delivered=True, rounds=2), parent["output"]
    revisions = [t for t in parent["tasks"] if t["taskType"] == "SUB_WORKFLOW"]
    assert len(revisions) == 2 and revisions[0]["endTime"] <= revisions[1]["startTime"]
    for task, expected in zip(revisions, [["left", "right", "exclusive"], ["left", "exclusive"]]):
        wf = conductor_config.api("GET", "/workflow/" + task["subWorkflowId"])
        assert wf["parentWorkflowTaskId"] == task["taskId"] and wf["parentWorkflowId"] == parent["workflowId"]
        owners = [wf["input"]["item" + str(n)]["id"] for n in range(len(expected))]
        assert owners == expected and "item" + str(len(expected)) not in wf["input"]
        if len(owners) == 2:
            assert "fix input" in wf["input"]["item0"]["brief"]
            assert "README.md" in wf["input"]["item0"]["owns"]
            assert "README.md" not in wf["input"]["item1"]["owns"]
            for key in ("check_0_1", "check_1_1"):
                assert "README.md" in wf["input"][key]["group"]["inputPaths"]
        print(wf["workflowId"], owners)


def prove_input_repair(work, domain):
    """Reproduce the cross-owner compiler failure in 230e38bb on a disposable project."""
    from common import check_outcomes, permissions

    def live(name, commands):
        tasks = [dict(type="SIMPLE", name=task, taskReferenceName=ref, inputParameters=inputs)
                 for task, ref, inputs in commands]
        workflow = execute(dict(name=name, version=1, schemaVersion=2, tasks=tasks), {}, domain)
        return [task["outputData"] for task in workflow["tasks"]]

    run = str(uuid.uuid4())
    root = Path(work)
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    (root / ".cc").mkdir()
    (root / "model.py").write_text("number = 1\n")
    (root / "other.py").write_text("unrelated = True\n")
    (root / "source.sh").write_text("grep -q '^number = ' model.py\n")
    (root / "consumer.sh").write_text("grep -qx 'number = 2' model.py || { echo 'invalid value'; exit 1; }\n")
    owners = ["source", "consumer"]
    checks = [dict(id=name, file=name + ".sh", level="integration", command="sh " + name + ".sh")
              for name in owners]
    (root / ".cc/checks.json").write_text(json.dumps(checks))
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Input repair fixture")
    items = [dict(id=name, title=name, brief=name, checks=[name], kind="code",
                  owns=["model.py", "other.py"] if name == "source" else ["consumer.sh"],
                  dependsOn=[] if name == "source" else ["source"]) for name in owners]
    data = dict(workdir=work, runId=run, round=1, plan=dict(items=items, checks=checks), review={"promptContext": {}})
    compiled, = live("csf_input_plan", [("swarm_coder_graph", "compile", data)])
    inputs = compiled["dynamicTasksInput"]["graph"]
    source = ("check_run", "source", inputs["check_0_1"])
    consumer = ("check_run", "consumer", inputs["check_1_1"])
    evidence = ("swarm_coder_evidence", "evidence", dict(workdir=work, runId=run, round=1,
                baseTree=inputs["baseTree"], reports=[dict(item=name, accepted=True) for name in owners]))
    permissions.submit(run, 1, [dict(kind="write", target="other.py", why="Prior unrelated request")],
                       workdir=work, repo_key="", by="implementer:consumer")
    # A parallel owner changed a helper in the editor, outside this graph
    # edge. The real check and the explanation must agree on its absence.
    (root / "sibling.py").write_text("only_in_editor = True\n")
    first, failed = live("csf_input_failure", [source, consumer])
    assert first["passed"] and not failed["passed"]
    result, = failed["results"]
    assert "sibling.py" in result["excludedChanges"] and "model.py" not in result["excludedChanges"]
    assert git.git(work, "cat-file", "-e", result["ranOn"] + ":sibling.py", check=False).code
    message = check_outcomes.failure_context(result)
    assert result["ranOn"] in message and "sibling.py" in message and "invalid value" in message
    assert not coder.granted_files(work, run, "consumer")
    permissions.submit(run, 1, [dict(kind="write", target="model.py", why="Repair the failed input")],
                       workdir=work, repo_key="", by="implementer:consumer")
    assert coder.granted_files(work, run, "consumer") == {"model.py"}
    assert not coder.granted_files(work, run, "source")
    (root / "model.py").write_text("number = 2\n")
    passed, stale = live("csf_input_repair", [consumer, evidence])
    assert passed["passed"] and not stale["allGreen"] and stale["missing"] == ["source"], stale.get("missing")
    assert not coder.granted_files(work, run, "consumer")
    checked, complete = live("csf_input_proved", [source, evidence])
    assert checked["passed"] and complete["allGreen"] and not complete["missing"]


def prove_scaffold_removal(work, domain):
    """182286dc kept restoring the deleted test of a removed starter component."""
    from common import app_templates, round_review
    import shutil

    template = app_templates.catalog()["webapp-nextjs"]
    root = Path(work)
    shutil.copytree(Path(template["_dir"], "scaffold"), root, dirs_exist_ok=True)
    (root / app_templates.IN_TREE).mkdir(exist_ok=True)
    manifest = dict(id=template["id"], layout=template["layout"], digest=app_templates.digest(template))
    (root / app_templates.IN_TREE / app_templates.MANIFEST).write_text(json.dumps(manifest))
    (root / ".cc").mkdir(exist_ok=True)
    removed = ["src/components/NoteForm.tsx", "src/components/NoteForm.test.tsx", "workflows/note_summary.json",
               "src/workers/summarize-note.ts"]
    retained = ["src/components/Custom.test.tsx", "workflows/tasks/summarize_note.json"]
    for path in retained:
        (root / path).write_text("{}\n")
    (root / "verify.sh").write_text("set -e\n" + "".join("test ! -e " + p + "\n" for p in removed)
                                    + "".join("test -f " + p + "\n" for p in retained))
    check = dict(id="suite", file="verify.sh", command="sh verify.sh", level="integration", projectTests=True)
    component = dict(id="component", file="component.sh", level="unit", command="sh component.sh")
    (root / "component.sh").write_text("test -f src/components/NoteForm.test.tsx\n")
    (root / ".cc/checks.json").write_text(json.dumps([component, check]))
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Scaffold and project-specific test")
    items = [dict(id="component", kind="code", title="Component", brief="Build", dependsOn=[],
                  checks=["component"], owns=["component.sh"]),
             dict(id="app", kind="integration", title="App", brief="Integrate", dependsOn=["component"],
                  checks=["suite"], owns=["verify.sh"])]
    # 9962c965 declared the removed module and workflow, but missed the
    # callers. Compare dispatch with and without those paths on a real tree.
    def dispatch(ref, launchers):
        owner = dict(items[1], owns=["verify.sh", "package.json", *removed, *launchers])
        draft = dict(items=[items[0], owner], checks=[component, check], contract="Replace the sample worker")
        return dict(name="swarm_coder_sections", type="SIMPLE", taskReferenceName=ref, inputParameters=dict(
            workdir=work, runId="${workflow.workflowId}", description=draft["contract"], draft=draft,
            specs="none", design="none", modelResolution={}))

    routing = execute(dict(name="csf_launch_ownership", version=1, schemaVersion=2, tasks=[
        dispatch("missing", []), dispatch("assigned", ["Dockerfile", "docker-compose.yml"])]), {}, domain)
    missing, assigned = [task["outputData"]["jobs"] for task in routing["tasks"]]
    assert missing == {"correct_graph": "graph"} and set(assigned.values()) == {"owner/component", "owner/app"}
    run = str(uuid.uuid4())
    args = dict(workdir=work, runId=run, round=1, plan=dict(items=items, checks=[component, check]), review={"promptContext": {}})
    compile_task = dict(type="SIMPLE", name="swarm_coder_graph", taskReferenceName="compile", inputParameters=args)
    plan = execute(dict(name="csf_scaffold_plan", version=1, schemaVersion=2, tasks=[compile_task]), {}, domain)
    data = plan["tasks"][0]["outputData"]["dynamicTasksInput"]["graph"]
    assert not round_review.retired_script_targets(work, run)
    for path in removed + retained:
        (root / path).unlink()
    tasks = [dict(type="SIMPLE", name="check_run", taskReferenceName=ref, inputParameters=data[key])
             for ref, key in (("component", "check_0_1"), ("suite", "check_1_1"))]
    tasks.append(dict(type="SIMPLE", name="swarm_coder_evidence", taskReferenceName="evidence",
                      inputParameters=dict(workdir=work, runId=run, round=1, baseTree=data["baseTree"],
                                           reports=[dict(item=it["id"], accepted=True) for it in items])))
    result = execute(dict(name="csf_scaffold_check", version=1, schemaVersion=2, tasks=tasks), {}, domain)
    for task in result["tasks"][:2]:
        assert task["outputData"]["passed"], task["outputData"]["results"][0]["output"]
    tracked = set(git.git(work, "ls-tree", "-r", "--name-only", "HEAD").stdout.splitlines())
    assert not tracked.intersection(removed) and tracked.issuperset(retained)
    assert round_review.retired_script_targets(work, run) == [
        dict(manifest="package.json", script="worker", deletedTarget="src/workers/summarize-note.ts")]


def prove_port_command(work, domain):
    """The project check must find the allocator on its own worker PATH."""
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    path = Path(work)
    (path / ".cc").mkdir()
    (path / "serve.py").write_text("""import json, socket, subprocess
from contextlib import ExitStack
ports = json.loads(subprocess.check_output(['csf-port', 'WEB_PORT', 'API_PORT']))
with ExitStack() as stack:
    for name, port in ports.items():
        listener = stack.enter_context(socket.socket())
        assert 49152 <= int(port) <= 65535
        listener.bind(('127.0.0.1', int(port)))
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=2) as client:
            with listener.accept()[0] as server:
                server.sendall(name.encode())
                assert client.recv(128) == name.encode()
assert set(ports) == {'WEB_PORT', 'API_PORT'} and len(set(ports.values())) == 2
print('live endpoints', ports)
""")
    check = dict(id="listeners", level="integration", file="serve.py", command="python3 serve.py")
    (path / ".cc/checks.json").write_text(json.dumps([check]))
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Exercise frontend and backend ports together")
    group = dict(run="${workflow.workflowId}", checks=[dict(check, n=1)],
                 workstream=dict(id="server", checks=["listeners"], owns=["serve.py"]))
    task = dict(name="check_run", type="SIMPLE", taskReferenceName="listeners",
                inputParameters=dict(workdir=work, measurement="ports", group=group))
    wf = execute(dict(name="csf_check_ports", version=1, schemaVersion=2, tasks=[task]), {}, domain)
    row, = wf["tasks"][-1]["outputData"]["results"]
    assert row["exitCode"] == 0 and "live endpoints" in row["output"], row
    print(row["output"])


def prove_method_repair(work, domain, *, cargo=False):
    """The selected case passes. An independent sentinel would fail a broad run."""
    from swarm import fix_targets
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    root = Path(work)
    (root / ".cc").mkdir()
    if cargo:
        path = "src/lib.rs"
        (root / "src").mkdir()
        (root / "Cargo.toml").write_text('[package]\nname="price"\nversion="0.1.0"\nedition="2021"\n')
        (root / path).write_text('mod tests {\n#[test] fn sum() { assert_eq!(2 + 3, 5); }\n'
                                 '#[test] fn sum_unrelated() { panic!("outside the repair"); }\n}\n')
        suite = "cargo test -p price --lib"
        targets = [("target", suite + " tests::sum -- --exact"), ("broad", suite + " tests::sum"),
                   ("sentinel", suite + " tests::sum_unrelated -- --exact"),
                   ("absent", suite + " tests::missing -- --exact")]
    else:
        path = "test_price.py"
        (root / path).write_text(
            "import unittest\nclass Price(unittest.TestCase):\n"
            "    def test_sum(self): self.assertEqual(sum([2, 3]), 5)\n"
            "    def test_unrelated(self): self.fail('outside the repair')\n")
        suite = "python3 -m unittest test_price.Price"
        targets = [("target", suite + ".test_sum"), ("broad", suite), ("sentinel", suite + ".test_unrelated")]
    checks = [dict(id=key, file=path, level="unit", command=suite, fixCommand=cmd) for key, cmd in targets]
    (root / ".cc/checks.json").write_text(json.dumps(checks))
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "One delegated test method and an unrelated failure")
    marker = root / fix_targets.REPAIR_MARKER
    marker.parent.mkdir(exist_ok=True)
    marker.touch()
    tasks = []
    for check in checks:
        name = check["id"]
        owner = dict(id=name, fixes=[name], checks=[name], owns=[path])
        group = dict(workstream=owner, run="${workflow.workflowId}", checks=[dict(check, n=1)])
        tasks.append(dict(name="check_run", type="SIMPLE", taskReferenceName=name,
                          inputParameters=dict(workdir=work, measurement="select", group=group)))
    fork = dict(name="branches", type="FORK_JOIN", taskReferenceName="branches", forkTasks=[[t] for t in tasks])
    join = dict(name="join", type="JOIN", taskReferenceName="join", joinOn=[c["id"] for c in checks])
    workflow = "csf_cargo_selection" if cargo else "csf_method_selection"
    result = execute(dict(name=workflow, version=1, schemaVersion=2, tasks=[fork, join]), {}, domain)
    rows = {t["referenceTaskName"]: t["outputData"]["results"][0]
            for t in result["tasks"] if t["taskType"] == "check_run"}
    assert rows["target"]["command"] == checks[0]["fixCommand"] and rows["target"]["exitCode"] == 0, rows
    assert rows["broad"]["outcome"] == "INVALID_CHECK" and rows["broad"]["exitCode"] == 2, rows
    assert rows["broad"]["command"] == fix_targets.UNRESOLVED and rows["broad"]["seconds"] == 0, rows
    assert rows["sentinel"]["exitCode"] != 0 and "outside the repair" in rows["sentinel"]["output"], rows
    if cargo:
        assert rows["absent"]["outcome"] == "INVALID_CHECK" and rows["absent"]["exitCode"] == 2, rows
    print("One case passed, broad run rejected, unrelated case failed independently")
    if cargo:
        return

    # The parent must report the evidence for the exact commit it adopts, even
    # when the collection task is redelivered after the branch has advanced.
    chore = conductor_config.api("GET", "/metadata/workflow/chore?version=1")
    route = next(t for t in chore["tasks"] if t["taskReferenceName"] == "route")
    delegated = {t["taskReferenceName"]: t for t in route["decisionCases"]["swarm"]}
    team, collect = delegated["team"], delegated["team_result"]
    assert team["type"] == "SUB_WORKFLOW" and team["subWorkflowParam"]["name"] == "swarm_coder"
    branch = git.git(work, "branch", "--show-current").stdout.strip()
    base = git.head(work)
    git.git(work, "switch", "-qc", "child")
    git.git(work, "commit", "--allow-empty", "-qm", "Child handoff")
    head = git.head(work)
    git.git(work, "switch", "-q", branch)
    cases = {"verified": (head, ["target"]), "missing": (head, []), "stale": (base, ["target"])}
    tasks = []
    for ref, (revision, passed) in cases.items():
        evidence = dict(delivered=True, localHead=revision, checks=passed)
        child = dict(delivered=True, head=head, sourceHandoff=dict(commit=head), delivery=evidence)
        inputs = dict(team=child, workdir=work, repoPath=work, branch=branch, mergeBranch=branch, start=base, base=base)
        tasks.append(dict(name=collect["name"], type=collect["type"], taskReferenceName=ref, inputParameters=inputs))
    result = execute(dict(name="csf_chore_evidence", version=1, schemaVersion=2, tasks=tasks), {}, domain)
    outputs = {t["referenceTaskName"]: t["outputData"] for t in result["tasks"]}
    assert git.head(work) == head and all(o["sourceHandoff"]["commit"] == head for o in outputs.values())
    assert {k: o["verificationStatus"] for k, o in outputs.items()} == {
        "verified": "passed", "missing": "unverified", "stale": "unverified"}
    print("Delegated check evidence is accepted only on its own commit")


def run():
    domain = worker_domain.local()
    if not domain:
        raise ValueError("Run on the configured worker machine with its normal domain")
    with tempfile.TemporaryDirectory(prefix="csf-ports-") as work:
        prove_port_command(work, domain)
    with tempfile.TemporaryDirectory(prefix="csf-method-") as work:
        prove_method_repair(work, domain)
    with tempfile.TemporaryDirectory(prefix="csf-cargo-") as work:
        prove_method_repair(work, domain, cargo=True)
    with tempfile.TemporaryDirectory(prefix="csf-parallel-") as tmp:
        path = Path(tmp, "source")
        (path / ".cc").mkdir(parents=True)
        work = str(path)
        git.git(work, "init", "-q")
        git.git(work, "config", "user.name", "Evaluation")
        git.git(work, "config", "user.email", "evaluation@example.org")
        unique = str(uuid.uuid4())
        (path / "input").write_text(unique)
        (path / "fixtures").mkdir()
        (path / "fixtures/example.txt").write_text("original\n")
        (path / "unowned.txt").write_text("original\n")
        (path / "prepare.sh").write_text('set -eu\necho prepare >> ../producers\ncp input "$CSF_DEP_OUTPUT/artifact"\n')
        (path / "consume.sh").write_text(
            'set -eu\ncmp input "$CSF_DEP_BUNDLE/artifact"\necho "$1" >> ../consumers\n'
            'test "$1" != right || grep -qx "tested input" "$2"\n'
            'test "$1" = exclusive || sleep 2\n')
        names = ["left", "right", "exclusive"]
        checks = [dict(id=name, file="consume.sh", command="sh consume.sh " + name,
                       level="integration", projectTests=True, serial=name == "exclusive") for name in names]
        # ea069217 mixed a targeted fix and other assigned checks. The broad
        # command fails deliberately. Only its target and both siblings may run.
        (path / ".cc/checks").mkdir()
        (path / ".cc/checks/left.sh").write_text("exec sh consume.sh left\n")
        (path / "unrelated.sh").write_text("echo unrelated >> ../consumers\nexit 1\n")
        checks[0].update(command="sh unrelated.sh", fixCommand="sh .cc/checks/left.sh")
        checks[1]["command"] += " fixtures/example.txt"
        item = dict(id="integration", kind="fix", fixes=["left"], title="Consume bundle", brief="Verify one build and three readers",
                    checks=names, dependsOn=[], owns=["prepare.sh", "consume.sh"])
        plan = dict(items=[item], checks=checks, projectTests=dict(wanted=True, command=checks[0]["command"]),
                    sharedBuilds=[dict(id="bundle", command="sh prepare.sh", inputs=["input"],
                                       required=["artifact"], consumers=names)])
        merged = spec.merge_checks([], plan)
        (path / ".cc/checks.json").write_text(json.dumps(merged))
        git.git(work, "add", ".")
        git.git(work, "commit", "-qm", "Check input")
        problems = coder.plan_problems(plan, merged, work)
        assert not problems, problems
        data = dict(workdir=work, runId=unique, round=1, baseTree=git.working_tree(work),
                    plan=plan, review={"promptContext": {}})
        wf = prove_revision(data, domain)
        steps = [t for t in wf["tasks"] if t["taskType"] == "check_run"]
        assert len(steps) == 4
        producer, left, right, exclusive = steps
        assert producer["outputData"]["ok"], producer["outputData"]
        assert left["outputData"]["results"][0]["command"] == checks[0]["fixCommand"]
        assert all(t["outputData"]["passed"] for t in steps[1:]), [t["outputData"] for t in steps[1:]]
        assert producer["endTime"] <= min(left["startTime"], right["startTime"])
        overlap = min(left["endTime"], right["endTime"]) - max(left["startTime"], right["startTime"])
        assert overlap > 0
        assert exclusive["startTime"] >= max(left["endTime"], right["endTime"])
        assert Path(tmp, "producers").read_text().splitlines() == ["prepare"]
        assert sorted(Path(tmp, "consumers").read_text().splitlines()) == sorted(names)
        print(f"One sealed build, two readers overlapped by {overlap} ms, exclusive check last")
        prove_replan(data, domain)
    with tempfile.TemporaryDirectory(prefix="csf-planning-") as work:
        git.git(work, "init", "-q")
        git.git(work, "-c", "user.name=Evaluation", "-c", "user.email=evaluation@example.org",
                "commit", "--allow-empty", "-qm", "Planning candidate")
        prove_planning(work, domain)
    with tempfile.TemporaryDirectory(prefix="csf-input-repair-") as work:
        prove_input_repair(work, domain)
    with tempfile.TemporaryDirectory(prefix="csf-scaffold-") as work:
        prove_scaffold_removal(work, domain)


if __name__ == "__main__":
    run()

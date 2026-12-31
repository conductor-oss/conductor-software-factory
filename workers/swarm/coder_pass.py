"""Parent decisions for the bounded build. The work graph performs a single pass."""
import json

from conductor.client.worker.worker_task import worker_task
from common import blackboard, execution, team_board
from common.results import fail, ok, wait
from swarm.coder_plan import NAMES, TEXT, record, rows


def steering(run):
    facts = [f for kind in ("message", team_board.DIRECTIVE_KIND)
             for f in blackboard.read_facts(run, kind=kind)]
    directives = [{**f["data"], "ts": f["ts"]} for f in facts if f["kind"] == team_board.DIRECTIVE_KIND]
    waves = [f["ts"] for f in blackboard.read_facts(run, kind="swarm_round")]
    active = team_board.with_authority(team_board.active_directives(directives, wave_ts=waves))
    messages = [{k: d.get(k) for k in ("id", "by", "authority", "target", "text", "urgency", "exempt")}
                for d in active]
    for f in facts:
        d = f["data"]
        if f["kind"] == "message" and (f["author"].startswith("human:") or f["author"] == "agent:supervisor"):
            messages.append(dict(id=d.get("id") or execution.digest(f), by=f["author"], target=d.get("to"),
                                 text=d.get("body") or d.get("text"), intent=d.get("intent")))
    return messages


def decision_schema(messages, **fields):
    if messages:
        fields["dispositions"] = rows(id=TEXT, effect=TEXT, tasks=NAMES)
    return record(**fields)


def packet(i, messages):
    plan = i["plan"]
    targets = {it["id"]: it for it in plan["items"]}
    if i["phase"] == "planning":
        formal = i["formal"]
        return dict(action="review" if formal.get("ok") else "revise", messages=messages,
                    prompt="Review this entire proposed graph in one pass. Does it implement the request, "
                    "preserve required interfaces, cover relevant specification scenarios and maximize real "
                    "parallelism? Flag dependencies created solely by a component test exercising a whole application. "
                    "Owners can use a fixed interface and an isolated unit test while integration covers the real interaction. "
                    "Return concrete omissions only. Name the field that must change. The architect owns files, "
                    "checks, dependencies, interfaces and ownership. Each component planner can edit just its design "
                    "and scenarios. A specification issue belongs to spec. "
                    "Use an empty issues array when acceptable. Apply relevant active instructions according to "
                    "their authority, scope and urgency.\n" + json.dumps(dict(request=i["request"], plan=plan,
                    validation=formal.get("summary"), steering=messages)), schema=decision_schema(messages, issues=rows(
                        part={"type":"string", "enum":["graph","spec", *["owner/"+name for name in targets]]},
                        field={"type":"string","enum":["ownership","dependencies","checks","interfaces","coverage",
                                                      "design","scenario","specification"]}, reason=TEXT)))
    raise ValueError("Execution iterations are decided by coder_rounds")


def decide(i, messages):
    from swarm import coder_rounds
    p = i["packet"]
    # A skipped Conductor SWITCH can still expose a previous loop iteration's result.
    ans = (i.get("verdict") or {}) if p["action"] == "review" else {}
    number = int(i["number"])
    late = messages != p["messages"]
    dispositions=ans.get("dispositions") or []
    considered = {m["id"] for m in dispositions}
    required = p.get("pending", p["messages"]) if p["action"]=="review" else []
    missing = [m["id"] for m in required if m["id"] not in considered]
    late = late or bool(missing)
    if i["phase"] == "planning":
        formal = i["formal"]
        issues = list(ans.get("issues", []))
        if p["action"] == "review" and "issues" not in ans:
            issues.append(dict(part="graph", reason="The plan reviewer returned no verdict"))
        reasons = [str(formal.get("feedback") or "")] + [v["reason"] for v in issues]
        parts = set(formal.get("repairParts") or [])
        for issue in issues:
            field = issue.get("field")
            if field in ("ownership", "dependencies", "checks", "interfaces", "coverage"):
                parts.add("graph")
            elif field == "specification":
                parts.add("spec")
            elif issue["part"].startswith("owner/") and not field:
                # Old serialized reviewers lack typed findings. Give the architect authority as well.
                parts.update(("graph", issue["part"]))
            else:
                parts.add(issue["part"])
        if late:
            reasons.append("Steering changed during review. Apply the current messages to this revision.")
            parts.add("graph")
        valid = formal.get("ok") is True
        good = valid and not issues and not late
        # Planning has three passes. After the third the plan runs with its open findings
        # recorded, unless there is no graph of tasks to run.
        exhausted = number >= 3 and not good
        items = (i.get("plan") or {}).get("items") or []
        runnable = bool(items) and not coder_rounds.graph_problems(items)
        action = "accepted" if good or (exhausted and runnable) else "incomplete" if exhausted else "retry"
        result = dict(action=action, feedback="\n".join(filter(None,reasons)), repairParts=sorted(parts),
                      revision=i["revision"], validation=formal.get("summary"), issues=issues, messages=messages,
                      openFindings=(issues or reasons) if exhausted and runnable else [])
    else:
        raise ValueError("Execution iterations are decided by coder_rounds")
    result["dispositions"] = dispositions
    result["pendingMessages"] = [m["id"] for m in messages if m not in p["messages"] or m["id"] in missing]
    return result


@worker_task(task_definition_name="swarm_coder_checkpoint")
def swarm_coder_checkpoint(task):
    i = task.input_data
    try:
        stage = i["stage"]
        if stage == "dependencies":
            # Only crossing DAGs need an explicit dependency gate. Conductor redelivers the task.
            from common.conductor_config import api
            workflow = api("GET", "/workflow/" + task.workflow_instance_id)
            completed = {t["referenceTaskName"] for t in workflow["tasks"] if t["status"] == "COMPLETED"}
            pending = sorted(set(i["predecessors"]) - completed)
            return wait(task, 2, {"pending":pending}) if pending else ok(task, {"ready":True})
        run = i["runId"]
        messages = steering(run)
        with execution.record(run, ["pass", stage, i["number"], *([i["task"]] if i.get("task") else [])]) as receipt:
            if "output" in receipt:
                return ok(task, receipt["output"])
            from swarm import coder_rounds
            if stage == "work_messages":
                result = {"messages":messages, "route":"replan" if int(i["number"]) > 1 else "run"}
            elif stage.endswith("_messages"):
                result = {"messages":messages}
            elif stage in ("breakdown", "task_graph"):
                from swarm import coder_breakdown
                result = coder_breakdown.dispatch(i) if stage == "breakdown" else coder_breakdown.graph(i)
            elif stage in ("task_start", "task_done", "outcome"):
                result = getattr(coder_rounds, stage)(i)
            elif stage in ("compile", "replan_packet", "replan_check"):
                result = getattr(coder_rounds, stage)(i, messages)
            elif stage.endswith("_packet"):
                result = packet(i,messages)
            else:
                result = coder_rounds.conclude(i, messages) if i["phase"] == "execution" else decide(i,messages)
                key = i["phase"] + "-" + str(i["number"])
                with execution.record(run,"bounded-build") as state:
                    history = state.setdefault("passes", {})
                    history[key] = {**result,"decisionTask":task.task_id}
                    if i["phase"] == "execution":
                        state["executionMessages"] = [m for m in messages if m["id"] not in result["pendingMessages"]]
                    report = dict(verdict="INCOMPLETE" if result["action"]=="incomplete" else "COMPLETE" if result.get("delivered") else "IN_PROGRESS",
                                  delivered=bool(result.get("delivered")),rounds=i["number"],stage=i["phase"],
                                  assessment=result.get("assessment") or result.get("feedback"),passes=dict(history),
                                  runId=run,worktree=i["workdir"])
                    if i.get("branch"):
                        from common import git
                        report.update(branch=i["branch"],head=git.head(i["workdir"]))
                    if result["action"]=="incomplete":
                        report["nextAction"] = ("Revise the rejected plan sections using the validator and review findings."
                            if i["phase"]=="planning" else "Resolve the listed blockers or defects and continue the affected tasks.")
                        report["evidenceTaskIds"]=[v["decisionTask"] for v in history.values()]
                result.update(report=report, result={k:result.get(k) for k in ("delivered","assessment","items")})
                blackboard.post_fact(run, "harness", "build_pass", {**history[key],"phase":i["phase"],"pass":i["number"]})
            receipt["output"]=result
        return ok(task,result)
    except Exception as exc:
        return fail(task,"swarm_coder_checkpoint",exc)


def product_brief(work, policy, response):
    from pathlib import Path
    from swarm.coder_plan import _write
    files = policy.get("productSources", [])
    action, name = response["action"], response["document"]
    if action in ("none", "reuse"):
        return {"action":"reuse" if files else "none", "sources":files}
    if action == "create":
        if files:
            return {"action":"reuse", "sources":files}
        name = "product/spec.md"
        new = response["text"].strip()
        if not new:
            raise ValueError("Missing mini product spec")
    else:
        if name not in files or not name.endswith(".md"):
            raise ValueError("Product amendment requires a supplied Markdown spec")
        path = Path(work, name)
        if path.resolve() != path.absolute():
            raise ValueError("Unsafe product document path")
        current = path.read_text()
        old, replacement = response["previous"], response["text"]
        if not old or current.count(old) != 1:
            if replacement and current.count(replacement)==1:
                return {"action":action,"sources":files,"amendment":replacement}
            raise ValueError("Product amendment does not identify one existing passage")
        new = current.replace(old, replacement, 1)
    _write(work,name,new)
    return {"action":action,"sources":files or [name],"amendment":response["text"]}


def review_assignment(task):
    """Review exactly the submitted paths and captured check results in one completion."""
    from common import context_pack
    i = task.input_data
    work = i.get("implementation") or {}
    assignment = i["assignment"]
    checks = [r for entry in (i.get("checks") or {}).values() for r in entry.get("results",[])]
    if (work.get("status") != "success" or (work.get("structured") or {}).get("done") is False
            or set(work.get("pendingOwnerChecks") or []) - {r.get("id") for r in checks if r.get("outcome") == "PASS"}
            or any(row.get("exitCode") != 0 for row in checks)):
        return ok(task, {"structured":{"accepted":False,"notes":work.get("structured",{}).get("summary")
                   if work.get("status") == "deferred" else "Implementation or required check has outstanding evidence."},
                   "costUsd":0.0,"skipped":True})
    from pathlib import Path
    sources = {}
    root = Path(i["worktreePath"]).resolve()
    for name in assignment["owns"]:
        path = root / name
        if not path.is_relative_to(root) or path.resolve() != path:
            continue
        paths = sorted(path.rglob("*")) if path.is_dir() else [path]
        for source in paths:
            if source.is_file() and source.resolve()==source:
                key=source.relative_to(root).as_posix()
                if any(p in ("node_modules",".git",".cc-cache",".venv","__pycache__") for p in source.parts):
                    continue
                try:
                    text,partial=context_pack._source_text(str(root),key,48000)
                except UnicodeError:
                    continue
                sources[key]=text + ("\n[excerpt]" if partial else "")
    i["promptContext"]={"assignment":json.dumps(dict(assignment=assignment,summary=work.get("structured"),
        implementation=sources,checks=[{k:r.get(k) for k in ("id","outcome","ranOn")} for r in checks]))}
    return None


def prepare_setup_lock(task, inputs):
    """A newly scaffolded npm workspace needs a resolved lock before the handoff."""
    from pathlib import Path
    from common import capabilities
    from swarm import coder, coder_plan
    from common.results import wait
    item = inputs["item"]
    if not item.get("ownerTests") or not item.get("setupOnly") or "package-lock.json" not in item["owns"]:
        return None
    work, run = inputs["workdir"],inputs["runId"]
    if not coder._npm_project(work):
        return None
    lock = Path(work,"package-lock.json")
    if lock.resolve() != lock.absolute():
        raise ValueError("Unsafe dependency lock destination")
    try:
        packages = json.loads(lock.read_text()).get("packages",{}) if lock.exists() else {}
    except (OSError,ValueError,AttributeError) as exc:
        inputs["work"]={**inputs["work"],"status":"dependency_blocked","structured":{"done":False,"files":[],
                        "summary":f"Cannot read the supplied package-lock.json: {exc}"}}
        return None
    if any("node_modules" in Path(name).parts for name in packages):
        return None
    try:
        content = coder._workspace_packages(work, {}, run, resolve_only=True)
        if content:
            coder_plan._write(work,"package-lock.json",content)
            return None
        reason = "The npm resolver could not process these workspace manifests."
    except capabilities.RepositoryPermission as exc:
        if exc.pending:
            return wait(task, 10, dict(progress=str(exc), reason=str(exc)), [str(exc)])
        reason = str(exc)
    except ValueError as exc:
        reason = str(exc)
    inputs["work"]={**inputs["work"],"status":"dependency_blocked","structured":{"done":False,"files":[],
                     "summary":reason,"blockers":[reason]}}
    return None

"""Task breakdown: the architect turns the plan into the tasks execution runs.

After planning, one architect session per workstream breaks it into small tasks, all at
once. A task says what to build, how to test it and which tasks it needs first. All the
tasks and their dependencies form the one graph that the execution loop
(swarm/coder_rounds.py) runs and the board tracks.
"""
import copy
import json
from pathlib import Path
import re

from common import blackboard, execution, prompt_files
from swarm.coder_plan import record

FACT = "task_breakdown"

RULES = """Break YOUR workstream into the tasks coding agents will build, one agent per task. Return the tasks in build order.
- A task is one small unit that one agent builds and tests in a few minutes: one migration, one domain type with its rules, one store, one endpoint, one page or component, the application wiring, the removal of starter code. Prefer many small tasks to a few large ones. Work that is already that small is one task.
- brief: exactly what to build: files, types, signatures, behavior and edge cases, taken from the interfaces and the design. The coding agent sees its task, the interfaces and the repository.
- owns: every file the task writes or deletes, including its test files. Give each file of the workstream to exactly one task.
- tests: how the coding agent proves the task. Each has the test file the task writes, the command that runs it from the repository root, and a scenario with real inputs, the expected outputs and a negative control. The agent runs the command itself and fixes the task until it passes. It must be able to pass while other tasks are unfinished: run the task's own test file, and leave whole-project builds and suites to the last task. A task that removes or renames something also updates every file that uses it.
- dependsOn: the tasks of this workstream whose files this task needs. Tasks with no dependency between them are built at the same time in one checkout, so a task's test must not need the files of a task it does not depend on. No cycles.
- List last the task that completes the workstream (final wiring or assembly). It depends on the others and also runs the workstream's own checks.
"""


def _tests(item, checks):
    """How to test a workstream that runs as one task: the plan's checks for it."""
    named = [*(item.get("checks") or []), *(item.get("fixes") or [])]
    return [{"file": str(c.get("file") or ""), "command": str(c.get("fixCommand") or c.get("command") or ""),
             "scenario": str(c.get("scenario") or c.get("goal") or c.get("description") or "")}
            for c in checks if c.get("id") in named and (c.get("fixCommand") or c.get("command"))]


def dispatch(i):
    """One architect session per workstream, all at once, as one Conductor fork."""
    from common.round_graph import PLAN_GRAPH
    from swarm import coder_rounds, spec, tasks
    plan, work, run = i["plan"], i["workdir"], i["runId"]
    saved = blackboard.backend_from_env().get(f"coder-plans/{run}/{i.get('revision')}") if i.get("revision") else None
    sections = json.loads(saved).get("sections", {}) if saved else {}
    checks = spec.merge_checks(spec.read_checks(work), plan)
    common = (f"Request\n{i['request']}\nInterfaces\n{plan.get('contract', '')}\n"
              "Workstreams of the accepted plan. Other architects break the others down at the same time.\n"
              + json.dumps([{k: it.get(k) for k in ("id", "title", "kind", "dependsOn")} for it in plan["items"]])
              + "\n" + RULES)
    jobs, inputs = {}, {}
    for n, item in enumerate(plan["items"]):
        prompt = (common + "Your workstream\n" + json.dumps(item)
                  + "\nIts design\n" + str((sections.get("owner/" + item["id"]) or {}).get("design", ""))
                  + "\nIts own checks\n" + json.dumps(_tests(item, checks))
                  + "\nOf its files, these exist today\n"
                  + json.dumps([p for p in item.get("owns") or [] if Path(work, p).is_file()]))
        ref = f"tasks_{n}_{tasks._ref(item['id'])}".replace("-", "_")
        jobs[ref] = item["id"]
        inputs[ref] = dict(
            assignment=f"Break workstream {item['id']} into small, separately testable tasks.",
            worktreePath=work, templateKey="swarm_coder_section",
            promptPath=prompt_files.stash(work, ref, prompt, {"assignment": prompt}),
            modelRole="design", modelResolution=i["modelResolution"], skills=i.get("skills"), sharedTree=True,
            effort="medium", tools=[], allowedTools=[], allowedWriteRoots=[],
            schema=record(tasks=dict(coder_rounds.TASKS, minItems=1)),
            feedbackRunId=run, feedbackItem="tasks/" + item["id"], spendRunId=run,
            spendAuthor="architect:tasks/" + item["id"])
    # A failed session leaves its workstream as one task. It never ends the run.
    leaves = [dict(name="coding_agent", type="SIMPLE", taskReferenceName=ref, optional=True,
                   inputParameters={key: "${workflow.input." + ref + "." + key + "}" for key in inputs[ref]})
              for ref in jobs]
    if len(leaves) == 1:
        steps = leaves
    else:
        steps = [dict(name="fork", type="FORK_JOIN", taskReferenceName="task_sections",
                      forkTasks=[[leaf] for leaf in leaves]),
                 dict(name="join", type="JOIN", taskReferenceName="task_sections_join", joinOn=list(jobs))]
    definition = dict(name=PLAN_GRAPH, version=1, schemaVersion=2, tasks=steps, inputTemplate=inputs,
                      description="Break each workstream into tasks",
                      outputParameters={"parts": {ref: {"structured": "${" + ref + ".output.structured}"}
                                                  for ref in jobs}})
    return dict(jobs=jobs, workflowDefinition=definition)


def _area(item, answer, others):
    """One workstream's tasks. The last one completes the workstream."""
    ws = item["id"]
    answered = (answer or {}).get("tasks") or []
    if not answered:
        raise ValueError("The architect returned no tasks")

    def name(tid):
        slug = re.sub(r"[^a-z0-9]+", "-", str(tid).lower()).strip("-")
        return slug if slug.startswith(ws + "-") else f"{ws}-{slug}"
    ids = [name(row["id"]) for row in answered]
    if len(set(ids)) != len(ids):
        raise ValueError("Two tasks share an id")
    result = []
    for tid, row in zip(ids, answered):
        owns = list(dict.fromkeys(str(p).strip().removeprefix("./") for p in row["owns"]))
        # A dependency names a task of this workstream, or another workstream of the plan.
        needs = {name(d) if name(d) in ids else d for d in row["dependsOn"] if name(d) in ids or d in others}
        result.append({"id": tid, "title": row["title"], "kind": item.get("kind") or "feature", "brief": row["brief"],
                       "owns": owns, "dependsOn": sorted(needs - {tid}), "tests": row["tests"], "workstream": ws})
    last = result[-1]
    claimed = {p for task in result for p in task["owns"]}
    last["owns"] += [p for p in item.get("owns") or [] if p not in claimed]
    needed = {d for task in result for d in task["dependsOn"]}
    last["dependsOn"] = sorted(set(last["dependsOn"]) | {t["id"] for t in result[:-1] if t["id"] not in needed})
    return result


def merge(plan, areas, checks):
    """Every workstream as its tasks, in one dependency graph."""
    final = {ws: area[-1]["id"] for ws, area in areas.items()}
    items = []
    for item in plan["items"]:
        if item["id"] in areas:
            group = copy.deepcopy(areas[item["id"]])
            # The task that completes a workstream also runs the workstream's own checks.
            group[-1]["tests"] = [*group[-1]["tests"], *_tests(item, checks)]
        else:
            group = [{"id": item["id"], "title": item.get("title") or item["id"], "kind": item.get("kind") or "feature",
                      "brief": item.get("brief") or "", "owns": item.get("owns") or [],
                      "dependsOn": item.get("dependsOn") or [], "tests": _tests(item, checks)}]
        for task in group:
            deps = task["dependsOn"]
            if task.get("workstream") and not any(d.startswith(item["id"] + "-") for d in deps):
                # A task that needs none of its own workstream's tasks waits for what the workstream waited for.
                deps = [*deps, *(item.get("dependsOn") or [])]
            # A dependency on a broken-down workstream is a dependency on the task that completes it.
            task["dependsOn"] = sorted({final.get(d, d) for d in deps} - {task["id"]})
        items += group
    return {**copy.deepcopy(plan), "items": items}


def graph(i):
    """Put every task into one dependency graph: the plan execution runs and the board tracks."""
    from swarm import coder_rounds, spec
    plan, work, run = i["plan"], i["workdir"], i["runId"]
    checks = spec.merge_checks(spec.read_checks(work), plan)
    others = {it["id"] for it in plan["items"]}
    areas, whole = {}, {}
    for ref, ws in (i.get("jobs") or {}).items():
        item = next(it for it in plan["items"] if it["id"] == ws)
        try:
            area = _area(item, ((i.get("parts") or {}).get(ref) or {}).get("structured"), others - {ws})
            problems = coder_rounds.graph_problems(merge(plan, {**areas, ws: area}, checks)["items"])
            if problems:
                raise ValueError(" ".join(problems))
            areas[ws] = area
        except (ValueError, KeyError, TypeError) as exc:
            # The workstream runs as one task.
            whole[ws] = str(exc)[:2000]
    result = merge(plan, areas, checks)
    with execution.record(run, coder_rounds.STATE) as state:
        state["plan"] = result
    coder_rounds.track(run, result["items"])
    summary = dict(tasks=len(result["items"]), brokenDown={ws: len(area) for ws, area in areas.items()},
                   keptWhole=whole, graph={it["id"]: it["dependsOn"] for it in result["items"]})
    blackboard.post_fact(run, "architect", FACT, summary)
    return summary

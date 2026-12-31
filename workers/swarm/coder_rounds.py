"""Execution: a loop with a dependency graph inside it.

The architect's tasks form one graph. An iteration runs every task that is not delivered.
A task starts when the tasks it depends on are delivered. It is one coding agent session,
which builds the task, tests it and fixes it until its tests pass, then reports delivered
or not delivered. A task that is not delivered leaves the architect a note with the reason,
and the tasks that depend on it are skipped with a note. Between iterations the architect
replans from the notes. The run is delivered when every task is, and ends incomplete after
ROUNDS iterations.
"""
import copy
import json
from graphlib import CycleError, TopologicalSorter

from common import blackboard, execution, team_board
from swarm.coder_plan import NAMES, TEXT, record, rows

ROUNDS = 5
STATE = "bounded-build"
TEMPLATE = "swarm_coder_task"

# What the architect gives for a task: what to build, how to test, what it needs first.
TASKS = rows(id=dict(TEXT, pattern="^[a-z][a-z0-9-]*$"), title=TEXT, brief=TEXT, owns=NAMES, dependsOn=NAMES,
             tests=rows(file=TEXT, command=TEXT, scenario=TEXT))
# What the coding agent reports for it.
RESULT = record(delivered={"type": "boolean"}, summary=TEXT, files=NAMES, reason={"type": "string"})


def graph_problems(items):
    """The one thing execution needs of the tasks: they form a graph."""
    ids = [t["id"] for t in items]
    problems = [f"Two tasks share the id {name}. Give each task its own id."
                for name in sorted({n for n in ids if ids.count(n) > 1})]
    known = set(ids)
    for task in items:
        unknown = sorted(set(task.get("dependsOn") or []) - known)
        if unknown:
            problems.append(f"{task['id']} depends on {', '.join(unknown)}, which the plan does not contain. "
                            "Name a task of the plan or remove the dependency.")
    try:
        TopologicalSorter({t["id"]: set(t.get("dependsOn") or []) & known for t in items}).prepare()
    except CycleError as exc:
        problems.append("These tasks depend on each other in a cycle: " + " -> ".join(map(str, exc.args[1]))
                        + ". Remove one of the dependencies.")
    return problems


def track(run, tasks):
    """The tasks are what the board tracks."""
    for task in tasks:
        team_board.post_item(run, "architect", {
            "id": task["id"], "title": task.get("title") or task["id"], "description": task.get("brief") or "",
            "kind": task.get("kind") or "feature", "dependsOn": task.get("dependsOn") or [],
            "replaceDependsOn": True, "files": task.get("owns") or [],
            "testCommands": [t["command"] for t in task.get("tests") or []]})


def compile(i, messages):
    """This iteration's graph: every task that is not delivered, one coding agent session each."""
    from common import prompt_files, round_graph
    from swarm import tasks as names
    from swarm.coder_graph import compile_graph
    run, work, number = i["runId"], i["workdir"], int(i["number"])
    with execution.record(run, STATE) as state:
        plan = copy.deepcopy(state["plan"])
        delivered = set(state.get("delivered", []))
        notes = copy.deepcopy(state.get("notes", {}))
    by_id = {t["id"]: t for t in plan["items"]}
    todo = [t for t in plan["items"] if t["id"] not in delivered]
    if not todo:
        steps = [dict(name="idle", taskReferenceName="idle", type="INLINE",
                      inputParameters=dict(evaluatorType="graaljs", expression="true"))]
        return dict(tasks=[], workflowDefinition=dict(name=round_graph.WORK_GRAPH, version=1, schemaVersion=2,
                                                      tasks=steps, outputParameters={"tasks": []}))
    inputs, streams = {}, []
    for n, task in enumerate(todo):
        name = task["id"]
        ref = f"t{n}_{names._ref(name)}".replace("-", "_")
        note = notes.get(name)
        context = dict(
            request=i["request"], interfaces=str(plan.get("contract") or ""),
            task=json.dumps({"id": name, "title": task.get("title"), "brief": task.get("brief"),
                             "files": task.get("owns") or [], "iteration": number}, indent=1),
            tests=json.dumps(task.get("tests") or [], indent=1),
            prerequisites=json.dumps([{"id": d, "title": by_id[d].get("title"), "files": by_id[d].get("owns") or []}
                                      for d in task.get("dependsOn") or [] if d in by_id], indent=1),
            previous=("The previous iteration did not deliver this task. Its note:\n" + json.dumps(note, indent=1))
            if note else "",
            steering=("Steering from the people following this run:\n" + json.dumps(messages, indent=1))
            if messages else "")
        # The prompt travels as a file: Conductor would substitute every ${...} a brief quotes.
        prompt = json.dumps(context, sort_keys=True)
        inputs[ref] = dict(
            worktreePath=work, templateKey=TEMPLATE, promptPath=prompt_files.stash(work, f"i{number}_{ref}", prompt, context),
            schema=RESULT, modelRole="code", modelResolution=i["modelResolution"], skills=i.get("skills"),
            sharedTree=True, feedbackRunId=run, feedbackCorrelationId=run, feedbackItem=name,
            spendRunId=run, spendAuthor="agent:" + name)
        mark = dict(runId=run, workdir=work, number=number, phase="execution", task=name)
        streams.append(dict(id=name, dependsOn=[d for d in task.get("dependsOn") or [] if d in by_id and d not in delivered], tasks=[
            dict(name="swarm_coder_checkpoint", type="SIMPLE", taskReferenceName=ref + "_start",
                 inputParameters=dict(mark, stage="task_start")),
            dict(name="if_ready", type="SWITCH", taskReferenceName=ref + "_if_ready", evaluatorType="value-param",
                 expression="route", inputParameters={"route": "${" + ref + "_start.output.route}"}, defaultCase=[],
                 decisionCases={"run": [
                     # A session that fails is a task that is not delivered. It never ends the graph.
                     dict(name="coding_agent", type="SIMPLE", taskReferenceName=ref, optional=True,
                          inputParameters={k: "${workflow.input." + ref + "." + k + "}" for k in inputs[ref]})]}),
            dict(name="swarm_coder_checkpoint", type="SIMPLE", taskReferenceName=ref + "_done",
                 inputParameters=dict(mark, stage="task_done", route="${" + ref + "_start.output.route}",
                                      result="${" + ref + ".output.structured}", status="${" + ref + ".output.status}"))]))
    # The console draws the iteration's graph from this record.
    blackboard.post_fact(run, "architect", names.ROUND_KIND, {
        "round": number, "compiled": True, "items": todo, "deps": {t["id"]: t.get("dependsOn") or [] for t in todo}})
    definition = dict(name=round_graph.WORK_GRAPH, version=1, schemaVersion=2, tasks=compile_graph(streams),
                      inputTemplate=inputs, description=f"Iteration {number}: build every task that is not delivered",
                      outputParameters={"tasks": [t["id"] for t in todo]})
    return dict(tasks=[t["id"] for t in todo], workflowDefinition=definition)


def task_start(i):
    """A task starts when everything it depends on is delivered. Otherwise it is skipped with a note."""
    run, number, name = i["runId"], int(i["number"]), i["task"]
    with execution.record(run, STATE) as state:
        task = next(t for t in state["plan"]["items"] if t["id"] == name)
        waits = sorted(set(task.get("dependsOn") or []) - set(state.get("delivered", [])))
        if waits:
            reason = "Skipped: it depends on " + ", ".join(waits) + ", which did not deliver."
            state.setdefault("notes", {})[name] = dict(status="skipped", round=number, waitsFor=waits, reason=reason)
            state.setdefault("results", {}).setdefault(str(number), {})[name] = "skipped"
    if waits:
        team_board.set_state(run, "harness", name, team_board.BLOCKED, waiting_for="architect", reason=reason)
        return dict(route="skip", reason=reason, notDelivered=waits)
    team_board.set_state(run, "agent:" + name, name, team_board.IN_PROGRESS, attempt=number,
                         reason=f"iteration {number}")
    return dict(route="run")


def task_done(i):
    """Mark the task delivered, or leave the architect a note saying why it was not."""
    run, number, name = i["runId"], int(i["number"]), i["task"]
    if i.get("route") != "run":
        return dict(status="skipped", delivered=False)
    result = i["result"] if isinstance(i.get("result"), dict) else {}
    delivered = result.get("delivered") is True
    reason = "" if delivered else str(
        result.get("reason") or result.get("summary")
        or f"The coding agent ended without a result ({i.get('status') or 'no status'}).")[-4000:]
    with execution.record(run, STATE) as state:
        done = set(state.get("delivered", []))
        notes = state.setdefault("notes", {})
        if delivered:
            done.add(name)
            notes.pop(name, None)
        else:
            done.discard(name)
            notes[name] = dict(status="not_delivered", round=number, reason=reason, files=result.get("files") or [])
        state["delivered"] = sorted(done)
        state.setdefault("results", {}).setdefault(str(number), {})[name] = "delivered" if delivered else "not_delivered"
    if delivered:
        team_board.set_state(run, "agent:" + name, name, team_board.DONE, attempt=number,
                             reason=str(result.get("summary") or "")[:600])
    else:
        team_board.set_state(run, "agent:" + name, name, team_board.BLOCKED, attempt=number,
                             waiting_for="architect", reason="Not delivered: " + reason[:1500])
    return dict(status="delivered" if delivered else "not_delivered", delivered=delivered, reason=reason)


def outcome(i):
    """What this iteration delivered. Its work is committed to the run's branch."""
    from common import git
    run, work, number = i["runId"], i["workdir"], int(i["number"])
    git.stage_all(work)
    if git.git(work, "diff", "--cached", "--quiet", check=False).code:
        git.git(work, "commit", "--quiet", "--no-verify", "-m", f"Iteration {number}")
    with execution.record(run, STATE) as state:
        results = state.get("results", {}).get(str(number), {})
        done = set(state.get("delivered", []))
        planned = [t["id"] for t in state["plan"]["items"]]
        result = dict(delivered=sorted(k for k, v in results.items() if v == "delivered"),
                      notDelivered=sorted(k for k, v in results.items() if v == "not_delivered"),
                      skipped=sorted(k for k, v in results.items() if v == "skipped"),
                      complete=set(planned) <= done, outstanding=[t for t in planned if t not in done],
                      head=git.head(work))
        state.setdefault("outcomes", {})[str(number)] = result
    return result


def conclude(i, messages):
    """Accept, run another iteration, or end incomplete with the outstanding notes."""
    run, number = i["runId"], int(i["number"])
    with execution.record(run, STATE) as state:
        result = dict(state.get("outcomes", {}).get(str(number)) or {})
        notes = copy.deepcopy(state.get("notes", {}))
    if not result:
        raise ValueError("Missing outcome for this iteration")
    late = [m for m in messages if m not in (i.get("opened") or [])]
    good = result["complete"] and not late
    total = number + int(i.get("usedPasses") or 0)
    if good:
        why = "Every task was delivered."
    else:
        parts = [f"{name}: {note['reason']}" for name, note in sorted(notes.items())]
        if late:
            parts.append("Steering arrived during the iteration. The architect applies it next.")
        why = " ".join(parts) or "Work is outstanding."
    action = "accepted" if good else "incomplete" if total >= ROUNDS else "retry"
    items = [dict(id=name, **note) for name, note in sorted(notes.items())]
    return dict(action=action, totalPasses=total, assessment=why[:6000], delivered=good, items=items,
                outstanding=result.get("outstanding", []), messages=messages,
                pendingMessages=[m["id"] for m in late])


def replan_packet(i, messages):
    """What the architect reads between iterations: the tasks, what is delivered and every note."""
    with execution.record(i["runId"], STATE) as state:
        plan = copy.deepcopy(state["plan"])
        delivered = list(state.get("delivered", []))
        notes = copy.deepcopy(state.get("notes", {}))
    prompt = (
        "You are the architect between two iterations of execution. The plan is a graph of tasks. One coding "
        "agent builds each task, tests it and reports delivered or not delivered. Below are the tasks, the ones "
        "delivered, and a note for each of the others: a not_delivered note carries the coding agent's reason, a "
        "skipped note names the tasks it waited for. Every task that is not delivered runs again in the next "
        "iteration. Change the plan so that it can deliver: correct a brief, a test or an interface, add a missing "
        "dependency, give a file to the task that needs it, split a task that is too large, or add a task. "
        "Return under tasks only the tasks you change or add, each one whole: what to build, how to test, the "
        "files it writes and the tasks it needs first. A task you leave out stays as it is and runs again with "
        "its note. To change a delivered task, list it under reopen with the reason. To drop a task that is no "
        "longer needed, list it under retire with the reason. Dependencies must not form a cycle.\n"
        + json.dumps(dict(request=i["request"], interfaces=plan.get("contract"), tasks=plan["items"],
                          delivered=delivered, notes=notes, steering=messages)))
    return dict(prompt=prompt, schema=record(tasks=TASKS, reopen=rows(id=TEXT, reason=TEXT),
                                             retire=rows(id=TEXT, reason=TEXT), assessment=TEXT))


def replan_check(i, messages):
    """Apply the architect's replan. A replan that is not a graph leaves the plan as it was."""
    run, number = i["runId"], int(i["number"])
    answer = i["verdict"] if isinstance(i.get("verdict"), dict) else {}
    with execution.record(run, STATE) as state:
        plan = state["plan"]
        delivered = set(state.get("delivered", []))
        notes = state.setdefault("notes", {})
        reopened = {r["id"]: r["reason"] for r in answer.get("reopen") or [] if r["id"] in delivered}
        retired = {r["id"] for r in answer.get("retire") or []} - delivered
        tasks = {t["id"]: copy.deepcopy(t) for t in plan["items"] if t["id"] not in retired}
        changed = []
        for row in answer.get("tasks") or []:
            # Delivered work changes only when the architect reopens it.
            if row["id"] in delivered and row["id"] not in reopened:
                continue
            tasks[row["id"]] = {**tasks.get(row["id"], {}), **row}
            changed.append(row["id"])
        for task in tasks.values():
            task["dependsOn"] = [d for d in task.get("dependsOn") or [] if d in tasks and d != task["id"]]
        problems = graph_problems(list(tasks.values()))
        if problems:
            notes["architect"] = dict(status="not_delivered", round=number,
                                      reason="The replan was not applied: " + " ".join(problems))
            return dict(route="kept", problems=problems)
        notes.pop("architect", None)
        state["plan"] = {**plan, "items": list(tasks.values())}
        for name, reason in reopened.items():
            notes[name] = dict(status="reopened", round=number, reason=reason)
        for name in retired:
            notes.pop(name, None)
        state["delivered"] = sorted(delivered - set(reopened))
        state.setdefault("replans", {})[str(number)] = dict(
            changed=changed, reopen=answer.get("reopen") or [], retire=answer.get("retire") or [],
            assessment=answer.get("assessment"))
        tracked = [tasks[name] for name in changed]
    track(run, tracked)
    for name, reason in reopened.items():
        team_board.set_state(run, "architect", name, team_board.REOPENED, reason=reason)
    return dict(route="ready", problems=[], changed=changed, reopened=sorted(reopened), retired=sorted(retired))

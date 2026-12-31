"""The console's view and editor over a run's board.

A run's shared state does not live in Conductor — it lives on the append-only blackboard
(``common.blackboard``). §4.8's principle is
that *the boards are the single source of truth and every UI is a view + editor over them*: a human
action in any surface is a **board write, the exact write a monitor or agent makes**. So this module
reuses the workers' pure board read-model (``common.team_board``) rather than reimplementing it, and
steering is literally ``post_directive`` / ``set_state`` authored by ``human``.

The projection and the steering helpers take no HTTP request, so they are unit-testable without a
socket; ``app.py`` serves them.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

# The board read-model and blackboard live in the workers package. Add it to the path, so the console
# reuses exactly the fold the Lead/monitor use — no divergent second implementation.
_WORKERS = Path(__file__).resolve().parents[1] / "workers"
if str(_WORKERS) not in sys.path:
    sys.path.insert(0, str(_WORKERS))

from common import actors, budget_gate, file_ownership, team_board  # noqa: E402

from common import csf_home


def current_author() -> str:
    """Who is steering from this process (H16): the registered actor for ``SWARM_ACTOR_TOKEN``, stamped as
    ``human:<email>``. Without a registered token the write is still recorded, but as plain ``human`` —
    which workers rank as an agent, never as a human with override authority."""
    actor = actors.resolve(os.environ.get("SWARM_ACTOR_TOKEN"))
    return actor["author"] if actor else "human"


def _default_blackboard_dir() -> str:
    return os.environ.get("SWARM_BLACKBOARD_DIR") or str(csf_home.state() / "blackboard")


def _use_board_dir(blackboard_dir: str | None) -> None:
    os.environ["SWARM_BLACKBOARD_DIR"] = blackboard_dir or _default_blackboard_dir()


# ─────────────────────────────── projection (read) ────────────────────────────
def item_times(correlation_id: str, *, now: float | None = None) -> dict[str, dict]:
    """How long each item has taken, from the board's own record of its states: ``{item: {seconds, workSeconds,
    reviewSeconds, running}}``. ``work`` is the time it was with its agent (in progress), ``review`` the time
    with its reviewer; time spent waiting in the backlog, blocked or reopened is not counted."""
    import time
    from common import blackboard as bb
    open_phase = {team_board.IN_PROGRESS: "workSeconds", team_board.REVIEW: "reviewSeconds"}
    out: dict[str, dict] = {}
    for fact in sorted(bb.read_facts(correlation_id, kind="state"), key=lambda f: float(f.get("ts") or 0)):
        data = fact.get("data") or {}
        item, ts = str(data.get("item") or ""), float(fact.get("ts") or 0)
        if not item:
            continue
        t = out.setdefault(item, {"workSeconds": 0.0, "reviewSeconds": 0.0, "_phase": None, "_since": 0.0})
        if t["_phase"]:
            t[t["_phase"]] += max(ts - t["_since"], 0.0)
        t["_phase"] = None if data.get("waitingFor") else open_phase.get(str(data.get("state")))
        t["_since"] = ts
    at = time.time() if now is None else now
    for t in out.values():
        phase, since = t.pop("_phase"), t.pop("_since")
        if phase:
            t[phase] += max(at - since, 0.0)
        t["running"] = bool(phase)
        t["workSeconds"], t["reviewSeconds"] = round(t["workSeconds"]), round(t["reviewSeconds"])
        t["seconds"] = t["workSeconds"] + t["reviewSeconds"]
    return {item: t for item, t in out.items() if t["seconds"] or t["running"]}


def project_board(correlation_id: str, *, blackboard_dir: str | None = None) -> dict:
    """Fold a run's board into a human-facing view: the rollup (H7), items sorted for a kanban, the
    learning/review boards, shared-file owners, and aggregate spend. Pure read over the blackboard."""
    _use_board_dir(blackboard_dir)
    board = team_board.fold_board(correlation_id)
    # QA's work planned in a build is not the build's: neither shown nor counted (team_board.for_qa).
    board = {**board, "items": {k: v for k, v in board["items"].items() if not team_board.for_qa(v)}}
    rollup = team_board.board_rollup(board)
    order = {team_board.IN_PROGRESS: 0, team_board.REVIEW: 1, team_board.REOPENED: 2,
             team_board.READY: 3, team_board.BACKLOG: 4, team_board.BUDGET: 5, team_board.BLOCKED: 6, team_board.DONE: 7}
    times = item_times(correlation_id)
    items = sorted(({**it, "timing": times.get(str(it.get("id")))} for it in board["items"].values()),
                   key=lambda it: (order.get(it.get("state"), 9),
                                   -float(it.get("priority") or 0), str(it.get("id"))))
    return {
        "correlationId": correlation_id,
        "rollup": rollup,
        "items": items,
        "lessons": board["lessons"],
        "reviews": board["reviews"],
        "directives": board["directives"],
        "owners": file_ownership.owner_map(correlation_id),
        "spend": budget_gate.read_spend(correlation_id),
    }


def _revision_checks(revision):
    """Use the generated check order, including checks Conductor has yet to schedule."""
    checks = {}
    for value in (revision.get("input") or {}).values():
        group = value.get("group") if isinstance(value, dict) else None
        if isinstance(group, dict) and group.get("workstream"):
            owner = group["workstream"]["id"]
            for check in group["checks"]:
                checks[owner, check["id"]] = check
    attempts = {}
    for task in revision.get("tasks") or []:
        data = task.get("inputData") or {}
        attempt = task.get("iteration") or 1
        if task.get("taskType") == "swarm_item_prep":
            attempts[(data.get("item") or {}).get("id")] = attempt
        if task.get("taskType") != "check_run":
            continue
        group = data.get("group") or {}
        owner = (group.get("workstream") or {}).get("id")
        output = task.get("outputData") or {}
        for check in group.get("checks") or []:
            row = next((r for r in output.get("results") or [] if r["id"] == check["id"]), {})
            checks[owner, check["id"]] = {**check, **row, "status": task.get("status"),
                                          "startTime": task.get("startTime"), "attempt": attempt,
                                          "deferredBy": output.get("deferredBy")}
    return checks, attempts


def _test_status(row):
    from common import check_outcomes
    if row.get("deferredBy"):
        return team_board.BLOCKED, "Prerequisite did not pass"
    if row.get("status") == "IN_PROGRESS" or (row.get("status") == "SCHEDULED" and row.get("startTime")):
        return team_board.IN_PROGRESS, "Running"
    if row.get("status") == "SCHEDULED":
        return team_board.READY, "Queued"
    if row.get("status") in ("FAILED", "TIMED_OUT", "CANCELED", "FAILED_WITH_TERMINAL_ERROR"):
        return team_board.BLOCKED, row["status"].replace("_", " ").capitalize()
    if "exitCode" not in row and not row.get("outcome"):
        return team_board.BACKLOG, "Awaiting result"
    outcome = row.get("outcome") or check_outcomes.classify(row)
    if outcome == "PASS" and row.get("exitCode", 0) == 0:
        return team_board.DONE, "Passed"
    if outcome == "ASSERTION_FAILED":
        return team_board.BLOCKED, "Failed"
    return team_board.BLOCKED, outcome.replace("_", " ").capitalize()


def show_workstream_tests(view, facts, workflow, fetch):
    """Show tests in the graph without creating extra assignments or steering targets."""
    from common import round_graph
    # Historic executions recorded the child ID in the rounds output.
    prior_child = next((t["outputData"]["revisionWorkflow"] for t in reversed(workflow.get("tasks") or [])
                        if t.get("referenceTaskName") == "rounds" and
                        (t.get("outputData") or {}).get("revisionWorkflow")), None)
    work_graphs = [t for t in workflow.get("tasks") or []
                   if t.get("taskType") == "SUB_WORKFLOW" and t.get("taskDefName") in round_graph.WORK_GRAPH_NAMES]
    # The component and integration children share a registered workflow name.
    # The parent's task reference identifies their roles and the pass they belong to.
    graph_task = next((t for t in reversed(work_graphs)
                       if t["referenceTaskName"].partition("__")[0] != "integration"), {})
    plans, reports, results = {}, {}, {}
    current = None
    for fact in facts:
        data = fact.get("data") or {}
        kind = fact.get("kind")
        if kind == "swarm_round" and not data.get("seededFrom"):
            current = data.get("round")
            plans[current] = {item["id"]: item for item in data.get("items") or []
                              if isinstance(item, dict) and item.get("id")}
        elif kind == "swarm_report":
            reports[data.get("round"), data.get("item")] = data
        elif kind == "swarm_coder_check" and data.get("item"):
            results[current, data["item"], data["id"]] = data
    # The work graph records each group of parallel checks. Older revisions
    # without batches ran their checks in sequence.
    lifecycle = ((workflow.get("workflowName") or workflow.get("workflowType")) == "swarm_coder" and
                any((t.get("taskReferenceName") or t.get("referenceTaskName")) == "plan"
                    for t in (workflow.get("workflowDefinition") or {}).get("tasks", [])
                     or workflow.get("tasks", [])))
    has_graph = bool(graph_task or prior_child or results)
    if not lifecycle and not has_graph and not any(it.get("workstreamChecks") for plan in plans.values() for it in plan.values()):
        return
    revision = {}
    child = graph_task.get("subWorkflowId") or prior_child
    if fetch and child and (lifecycle or workflow.get("status") in ("RUNNING", "PAUSED")):
        revision = fetch(child) or {}
    active_round = (revision.get("input") or {}).get("round")
    # While Conductor starts a new revision, the last completed child can still
    # be the last one in the task list. Its states belong to the previous round.
    if current is not None and active_round is not None and active_round != current:
        revision = {}
    final_checks = {}
    if fetch and revision:
        expanded = []
        for node in revision.get("tasks", []):
            expanded.append(node)
            if node.get("taskDefName") == round_graph.CODING_LOOP and node.get("subWorkflowId"):
                owner = fetch(node["subWorkflowId"]) or {}
                expanded.extend(owner.get("tasks", []))
        _, suffix, number = graph_task.get("referenceTaskName", "").partition("__")
        same_pass = f"integration{suffix}{number}"
        integration = next((t for t in reversed(work_graphs) if t["referenceTaskName"] == same_pass), {})
        if integration.get("subWorkflowId"):
            final_checks, _ = _revision_checks(fetch(integration["subWorkflowId"]) or {})
        revision = {**revision, "tasks": expanded}
    live, attempts = _revision_checks(revision)
    live.update(final_checks)
    cards = {it["id"]: it for it in view["items"]}
    details = view["testDetails"] = {}

    def test_node(number, owner, name, row, deps, *, show_name=False, attempt=None):
        state, label = _test_status(row)
        test_id = f"@test/{number}/{quote(owner, safe='')}/{quote(name, safe='')}"
        while test_id in cards or test_id in details:
            test_id += "_"
        details[test_id] = {k: row[k] for k in ("command", "exitCode") if k in row}
        return dict(id=test_id, title=f"{owner} test · {name}" if show_name else f"{owner} test",
                    testId=name, owner=owner, dependsOn=deps, state=state, result=label,
                    seconds=row.get("seconds"), attempt=row.get("attempt") or attempt)

    for graph in view["rounds"]:
        number = graph["round"]
        if workflow.get("status") in ("COMPLETED", "TERMINATED", "TIMED_OUT", "FAILED"):
            graph["running"] = False
        expanded, ends = [], {}
        for node in graph["items"]:
            owner = node["id"]
            item = plans.get(number, {}).get(owner, {})
            expanded.append(node)
            if not has_graph and not item.get("workstreamChecks"):
                continue
            report = reports.get((number, owner), {})
            reported = {row["id"]: row for row in report.get("ownChecks") or []}
            names = dict.fromkeys([*(item.get("checks") or []), *(item.get("fixes") or []), *(item.get("integrationChecks") or []), *reported])
            rows = {}
            for name in names:
                row = results.get((number, owner, name), reported.get(name, {}))
                if number == active_round:
                    row = live.get((owner, name), row)
                    if attempts.get(owner, 0) > row.get("attempt", 1):
                        row = {k: row[k] for k in ("command", "n") if k in row}
                rows[name] = row
            if not rows:
                continue
            tests = []
            for name in sorted(rows, key=lambda key: rows[key].get("n", 0)):
                row = rows[name]
                attempt = (attempts.get(owner) if number == active_round else None) or report.get("attempt")
                tests.append(test_node(number, owner, name, row, [owner], show_name=len(rows) > 1, attempt=attempt))
            expanded.extend(tests)
            if has_graph or item.get("testBatches"):
                prior = [owner]
                by_check = {t["testId"]: t for t in tests}
                batches = item.get("testBatches") or [[t["testId"]] for t in tests]
                for batch in batches:
                    for name in batch:
                        by_check[name]["dependsOn"] = prior
                    prior = [by_check[name]["id"] for name in batch]
                ends[owner] = prior
            if any(test["state"] != team_board.BACKLOG for test in tests) and node["state"] == team_board.IN_PROGRESS:
                node["state"] = team_board.DONE
            if owner in cards:
                cards[owner]["implementation"] = "Completed" if report.get("done") else "Assigned"
                cards[owner]["workstreamTests"] = {name: row.get("outcome") or "Awaiting result" for name, row in rows.items()}
        if number == active_round:
            # A selective repair can exercise integration checks owned by an already accepted
            # component. Show those actual checks without inventing a second coding assignment.
            pass_owners = list(plans.get(number, {}))
            for (owner, name), row in final_checks.items():
                if owner not in pass_owners:
                    expanded.append(test_node(number, owner, name, row, pass_owners, show_name=True))
        if len(expanded) == len(graph["items"]):
            continue
        for node in graph["items"]:
            node["dependsOn"] = [stage for dep in node["dependsOn"] for stage in ends.get(dep, [dep])]
        deps = {it["id"]: it["dependsOn"] for it in expanded}
        levels = round_graph.levels(list(deps), deps)
        graph["numbers"]["tests"] = len(expanded) - len(graph["items"])
        graph["items"] = expanded
        graph["waves"] = [[] for _ in range(max(levels.values()))]
        graph["numbers"]["stages"] = len(graph["waves"])
        for node in expanded:
            node["wave"] = levels[node["id"]]
            graph["waves"][node["wave"] - 1].append(node["id"])
    if lifecycle:
        _run_graph(view, workflow, revision, plans, fetch)


def show_components(view, workflow, fetch):
    """The components of a swarm_coder_v3 run and each round's graph. The board has the components and their results.
    What a round is building now is in Conductor, in the workflow that builds them."""
    from common import round_graph
    tasks = {t["referenceTaskName"]: t for t in workflow.get("tasks") or []}
    graphs = {t.get("iteration") or 1: t for ref, t in tasks.items()
              if ref.split("__")[0] == "component_graph" and (t.get("outputData") or {}).get("built_by")}
    # A follow-up's board also has what the earlier run left open. This run has a plan of its own.
    names = set().union(*(set((t["outputData"].get("overview") or {})) for t in graphs.values()))
    items = {it["id"]: it for it in view["items"] if it["id"] in names}
    facts, spans, seconds = [], {}, {}
    for number, graph in sorted(graphs.items()):
        built_by = graph["outputData"]["built_by"]
        call = tasks.get(f"components__{number}") or {}
        child = (fetch(call["subWorkflowId"]) or {}) if fetch and call.get("subWorkflowId") else {}
        builds = {t["referenceTaskName"].removeprefix("build_"): t for t in child.get("tasks") or []
                  if t.get("taskType") == "SUB_WORKFLOW"}
        start = (call.get("startTime") or graph.get("endTime") or 0) / 1000
        facts.append(dict(kind=round_graph.ROUND_KIND, ts=start, data=dict(
            round=number, compiled=True, startedAt=start,
            items=[dict(id=name, title=(items.get(name) or {}).get("title")) for name in built_by],
            deps={name: (items.get(name) or {}).get("dependsOn") or [] for name in built_by})))
        reviewed = (tasks.get(f"build_review__{number}") or {}).get("status") == "COMPLETED"
        for name, build in built_by.items():
            t = builds.get(build)
            if not t or not t.get("startTime"):
                continue
            ended = (t.get("endTime") or 0) / 1000
            running = _task_state(t) == team_board.IN_PROGRESS
            facts.append(dict(kind=round_graph.DISPATCH_KIND, ts=t["startTime"] / 1000, data=dict(round=number, item=name)))
            if ended:
                facts.append(dict(kind=round_graph.REPORT_KIND, ts=ended, data=dict(round=number, item=name)))
            spans.setdefault(number, {})[build] = (t["startTime"] / 1000, ended or time.time())
            took = seconds.setdefault(name, dict(workSeconds=0, reviewSeconds=0))
            took["workSeconds"] += round((ended or time.time()) - t["startTime"] / 1000)
            took.update(seconds=took["workSeconds"], running=running)
            if name in items and not reviewed:  # the review's verdict is on the board
                out = t.get("outputData") or {}
                state = team_board.IN_PROGRESS if running else team_board.DONE if out.get("delivered") else team_board.BLOCKED
                waits = ", ".join(out.get("blocked_by") or [])
                why = out.get("reason") or (f"Waits for {waits}." if waits else "It ended without a result.")
                items[name].update(state=state, reason=why if state == team_board.BLOCKED else "")
    for name, took in seconds.items():
        if name in items:
            items[name]["timing"] = took
    planning = _planning(tasks)
    view["items"] = list(planning.values()) + list(items.values())
    view["rollup"] = team_board.board_rollup({**view, "items": {**planning, **items}})
    view["rounds"] = round_graph.rounds(facts, items, now=time.time())
    for graph in view["rounds"]:
        graph["running"] = graph["running"] and workflow.get("status") in ("RUNNING", "PAUSED")
        built = list(spans.get(graph["round"], {}).values())  # one session has several components
        graph["numbers"].update(sessions=len(built), peakAtOnce=round_graph.peak(built))


def _planning(tasks):
    """The plan and its review as board items, in the state of their latest pass in Conductor: queued until it starts.
    None when the run has no planning."""
    if (tasks.get("needs_plan") or {}).get("outputData", {}).get("selectedCase") != "yes":
        return {}
    passes = {}
    for ref, t in tasks.items():
        name, _, number = ref.partition("__")
        if name in ("plan", "plan_review") and number.isdigit():
            passes.setdefault(name, {})[int(number)] = t
    plan, review = passes.get("plan") or {}, passes.get("plan_review") or {}
    last_plan, last_review = max(plan, default=0), max(review, default=0)
    plan_state = _task_state(plan[last_plan]) if last_plan else team_board.BACKLOG
    # A new plan pass is reviewed again, except the third, which has none.
    review_state = (team_board.BACKLOG if last_review < last_plan < 3 or not last_review
                    else _task_state(review[last_review]))
    if plan_state == team_board.DONE and not last_review and last_plan >= 3:
        review_state = team_board.DONE

    def item(id, title, state, runs):
        took = sum(round(((t.get("endTime") or time.time() * 1000) - t["startTime"]) / 1000)
                   for t in runs.values() if t.get("startTime"))
        return {"id": id, "title": title, "description": "", "kind": "plan", "dependsOn": [], "files": [],
                "acceptanceCriteria": [], "reviewCriteria": [], "checks": [], "priority": 0, "state": state,
                "attempt": max(runs, default=0), "assignee": "architect", "reason": "",
                "timing": dict(workSeconds=took, reviewSeconds=0, seconds=took, running=state == team_board.IN_PROGRESS)}
    return {"plan": item("plan", "Plan: requirements and design", plan_state, plan),
            "plan_review": item("plan_review", "Plan review", review_state, review)}


def _task_state(task):
    status = task.get("status")
    if status in ("COMPLETED", "SKIPPED", "COMPLETED_WITH_ERRORS"):
        return team_board.DONE
    if status == "SCHEDULED" and not task.get("startTime"):
        return team_board.READY
    if status in ("IN_PROGRESS", "SCHEDULED"):
        return team_board.IN_PROGRESS
    return team_board.BLOCKED if status else team_board.BACKLOG


def _run_graph(view, workflow, revision, plans, fetch=None):
    """Project the actual Build v2 execution, without posting synthetic work or changing the rollup."""
    from common import round_graph

    tasks = {t["referenceTaskName"]: t for t in workflow.get("tasks", [])}
    child = revision.get("tasks") or []
    current = (view["rounds"] or [{}])[-1]
    number = current.get("round", 1)
    nodes = []
    running = workflow.get("status") in ("RUNNING", "PAUSED")
    items = plans.get(number, {})
    used = {it["id"] for it in view["items"]}

    def stage(key, phase, title, deps, task=None, *, state=None, detail="", result="", historical=False):
        task = task or {}
        key = "@flow/" + key
        while key in used:
            key += "_"
        used.add(key)
        node = dict(id=key, title=title, phase=phase, flowStage=True, dependsOn=deps,
                    state=state or _task_state(task), detail=detail, result=result)
        if historical:
            node["historical"] = True
        if task.get("startTime") and task.get("endTime"):
            node["seconds"] = (task["endTime"] - task["startTime"]) / 1000
        nodes.append(node)
        return key

    plan = tasks.get("plan") or {}
    draft = (plan.get("outputData") or {}).get("structured") or {}
    assessment = tasks.get("assess") or {}
    change = (assessment.get("outputData") or {}).get("change") or {}
    before = []
    if assessment:
        detail = [change.get("why") or "Assess the requested change against the current project."]
        for key, label in (("retain", "Keep"), ("change", "Change"), ("add", "Add")):
            if change.get(key):
                detail.append(label + "\n" + "\n".join("• " + v for v in change[key]))
        before.append(stage("assess", "Plan", "Change assessment", [], assessment,
                            detail="\n\n".join(detail), result=change.get("action", "")))
    first = stage("plan", "Plan", "Architect plan", before, plan, detail=draft.get("contract") or
                  "The architect defines the workstreams, interfaces and dependencies.")
    planning = tasks.get("planning") or {}
    iteration = (planning.get("outputData") or {}).get("iteration") or planning.get("iteration") or 1
    sections = [t for t in tasks.values() if t["taskType"] == "swarm_coder_sections"]
    branches = {}
    for section in sections:
        n = section.get("iteration") or 1
        call = tasks.get(f"plan_parts__{n}") or {}
        planning_tasks = {}
        if fetch and call.get("taskDefName") == round_graph.PLAN_GRAPH and call.get("subWorkflowId"):
            planning_graph = fetch(call["subWorkflowId"]) or {}
            planning_tasks = {t["referenceTaskName"]: t for t in planning_graph.get("tasks", [])}
        for ref, key in (section.get("outputData") or {}).get("jobs", {}).items():
            branches.setdefault(n, {})[key] = planning_tasks.get(ref) or tasks.get(f"{ref}__{n}") or tasks.get(ref) or {}
    # Conductor keeps only recent planning iterations. The architect's original
    # workstreams survive that pruning, even when the correction involved just one.
    gate = tasks.get(f"formal__{iteration}", {})
    accepted = (gate.get("outputData") or {}).get("ok") is True or bool(items)
    issues = (tasks.get(f"lead_plan__{iteration}", {}).get("outputData") or {}).get("issues", {})
    pending = [first]
    if iteration > 1 or branches:
        labels = {"owner/" + i["id"]: i["id"] for i in draft.get("items", [])}
        if (change.get("action") in ("CREATE", "UPDATE") if change else
                (draft.get("spec") or {}).get("kind") in ("tla", "openspec")):
            labels["spec"] = "Formal specification"
        labels.update({k: k[6:] for k in branches.get(1, {}) if k.startswith("owner/")})
        # 50dbf24f had a shared setup handoff with no component planning job.
        # Use the actual dispatch when available, the draft only after pruning.
        if 1 in branches:
            labels = {key: label for key, label in labels.items() if key in branches[1]}
        parallel = []
        for key, label in labels.items():
            task = branches.get(1, {}).get(key, {})
            state = _task_state(task)
            if not task and (accepted or iteration > 1):
                state = team_board.DONE
            parallel.append(stage("section/" + key, "Plan", label, [first], task, state=state,
                                  detail=((task.get("outputData") or {}).get("structured") or {}).get("design")
                                  or issues.get(key) or ("Model and invariants" if key == "spec"
                                                         else "Component design and test scenarios")))
        pending = parallel or pending
    for n, jobs in sorted(branches.items()):
        if n == 1:
            continue
        explanation = (tasks.get(f"formal__{n-1}", {}).get("outputData") or {}).get("feedback", "")
        # Corrections within a planning attempt run together, after the prior attempt.
        pending = [stage(f"correction/{n}/{key}", "Plan",
                         {"graph": "Correct graph", "spec": "Revise specification"}.get(
                             key, "Revise " + key.removeprefix("owner/")), pending, job,
                         detail=explanation or issues.get(key) or f"Planning revision {n}")
                   for key, job in jobs.items()] or pending
    gate_state = team_board.DONE if accepted else _task_state(gate)
    if gate and not accepted and gate_state == team_board.DONE:
        gate_state = team_board.REOPENED
    tail = [stage("validation", "Plan", "Validate plan", pending, gate, state=gate_state,
                  detail=(gate.get("outputData") or {}).get("feedback") or
                         (gate.get("outputData") or {}).get("summary") or "Check ownership, dependencies and scenarios.",
                  result=("Accepted" if accepted else "Revision") + f" · {iteration}" if iteration > 1 else "")]
    if not current:
        build = stage("build", "Build", "Implementation", tail)
        tail = [stage("test", "Test", "Workstream tests", [build])]
    work, prep, history, held, reviewers = {}, {}, {}, {}, {}
    for t in child:
        data = t.get("inputData") or {}
        attempt = t.get("iteration") or 1
        if t["taskType"] == "swarm_item_prep" and data.get("item"):
            prep[data["item"]["id"], attempt] = t
        if data.get("templateKey") == "swarm_coder_item_review":
            reviewers[data["feedbackItem"]] = t
        elif t["taskType"] in ("coding_agent", "swarm_coder_resume") and data.get("feedbackItem") and t["referenceTaskName"] != "architect_review":
            work[data["feedbackItem"], attempt] = t
        if t["taskType"] == "swarm_item_release" and (t.get("outputData") or {}).get("action") == "held":
            held[data["item"]["id"]] = t["outputData"]
        if t["taskType"] == "check_run":
            owner = ((data.get("group") or {}).get("workstream") or {}).get("id")
            for row in (t.get("outputData") or {}).get("results", []):
                history.setdefault((owner, attempt), []).append(row)
    attempts = {}
    for owner, n in prep.keys() | work.keys():
        attempts[owner] = max(n, attempts.get(owner, 0))
    live_checks = {it["id"] for it in current.get("items", []) if it.get("testId")}
    fix = {}
    for original in current.get("items", []):
        node = dict(original)
        if node.get("testId"):
            node["phase"] = "Test"
            hold = held.get(node["owner"], {})
            if node["testId"] in hold.get("targets", []):
                node.update(state=team_board.BLOCKED, result="Waiting for " + ", ".join(hold["owners"]),
                            detail=hold["reason"])
            node["dependsOn"] = [fix.get(dep, dep) for dep in node["dependsOn"]]
            nodes.append(node)
            continue
        owner = node["id"]
        item = items.get(owner, {})
        node["phase"] = "Integrate" if item.get("kind") == "integration" else "Build"
        dispatch = (prep.get((owner, 1), {}).get("outputData") or {}).get("workstreamAction")
        if dispatch == "recheck":
            node.update(phase="Test", title=f"{owner} · recheck",
                        detail="Verify the accepted implementation against its current inputs.")
        # The team card covers the whole owner loop. Its state can stay Working
        # while a test runs, or Done from the last revision. Display the actual
        # coding task here and the subsequent attempts on their own Fix nodes.
        if (owner, 1) in work:
            node["state"] = _task_state(work[owner, 1])
        elif revision and node["state"] not in (team_board.BUDGET, team_board.BLOCKED):
            preparing = prep.get((owner, 1), {})
            node["state"] = team_board.READY if preparing.get("status") == "COMPLETED" else _task_state(preparing)
        if dispatch == "deferred":
            node.update(state=team_board.BLOCKED, result="Waiting for prerequisites")
        elif item.get("reviewCorrection") and dispatch != "recheck":
            node.update(phase="Fix")
        node["dependsOn"] = node.get("dependsOn") or tail
        nodes.append(node)
        for n in range(1, attempts.get(owner, 1)):
            prev = fix.get(owner, owner)
            rows = history.get((owner, n), [])
            if rows:
                failed = [row["id"] for row in rows if _test_status(row)[0] != team_board.DONE]
                prev = stage(f"tests/{owner}/{n}", "Test", owner + " test", [prev],
                             state=team_board.BLOCKED if failed else team_board.DONE,
                             historical=True, result="Failed" if failed else "Checked", detail="\n".join(
                                 f"{row['id']} · {_test_status(row)[1]}" for row in rows))
            attempt = work.get((owner, n+1))
            state = None if attempt else (team_board.BUDGET if original["state"] == team_board.BUDGET else team_board.READY)
            issue = prep.get((owner, n+1), {}).get("outputData") or {}
            action = issue.get("workstreamAction")
            number_issued = (issue.get("issuedItem") or {}).get("attempt", n+1)
            title, detail = f"{owner} · attempt {number_issued}", f"Correct {owner} and rerun its checks."
            if action == "recheck":
                title, detail = f"{owner} · recheck", "Verification inputs changed. Reuse the completed implementation."
            elif action in ("architect", "check author"):
                title, detail = f"{owner} · {action}", "Recover the blocked verification inputs."
            fix[owner] = stage(f"fix/{owner}/{n+1}", "Test" if action == "recheck" else "Fix", title, [prev],
                               attempt, state=state, historical=n + 1 < attempts[owner],
                               detail=detail)
    bounded = any(t.get("taskReferenceName") == "execution_result"
                  for t in workflow.get("workflowDefinition",{}).get("tasks",[]))
    if bounded and items and reviewers:  # only runs that had item reviewers
        checks = {(n["owner"],n["testId"]):n for n in nodes if n.get("testId")}
        review_nodes = {}
        for owner,item in items.items():
            if item.get("setupOnly"):
                continue
            final = set(item.get("integrationChecks") or [])
            batches = item.get("testBatches") or []
            deps = [checks[owner,c]["id"] for c in (batches[-1] if batches else [])
                    if (owner,c) in checks and c not in final] or [owner]
            review = reviewers.get(owner,{})
            verdict = review.get("outputData",{}).get("structured") or {}
            review_nodes[owner] = stage("review/"+owner, "Review", "Review "+owner, deps, review,
                                        result=verdict.get("notes",""),
                                        state=team_board.BLOCKED if verdict.get("accepted") is False else None)
        id_owner = {n["id"]:n["owner"] for n in checks.values()}
        for n in nodes:
            if n["id"] in items:
                n["dependsOn"] = list(dict.fromkeys(review_nodes.get(id_owner.get(d,d),d) for d in n["dependsOn"]))
            elif n.get("testId") and n["owner"] not in items:
                n["dependsOn"] = list(review_nodes.values()) or n["dependsOn"]
            elif n.get("testId") in items.get(n.get("owner"),{}).get("integrationChecks",[]):
                if n["owner"] in n["dependsOn"]:
                    n["dependsOn"] = list(review_nodes.values())
    if current:
        needed = {d for node in nodes for d in node["dependsOn"]}
        tail = [node["id"] for node in nodes if node["id"] not in needed]
    review = next((t for t in reversed(workflow.get("tasks", []))
                   if t["referenceTaskName"].split("__")[0] == "architect_review"
                   and (t.get("iteration") or 1) == number), None)
    if not review:
        review = next((t for t in reversed(child) if t["referenceTaskName"] == "architect_review"), {})
    reviewed = (tasks.get("rounds") or {}).get("status") == "COMPLETED"
    verdict = (review.get("outputData") or {}).get("structured") or {}
    if bounded:
        review = tasks.get(f"decision__{number}") or {}
        verdict = review.get("outputData") or {}
    last = stage("review", "Review", "Pass decision" if bounded else "Architect review", tail, review,
                 state=team_board.DONE if reviewed else None, detail=verdict.get("assessment") or
                 "Review the workstream results together and decide whether further work is required.")
    delivery = next((tasks[ref] for ref in ("delivery", "after_ci", "ci", "publish", "finish") if ref in tasks), {})
    state = _task_state(delivery)
    if state == team_board.DONE and "delivery" not in tasks:
        state = team_board.IN_PROGRESS if running else team_board.BLOCKED
    if "delivery" in tasks and (delivery.get("outputData") or {}).get("delivered") is False:
        state = team_board.BLOCKED
    stage("delivery", "Delivery", "Delivery", [last], delivery, state=state,
          detail="Finalize the changes and perform the delivery steps selected for this run.")
    deps = {it["id"]: it["dependsOn"] for it in nodes}
    levels = round_graph.levels(list(deps), deps)
    waves = [[] for _ in range(max(levels.values()))]
    for node in nodes:
        node["wave"] = levels[node["id"]]
        waves[node["wave"] - 1].append(node["id"])
    view["runGraph"] = dict(round=number, lifecycle=True, compiled=True, running=running, items=nodes, waves=waves,
                            revision=revision.get("workflowId"),
                            numbers={**current.get("numbers", {}), "tests": len(live_checks), "stages": len(waves)})



# ─────────────────────────────── steering (write) ─────────────────────────────
# Every steering action is an authored board write — the same wire an agent/monitor writes on (§4.4).
# The human author carries override authority (H16); it is recorded, never a side channel.
def nudge_item(correlation_id: str, item_id: str, text: str, *, author: str | None = None,
               sticky: bool = True, urgency: str = "advisory", blackboard_dir: str | None = None) -> str:
    """Post a steering directive/constraint to one item. An agent already working the item takes it at
    its next tool boundary (advisory) or is stopped by it (blocking); otherwise the next standup injects
    it into whoever works the item. A sticky directive persists until lifted or superseded."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    return team_board.post_directive(correlation_id, author, item_id, text,
                                     authority="human" if author.startswith("human") else "agent",
                                     sticky=sticky, urgency=urgency)


def reprioritize(correlation_id: str, item_id: str, priority: float, *, author: str | None = None,
                 blackboard_dir: str | None = None) -> str:
    """Re-prioritize an item by appending an updated item fact (the fold takes the latest). The Lead's
    next standup orders ready work by this priority."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    cur = team_board.fold_board(correlation_id)["items"].get(item_id, {"id": item_id})
    return team_board.post_item(correlation_id, author, {**cur, "priority": priority})


def reopen_item(correlation_id: str, item_id: str, reason: str = "human reopened", *,
                author: str | None = None, blackboard_dir: str | None = None) -> str:
    """Reopen an item so the next standup re-dispatches it (e.g., after human review)."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    return team_board.set_state(correlation_id, author, item_id, team_board.REOPENED, reason=reason)


_POLICY_KEYS = ("modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256", "modelsConfig", "modelOverrides")


def terminate_run(run_id: str, reason: str = "", *, author: str | None = None,
                  server_url: str | None = None, opener=None) -> dict:
    """Terminate a run (and every agent session in it) through the Conductor API — the human's hard stop —
    then start its retrospective. Humans are passive observers of the swarm: they watch, give feedback, and
    can terminate; they never approve. ``opener`` is injectable for tests."""
    import json as _json
    import urllib.parse as _up
    import urllib.request as _rq
    base = (server_url or os.environ.get("CONDUCTOR_SERVER_URL") or "http://localhost:8080/api").rstrip("/")
    token = os.environ.get("CONDUCTOR_AUTH_TOKEN", "")
    headers = {"Content-Type": "application/json", **({"X-Authorization": token} if token else {})}
    open_ = opener or _rq.urlopen
    author = author or current_author()
    why = f"terminated by {author}" + (f": {reason}" if reason else "")
    with open_(_rq.Request(f"{base}/workflow/{run_id}?includeTasks=false", headers=headers)) as resp:  # noqa: S310
        raw = resp.read() if hasattr(resp, "read") else b"{}"
    wf = _json.loads(raw or b"{}") or {}
    with open_(_rq.Request(f"{base}/workflow/{run_id}?reason={_up.quote(why)}", method="DELETE",
                           headers=headers)):  # noqa: S310 - operator-configured Conductor URL
        pass
    # Conductor runs a workflow's failure workflow only when it FAILS, never when it is terminated through the
    # API, so the stop starts the run's retrospective itself (the next run's catch-up covers any other stop).
    # On the run's own worker domain (its evidence is in the run's checkout): POST /workflow, which carries a domain.
    body = _json.dumps(termination_retrospective(run_id, wf, why)).encode()
    with open_(_rq.Request(f"{base}/workflow", data=body, method="POST",
                           headers=headers)) as resp:  # noqa: S310
        retro = (resp.read() if hasattr(resp, "read") else b"").decode().strip().strip('"')
    return {"terminated": True, "run": run_id, "reason": why, "retrospective": retro}


def termination_retrospective(run_id, wf, why):
    from common import worker_domain
    wf_input = wf.get("input") or {}
    return worker_domain.start_body({"name": "run_retrospective", "input": {
        "runId": run_id, "verdict": "TERMINATED", "report": why,
        **{k: wf_input[k] for k in _POLICY_KEYS if wf_input.get(k) not in (None, "")}}}, worker_domain.of_run(wf))


def lift_constraint(correlation_id: str, directive_id: str, reason: str = "", *, author: str | None = None,
                    blackboard_dir: str | None = None) -> str:
    """Lift a sticky constraint by id (H16 lifecycle) — it stops reaching any agent from the next tool
    boundary / standup on."""
    _use_board_dir(blackboard_dir)
    return team_board.lift_directive(correlation_id, author or current_author(), directive_id, reason)


def replace_constraint(correlation_id: str, directive_id: str, item_id: str, text: str, *,
                       author: str | None = None, blackboard_dir: str | None = None) -> str:
    """Replace a constraint: a new directive that supersedes the old one (H16 lifecycle)."""
    _use_board_dir(blackboard_dir)
    author = author or current_author()
    return team_board.post_directive(correlation_id, author, item_id, text,
                                     authority="human" if author.startswith("human") else "agent",
                                     supersedes=directive_id)

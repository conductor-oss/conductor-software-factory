"""Prepare one chore and execute its selected tool on the worker holding the checkout."""
from __future__ import annotations

import asyncio
from pathlib import Path
import shlex

from conductor.client.worker.worker_task import worker_task

from common import retrospective, blackboard, turn_history
from common import check_execution, chores, cost, git, links, skills, task_watch
from common.model_policy import select_role_tier
from common.coding_agent import run_coding_agent
from common.feedback import CommandFeedback
from common.progress import ProgressReporter
from common.results import cap, fail, ok
from common.tool_policy import DEFAULT_ALLOWED_TOOLS, DEFAULT_DISALLOWED_TOOLS
from .link import _checkout


def checkout(values, run):
    repo = str(values.get("repoPath") or "")
    source_branch = ""
    if values.get("link"):
        ref = links.parse(values["link"])
        if ref.kind != "repo":
            raise ValueError("Choose a repository URL for a chore.")
        from common import forge, github
        from common.worker_policy import policy
        if not policy.use_host_credentials:
            raise ValueError("This execution profile requires a local checkout")
        if ref.host == "github.com":
            github.ensure_git_auth()
            clone = github.clone_url(ref.slug)
        else:
            clone = forge.Project(ref.as_dict()).clone
        repo, _ = _checkout(ref, repo, run, clone)
        source_branch = ref.base
    info = git.ensure_ready(repo, preserve_worktree=True)
    repo = info["repoPath"]
    base = info["head"]
    if source_branch:
        base = git.git(repo, "rev-parse", "--verify", f"refs/remotes/origin/{source_branch}^{{commit}}").stdout.strip()
    parent = values.get("choreParent") or {}
    if parent:
        base = git.git(repo, "rev-parse", "--verify", "--end-of-options", parent["head"] + "^{commit}").stdout.strip()
        source_branch = parent["branch"]
    branch = "chore/" + run
    work = Path(git.continuation_path(repo, branch))
    if not work.exists():
        git.exclude_worktrees(repo)
        git.git(repo, "worktree", "add", "-b", branch, str(work), base)
    if git.git(str(work), "branch", "--show-current").stdout.strip() != branch:
        raise ValueError("The chore checkout is on a different branch.")
    return {"repoPath": repo, "workdir": str(work), "branch": branch, "base": base,
            "mergeBranch": source_branch or info["branch"]}


def change_context(description, repo, base):
    """A PR in a local chore is evidence only. Never switch branches or publish."""
    from common import github
    from common.worker_policy import policy
    from .link import _project, ci_failures, UNTRUSTED
    if not policy.use_host_credentials:
        return ""
    ref = links.linked_change(description)
    if not ref or ref.kind != "pull":
        return ""
    origin = git.git(repo, "remote", "get-url", "origin", check=False).stdout.strip()
    if not origin or links.parse(origin).key != ref.key:
        raise ValueError("The linked change does not match this checkout's origin.")
    project = _project(ref.as_dict())
    pr = project.pull(ref.number) if project else github.pr_view(ref.slug, ref.number)
    head = pr["headSha"]
    if not head or (head != base and git.git(repo, "merge-base", "--is-ancestor", head, base, check=False).code):
        raise ValueError("This checkout does not contain the linked change. Choose its branch before starting a chore.")
    _, evidence = (project.failures(project.checks(pr), head) if project
                   else ci_failures(ref.slug, ref.number))
    return (f"\nVerified change {ref.url} at {head}. Local starting commit {base} contains it. "
            "Use this evidence directly. Do not reconstruct the PR from git history.\n"
            + UNTRUSTED + "\n" + evidence)


class ChoreFeedback(CommandFeedback):
    def __init__(self, run, work):
        super().__init__(run, "chore", worktree=work, run_id=run)


def learning_context(repo, work, task, role):
    return retrospective.handouts(repo, work, roles=[role], tasks=[task])[0][role]


def report_schema(allows_team):
    fields = {"complete": {"type": "boolean"}, "report": {"type": "string"},
              "verificationStatus": {"type": "string", "enum": ["passed", "failed", "blocked", "not_run"]},
              "verificationCommands": {"type": "array", "items": {"type": "string"}},
              "learningsApplied": {"type": "array", "items": {"type": "string"}}}
    if allows_team:
        fields["assignments"] = {"type": "array", "items": {"type": "string"}, "maxItems": 2}
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def agent_outcome(response, requires_execution):
    report = response["structured"]
    proof = {cmd.strip() for cmd in report["verificationCommands"] if cmd.strip()}
    summary = cap(report["report"], 120000)
    complete = report["complete"] and bool(summary)
    # A successful shell receipt proves execution. A missing one cannot invalidate a
    # delivered edit unless running the command was itself part of the assignment.
    verified = bool(proof) and proof.issubset(response["commands"])
    status = report.get("verificationStatus", "passed" if verified else "not_run")
    if status == "passed" and not verified:
        status = "unverified"
    if requires_execution and not verified:
        complete = False
        if status == "not_run":
            status = "unverified"
        summary = "Requested execution has no matching successful command record.\n\n" + summary
    return {"summary": summary, "verificationStatus": status,
            "outcome": "Chore completed" if complete else "Chore incomplete"}


class SpendExhausted(Exception):
    """No budget remains for the requested work."""


def progress_line(snapshot: dict) -> str:
    """One line for the step's ``progress``: the session's turn count and what it did last."""
    if snapshot.get("progress"):
        return snapshot["progress"]
    turns = snapshot.get("turns") or []
    last = next((str((t.get("commands") or t.get("tools") or [""])[-1]) for t in reversed(turns)
                 if isinstance(t, dict) and (t.get("commands") or t.get("tools"))), "")
    return f"agent session, turn {snapshot.get('numTurns') or len(turns)}" + (f": {last[:200]}" if last else "")


async def agent(prompt, work, run, tools, *, inputs, role, reporter=None, **kwargs):
    # Every turn reaches the step's task output as it happens (turns, the last command, tokens) and the console's
    # Activity tab, which reads them. Without it chore R087's lead ran 257 steps over 20 minutes (a release
    # build, four reports, three startup benchmarks) as one IN_PROGRESS task with empty output (2026-12-13).
    if reporter is not None:
        kwargs["permission_ended"] = reporter.ended
        kwargs["on_turn"] = lambda snap: reporter.session_turn({**snap, "progress": progress_line(snap)})
    watcher = ChoreFeedback(run, work)
    allowed = [t for t in tools if t != "Bash"]
    if "Bash" in tools:
        allowed.extend(t for t in DEFAULT_ALLOWED_TOOLS if t.startswith("Bash("))
    tier, policy = select_role_tier(inputs,
                                    role=role, worktree=work)
    if reporter is not None and (session := await asyncio.to_thread(reporter.bind_session, work, tier, role)):
        kwargs["resume_session_id"] = session
    selection = inputs.get("skills", "none") if role == "code" else "none"
    found = None
    if selection and selection != "none":
        selection = await asyncio.to_thread(skills.links_installed, selection)
        _, required = skills.for_role(selection, role)
        found = await asyncio.to_thread(skills.discover, work, repo=False)
        missing = skills.unavailable(required, found)
        if missing:
            raise ValueError("Required chore skills unavailable on this worker: " + ", ".join(missing))
        nested = skills.needs_subagents(required, found)
        if nested:
            raise ValueError("Chores require single-agent skills. These require sub-agents: " + ", ".join(nested))
    with cost.using_prices(policy["prices"]):
        response = await run_coding_agent(
            prompt, worktree=work, usage_run=run, tools=tools, allowed_tools=allowed,
            disallowed_tools=[*DEFAULT_DISALLOWED_TOOLS, "Agent", "Task"],
            backend=tier["agent"], model=tier["model"] or None, endpoint=tier.get("endpoint") or None,
            host=tier.get("host") or None,
            effort=tier.get("effort"),
            spend_author="chore:" + role,
            skills=selection, skills_found=found, skill_role=role, setting_sources=[], feedback=watcher, sandbox_enabled=True, **kwargs)
    if response.get("status") == "budget_denied":
        raise SpendExhausted("Further run spending was declined.")
    if not response.get("ok"):
        raise ValueError(response.get("error") or response.get("status") or "Agent session failed.")
    if response.get("skillsUnapplied"):
        raise ValueError("Missing required skill findings: " + ", ".join(response["skillsUnapplied"]))
    return {**response, "commands": watcher.commands}


@worker_task(task_definition_name="chore_prepare")
async def chore_prepare(task):
    reporter = ProgressReporter(task, heartbeat_s=10.0).start()
    try:
        from common.execution import Dispatch
        dispatch = Dispatch(task, "intake", "chore", task.input_data)
        prior = await asyncio.to_thread(dispatch.begin)
        if prior is not None:
            return prior
        result = await _chore_prepare(task, reporter)
        return await asyncio.to_thread(dispatch.finish, result)
    finally:
        await asyncio.to_thread(reporter.stop)


async def _chore_prepare(task, reporter):
    values = task.input_data or {}
    try:
        from common.worker_policy import policy
        policy.admit(task, "chore", values.get("repoPath"))
        chores.validate(values)
        run = task.workflow_instance_id
        target = await asyncio.to_thread(checkout, values, run)

        from common import request_images
        await asyncio.to_thread(request_images.materialize, target["workdir"], values.get("descriptionImages"))
        ceiling = chores.budget(values)
        router_cost = 0.0

        parent = values.get("choreParent") or {}
        context = ("\nPrevious chore (context for the new request):\n" + parent["request"] + "\n" +
                   parent["outcome"] + "\n" + parent["summary"]) if parent else ""

        async def choose(request, candidates):
            nonlocal router_cost
            ids = [t.id for t in candidates] + ["custom"]
            menu = "\n".join(f"{t.id}: {t.instruction}" for t in candidates)
            prompt = ("Select a tool that fulfills the entire request. Choose custom if none fits, including "
                      "when a fixed command would miss a requested scope. Give a custom tool a concise title. "
                      "The original request defines the work and its acceptance criteria. "
                      "Set changesFiles true only when the user requests edits. "
                      "Set requiresExecution true only if the user asks you to execute a command, run a program, "
                      "test or example, or explicitly requires a passing result. A request to fix a build or test "
                      "failure asks for an edit. Set requiresExecution false for that edit unless the user also "
                      "asks for execution. Checks you choose to validate an edit are separate. "
                      "A request for a review, recommendation or integration advice alone does not require execution. "
                      "List the IDs of relevant lessons you applied in learningsApplied. Do not execute the request.\n" + menu + "\nRequest:\n" + request)
            schema = {"type": "object", "properties": {"tool": {"enum": ids}, "title": {"type": "string"},
                                                      "learningsApplied": {"type": "array", "items": {"type": "string"}},
                                                      "requiresExecution": {"type": "boolean"}, "changesFiles": {"type": "boolean"}},
                      "required": ["tool", "title", "requiresExecution", "changesFiles", "learningsApplied"], "additionalProperties": False}
            advice = await asyncio.to_thread(learning_context, target["repoPath"], target["workdir"], request, "lead")
            reporter.update({"status": "IN_PROGRESS", "progress": "choosing the tool for the request"})
            result = await agent(prompt + context + "\n" + advice["text"], target["workdir"], run, [], inputs=values, role="plan", output_schema=schema,
                                 reporter=reporter,
                                 include_file_tree=False, include_repo_guide=False)
            router_cost = result.get("cost_usd") or 0
            retrospective.note_use(run, role="lead", agent="chore-router", given=advice["given"]["ids"], structured=result["structured"])
            return result["structured"]

        plan = await chores.select(values, choose)
        if not plan["command"]:
            plan["changeContext"] = await asyncio.to_thread(
                change_context, plan["description"], target["repoPath"], target["base"])
        if context:
            plan["previousChore"] = context
        return ok(task, {**target, "plan": plan, "remainingUsd": ceiling-router_cost}, [f"Selected {plan['title']}"])
    except SpendExhausted:
        # Preserve the normal prepare -> work contract without scheduling another model call.
        plan = {"title": "Chore intake", "description": values.get("description", ""), "instruction": "",
                "tool": "custom", "category": "Custom", "command": "", "writes": False, "routed": True}
        return ok(task, {**target, "plan": plan, "remainingUsd": 0}, ["Budget exhausted during intake"])
    except Exception as exc:
        return fail(task, "chore_prepare", exc, terminal=isinstance(exc, ValueError))


@worker_task(task_definition_name="chore_run")
async def chore_run(task):
    # The step's heartbeat: an IN_PROGRESS update at every turn and at least every 10 s, which also keeps the task
    # leased to this worker for as long as the session runs (common/progress.py).
    reporter = ProgressReporter(task, heartbeat_s=10.0).start()
    try:
        from common.execution import Dispatch
        i = task.input_data or {}
        plan = i.get("plan") or {}
        # One invocation of an exact command, even for two differently named
        # graph nodes. Independent specialists retain their own assignments.
        operation = "exact" if plan.get("command") else "chore"
        dispatch = Dispatch(task, operation, i.get("assignment") or "lead",
                            [i.get("base"), plan.get("command"), plan.get("description")])
        prior = await asyncio.to_thread(dispatch.begin)
        if prior is not None:
            return prior
        result = await _chore_run(task, reporter)
        return await asyncio.to_thread(dispatch.finish, result)
    finally:
        await asyncio.to_thread(reporter.stop)


async def _chore_run(task, reporter):
    i = task.input_data or {}
    plan, work = i["plan"], i["workdir"]
    try:
        command = plan["command"]
        instruction = plan["description"] if plan.get("tool") == "custom" and plan["description"] else plan["instruction"]
        remaining = float(i.get("remainingUsd") if i.get("remainingUsd") is not None else 50)
        assignments = []
        specialist = bool(i.get("assignment"))
        allows_team = i.get("allowDelegation") is True and not specialist
        if command:
            reporter.update({"status": "IN_PROGRESS", "progress": f"running {command[:200]}"})
            watch = task_watch.Watch(task.task_id).start()
            try:
                run = await asyncio.to_thread(turn_history.current_run)
                with turn_history.session(run, "chore"):
                    turn_history.event(1, "Bash", "started")
                    result = await asyncio.to_thread(check_execution.execute, shlex.split(command), cwd=work,
                                                    env=check_execution.inherited_environment(), stop_if=watch.reason,
                                                    capture_limit=12000)
                    turn_history.event(1, "Bash", "completed" if result.passed else "failed")
            finally:
                watch.stop()
            outcome = {"verificationStatus": "passed" if result.passed else "failed",
                       "summary": result.stdout + ("\n" if result.stdout and result.stderr else "") + result.stderr,
                       "exitCode": result.exit_code, "seconds": result.duration_seconds,
                       "outcome": "Command passed" if result.passed else "Command failed"}
        else:
            read = ["Read", "Glob", "Grep"]
            # Old prepared plans lack the capability field. Custom work must be routed again
            # to establish its capabilities rather than guessing from user text.
            requires_execution = plan.get("requiresExecution", plan["category"] in {"Run tests", "Build and package", "Check code"})
            session_tools = read + (["Edit", "Write", "Bash"] if plan["writes"] else
                                    ["Bash"] if requires_execution or plan["category"] in {"Run tests", "Build and package", "Check code",
                                                                    "Inspect dependencies", "Maintain CI"} else [])
            expected = None
            if not specialist and chores.requests_all_examples(plan):
                expected = await asyncio.to_thread(chores.documented_examples, work, i["base"])
            request = i["assignment"] if specialist else plan["description"] or instruction
            advice = await asyncio.to_thread(learning_context, i["repoPath"], work, request, "implementer")
            if specialist:
                delegation = "Report your own findings for this assignment. A sibling handles the other assignment."
            elif allows_team:
                delegation = ("Act as chore lead. Finish bounded work yourself. When the request is answered, "
                              "return complete=true and assignments=[]. Put recommendations in the report. "
                              "Only if two independent parts of the requested work remain, return complete=false "
                              "and two distinct assignments, one per part. Otherwise return assignments=[]. "
                              "Conductor starts the investigators from your report. Do not launch agents yourself.")
            else:
                delegation = "Complete the work yourself."
            if not plan["writes"]:
                delegation += (" This is read-only. Any assignments must ask for findings, never changes. "
                               "Identifying missing features does not require implementing them.")
            capabilities = ("Available tools: " + ", ".join(session_tools) +
                            ". Any investigators have the same tools. Choose checks they can perform. "
                            "Report any requested work you cannot verify.")
            if not plan["writes"] and not requires_execution:
                capabilities += " Inspect files only. Do not run the project or its test suite."
            response = await agent(
                delegation + " " + capabilities + " Keep to the requested scope and return concrete evidence. "
                "Return a Markdown report unless HTML was requested. Include the actual output when requested. "
                "Set complete=true when the requested deliverable is finished within the rules. Report "
                "verificationStatus separately: passed, failed, blocked by the environment, or not_run. "
                "An unavailable optional check alone does not undo a completed edit. Describe the limitation "
                "and never claim an unobserved pass. Set complete=false if requested work remains, including "
                "a defect still present or an explicitly requested run you could not perform. "
                "Use verificationCommands for successful verification only. List the exact "
                "foreground shell command strings that performed the requested work in verificationCommands. "
                "Use live examples or end-to-end checks as evidence. Do not run unit tests unless explicitly requested. "
                "You start at the worktree root. Run documented invocations verbatim, one shell call each, without cd or status-print wrappers. "
                "Discovery commands do not count. Keep sources unchanged unless edits were requested. "
                "Leave version control and publication to the factory.\n" + instruction +
                "\nOriginal request:\n" + plan["description"] + "\nYour assignment:\n" + request + plan.get("previousChore", "") + plan.get("changeContext", "") + "\n" + advice["text"] +
                ("\nRun these documented examples individually and report each output:\n" + "\n".join(expected) if expected else ""),
                work, task.workflow_instance_id, session_tools,
                inputs=i, role="code", output_schema=report_schema(allows_team), reporter=reporter)
            retrospective.note_use(task.workflow_instance_id, role="implementer", agent="chore", given=advice["given"]["ids"],
                                   structured=response["structured"])
            from common import run_budget, budget_gate, permissions
            owner, base = run_budget.account(task.workflow_instance_id)
            remaining = permissions.ceiling(owner, base) - budget_gate.read_spend(owner)["usd"]
            outcome = agent_outcome(response, requires_execution)
            # R168 delegated a finished review's recommendations, then failed
            # when a specialist echoed its assignment. Only unfinished leads can split.
            report = response["structured"]
            if allows_team and report["complete"] is False:
                proposed = [item.strip() for item in report.get("assignments", []) if item.strip()]
                if len(proposed) == 2 and proposed[0] != proposed[1]:
                    assignments = proposed
                elif proposed:
                    outcome["summary"] += "\n\nWork remains. The lead did not supply two distinct assignments."
            if expected is not None:
                gap = chores.example_gaps(expected, response["commands"])
                if gap:
                    assignments = []
                    outcome = {"outcome": "Chore incomplete", "verificationStatus": "unverified", "summary": gap + "\n\n" + outcome["summary"]}
        head = git.head(work)
        if plan["writes"] and not command:
            head = git.commit(work, plan["title"])["commit"]
        changed = head != i["base"]
        handoff = {"branch": i["branch"], "originalBranch": i["mergeBranch"], "sourceRepoPath": i["repoPath"],
                   "commit": head, "originalHead": i["base"], "repoPath": work} if changed else {}
        route = "local"
        if assignments:
            route = "swarm" if plan["writes"] else "investigate"
            outcome = {"outcome": "Delegated", "summary": response["structured"]["report"]}
            blackboard.post_fact(task.workflow_instance_id, "chore-lead", "chore_delegation",
                                 {"route": route, "assignments": assignments, "head": head})
        handover = (plan["description"] + "\n" + instruction + plan.get("previousChore", "") + plan.get("changeContext", "") + "\nLead findings:\n" + outcome["summary"]
                    + "\nRemaining assignments and checks:\n" + "\n".join(assignments)) if assignments else ""
        return ok(task, {**outcome, "route": route, "assignment1": assignments[0] if assignments else "",
                         "assignment2": assignments[1] if assignments else "", "handover": handover,
                         "remainingUsd": remaining, "specialistUsd": remaining, "head": head, "changed": changed, "sourceHandoff": handoff,
                         "agents": int(plan["routed"]) + int(not command)}, [outcome["outcome"]])
    except SpendExhausted as exc:
        return ok(task, {"route": "local", "outcome": "Chore incomplete", "summary": str(exc),
                         "verificationStatus": "unverified", "agents": int(plan["routed"]) + int(remaining > 0),
                         "remainingUsd": 0, "head": i["base"], "changed": False, "sourceHandoff": {}}, [str(exc)])
    except Exception as exc:
        return fail(task, "chore_run", exc, terminal=True)


# An older fleet also polls workstation (R151). Separate queues carry the adaptive
# input/output contract; the original entry points can finish already scheduled chores.
@worker_task(task_definition_name="chore_intake")
async def chore_intake(task):
    return await chore_prepare(task)


@worker_task(task_definition_name="chore_lead")
async def chore_lead(task):
    return await chore_run(task)


@worker_task(task_definition_name="chore_collect")
def chore_collect(task):
    """Fast-forward the chore worktree to the child's verified tree. A retry observes the same commit."""
    i = task.input_data or {}
    try:
        team, work = i["team"], i["workdir"]
        head = str(team.get("head") or "")
        handoff = team.get("sourceHandoff") or {}
        if not head or head != handoff.get("commit"):
            raise ValueError("The swarm returned no matching commit and handoff.")
        if git.git(work, "branch", "--show-current").stdout.strip() != i["branch"]:
            raise ValueError("The chore worktree is on another branch.")
        if git.head(work) not in (i["start"], head):
            raise ValueError("The chore branch changed during delegation.")
        git.git(work, "merge", "--ff-only", head)
        if git.head(work) != head:
            raise ValueError("The chore branch could not adopt the swarm result.")
        result = {"repoPath": work, "sourceRepoPath": i["repoPath"], "originalBranch": i["mergeBranch"],
                  "originalHead": i["base"], "branch": i["branch"], "commit": head}
        # A delegated chore adopted the tested commit but reported "unverified".
        # swarm_coder returns passed check IDs in its delivery record.
        evidence = team.get("delivery") or {}
        status = team.get("verificationStatus") or "unverified"
        if (status == "unverified" and team.get("delivered") is True and evidence.get("delivered") is True
                and evidence.get("localHead") == head and evidence.get("checks")):
            status = "passed"
        return ok(task, {"route": "swarm", "outcome": "Chore completed" if team.get("delivered") is True else "Chore incomplete",
                         "verificationStatus": status,
                         "summary": team.get("assessment") or team.get("verdict"), "head": head,
                         "changed": head != i["base"], "sourceHandoff": result})
    except Exception as exc:
        return fail(task, "chore_collect", exc, terminal=True)

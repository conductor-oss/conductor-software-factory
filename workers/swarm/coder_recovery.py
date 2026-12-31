"""Durable decisions at the generated workstream boundary (formal/recovery).

A revision runs on one worker domain with its worktree. The lock and receipts
live with that domain's factory state, outside any agent-writable checkout.
Conductor owns delivery. The parent decides which failures need another pass.
"""
from contextlib import contextmanager
import json
from pathlib import Path

from common import blackboard, check_outcomes as outcomes, git, permissions, runner_evidence, team_board, tools
from common.execution import decide, digest, record
from common.results import ok

KIND = "swarm_coder_recovery"
# Build, test and review attempts per item in one execution iteration (coder._coding_loop).
ATTEMPTS = 3


def _observation(row):
    # Exclude transport fields which can legitimately differ for a reused check.
    return digest({k: v for k, v in row.items() if k not in ("reused", "seconds", "n")})


def witnessed(run, claim, row):
    with record(run, ["runner", claim, row.get("id")]) as receipt:
        return receipt.get("result") == _observation(row) and not receipt.get("conflict")


def slot(task, offset=0):
    return f"{task.workflow_instance_id}/{int(task.iteration or 1) + offset}"


def _signal(run, request_ids):
    decisions = permissions.decisions(run) if request_ids else {}
    def ready(key):
        decision = decisions.get(key, {})
        if decision.get("kind") == "tool":
            return (decision.get("decision") in ("grant", "answered") and
                    tools.on_path(decision["target"]))
        return decision.get("decision") == "grant"
    return sorted(k for k in request_ids if ready(k))


def matches_tree(work, check, row, tree):
    """Preserve the original ranOn. A document repair can spare an unaffected sibling
    only under the existing measurement planner's rule for retained evidence."""
    old = row.get("ranOn")
    if old == tree:
        return bool(old)
    if not old or row.get("validOn") != tree or not row.get("reused") or not check.get("file"):
        return False
    from common import measure_plan
    diff = git.git(work, "diff", "--name-only", "--no-renames", "-z", old, tree, check=False)
    moved = [p for p in diff.stdout.split("\0") if p]
    if (diff.code or not moved or check["file"] in moved
            or any(not p.endswith(".md") or p not in row.get("correctedFiles", []) for p in moved)):
        return False
    decision = measure_plan.plan([check], tree=tree, incremental=False, moved=moved,
                                 previous={"tree": old, "results": [row]})
    return decision["decisions"][check["id"]]["action"] == measure_plan.KEEP


@contextmanager
def check_receipt(work, group, tree):
    from common import measure_plan
    check, = group["checks"]
    run, name = group["run"], group["workstream"]["id"]
    with record(run, name) as state:
        ticket = state.get("issued", {}).get(state.get("latest"), {})
        relevant = ticket.get("access", {}).get(check["id"], [])
        if check["id"] in ticket.get("targets", []):
            relevant = ticket.get("requests", [])
    restored = check["id"] in ticket.get("restored", [])
    failures = sorted(k for k, v in group.get("prepared", {}).items() if v.get("ok") is False)
    key = ["check", name, check["id"], check["command"], check.get("file"), bool(check.get("fixTarget")),
           group["baseTree"], group["inputPaths"], digest(group.get("buildGraph", {})), failures, _signal(run, relevant)]
    # Availability can change outside Git. Invalidate only the affected
    # receipt. Keep its old failure for audit and reuse good siblings.
    if restored:
        key.append("restored")
    with record(run, key) as journal:
        receipt = journal.setdefault("receipts", {}).setdefault(tree, {})
        prior = receipt.get("result")
        if prior:
            decision = measure_plan.plan([check], tree=tree, incremental=False,
                                         last={"tree": tree, "results": [prior]})
            if group["workstream"].get("ownerTests") and outcomes.blocked(prior):
                receipt.clear()
            elif (decision["decisions"][check["id"]]["action"] != measure_plan.KEEP
                    and not outcomes.blocked(prior)):
                receipt.clear()
        elif (ticket.get("mode") in ("architect", "check author") and not group.get("prepared")
              and check["id"] not in ticket["targets"] and journal.get("passed")):
            saved = journal["receipts"][journal["passed"]]["result"]
            row = {**saved, "reused": True, "validOn": tree, "correctedFiles": ticket["item"]["owns"]}
            if matches_tree(work, check, row, tree):
                receipt["result"] = row
        yield receipt
        result = receipt["result"]
        if ticket.get("requireReceipt") and not group.get("ownerRequest"):
            with record(run, ["runner", ticket["claim"], check["id"]]) as proof:
                observed = _observation(result)
                if proof.setdefault("result", observed) != observed:
                    proof["conflict"] = True
        if result.get("ranOn") == tree and measure_plan.passed(result):
            journal["passed"] = tree

    if ("codingRung" in ticket and result.get("outcome") == "ASSERTION_FAILED"
            and result.get("ranOn") == tree and ticket["item"].get("passNumber") == group["workstream"].get("passNumber")):
        # Local owner tests and final integration checks produce the same bound runner receipt.
        # Replaying a completed check, or several red checks in one attempt, earns at most one promotion.
        with record(run, name) as state:
            current = state["issued"].get(state["latest"], {})
            if current.get("claim") == ticket["claim"] and ticket["codingRung"] < ticket["codingTop"]:
                fingerprint = digest(check["id"], result["command"], tree)
                seen = state.setdefault("failedCodingInputs", {})
                if fingerprint not in seen:
                    seen[fingerprint] = current["claim"]
                    current.setdefault("codingFailure", {
                        "id": check["id"], "ranOn": tree, "reason": outcomes.failure_context(result)})
                    state["nextCodingRung"] = current["codingRung"] + 1


def _version(i, binding, requests=()):
    from swarm import coder
    work, item = i["workdir"], i["item"]
    paths = binding.get("inputPaths") or item.get("owns") or []
    tree = git.working_tree(work)
    if not tree:
        raise ValueError("Cannot establish the current workstream inputs")
    if binding.get("baseTree") and paths:
        tree = coder.projected_tree(work, binding["baseTree"], tree, paths)
    checks = coder.check_set(work, item, i["runId"])
    commands = sorted((c["id"], c["command"], bool(c.get("fixTarget"))) for c in checks)
    restored = runner_evidence.ready(binding.get("probes", {}))
    return digest(tree, commands, _signal(i["runId"], requests), *([restored] if restored else []))


def _report(task, info):
    """Return the unsuccessful result to the parent. A callback cannot repair an invalid assignment."""
    reason = info["reason"]
    return ok(task, {**info, "action": "reported", "accepted": False, "again": False, "recover": False,
                     "status": "incomplete", "structured": {"done": False, "summary": reason,
                     "blockers": [reason], "files": []}}, [reason])


def review_key(item, state):
    last = state.get("releases", {}).get(state.get("latest"), {})
    targets = last.get("failures") or sorted(item.get("checks") or [])
    key = [item["id"], targets, sorted(item["reviewCorrection"].get("paths") or [])]
    if item.get("passNumber"):
        key.append(item["passNumber"])
    return digest(*key)


def issue(task, i):
    """New graphs receive one assignment per parent round. Old deliveries retain their original contract."""
    original, run = i["item"], i["runId"]
    name = original["id"]
    single = original.get("coderSinglePass")
    deferred = []
    for parent in i.get("predecessors", []):
        with record(run, parent) as ledger:
            prior = ledger.get("releases", {}).get(ledger.get("latest"), {})
            if prior.get("action") != "accepted":
                if single:
                    deferred.append(parent)
                    continue
                return None, _report(task, {"reason": f"Waiting for accepted evidence from {parent}"})
            evidence = prior["ticket"]
            if evidence["version"] != _version({**i, "item": evidence["original"]},
                                               evidence["binding"], evidence["requests"]):
                if single:
                    deferred.append(parent)
                    continue
                return None, _report(task, {"reason": f"Inputs changed after {parent} passed"})
    with record(run, name) as state:
        current = slot(task)
        issued = state.setdefault("issued", {})
        if current in issued:
            if state.get("latest") != current or current in state.get("releases", {}):
                return None, _report(task, {"reason": "Superseded dispatch cannot be issued again"})
            return issued[current], None
        previous = state.get("releases", {}).get(slot(task, -1))
        if deferred:
            ticket = dict(mode="deferred", item={**original, "attempt": state.get("attempt", 0) + 1},
                          deferredBy=deferred, binding=i["binding"])
        elif previous:
            if state.get("latest") != slot(task, -1) or previous["action"] not in (
                    "repair", "architect", "check author", "recheck"):
                return None, _report(task, {"reason": "No further action authorized for this release"})
            ticket = dict(previous["ticket"])
        elif original.get("evidenceOnly") and int(i["round"]) > 1:
            # The preceding revision owns the implementation. Revalidate it
            # on the new projected inputs before any fresh repair is possible.
            from swarm import tasks
            previous = state.get("releases", {}).get(state.get("latest"), {})
            prior = previous.get("ticket", {}) if previous.get("action") == "accepted" or (single and previous.get("action") == "reported") else {}
            report = prior.get("report")
            if not report:
                # The original graph may predate dispatch receipts.
                reports = [f["data"] for f in blackboard.read_facts(run, kind=tasks.REPORT_KIND)
                           if f["data"].get("item") == name and int(f["data"].get("round", 0)) < int(i["round"])]
                if reports and reports[-1].get("accepted") is True:
                    report = reports[-1]
            # A serialized recheck already has its check_run tasks. Run them on
            # the current candidate and preserve the actual completion verdict.
            if not report:
                report = dict(status="incomplete", done=False, files=[],
                              summary="No implementation report. Return this assignment to its owner.")
            number = prior.get("original", report).get("attempt", 1)
            item = {**original, "attempt": number}
            ticket = dict(mode="recheck", item=item, original=item, report=report, binding=i["binding"],
                          targets=[], requests=prior.get("requests", []), access=prior.get("access", {}))
        else:
            # Serialized revisions may already be on attempt N at activation.
            # Never infer a new repair from a count of past reports.
            if int(task.iteration or 1) > 1:
                from swarm import tasks
                prior = [r for r in tasks._round_facts(run, i["round"], tasks.REPORT_KIND)
                         if r.get("item") == name]
                if prior:
                    last = prior[-1]
                    item = {**original, "attempt": len(prior)}
                    ticket = dict(mode="recheck", item=item, report=last, binding=i.get("binding", {}))
                else:
                    return None, _report(task, {"reason": "Missing prior release evidence"})
            else:
                last = state.get("latest")
                action = state.get("releases", {}).get(last, {}).get("action")
                if single and action == "deferred":
                    last = None
                if not single and last and action != "accepted":
                    prior = issued[last]
                    return None, _report(task, {"reason": "An unresolved action already owns this assignment",
                                                 "claim": prior["claim"]})
                if not single and last and not original.get("reviewCorrection"):
                    return None, _report(task, {"reason": "No new assignment after acceptance"})
                if not single and original.get("reviewCorrection"):
                    # A revision number, rewritten objection or unrelated source
                    # edit cannot replenish a consumed review correction.
                    cause = review_key(original, state)
                    if cause in state.setdefault("reviewClaims", {}):
                        reason = "No progress. This review correction needs a new demonstrated target."
                        team_board.set_state(run, "harness", name, team_board.BLOCKED,
                                             waiting_for="architect", reason=reason)
                        return None, _report(task, {"reason": reason})
                item = {**original, "attempt": max(int(original.get("attempt") or 1), state.get("attempt", 0) + 1)}
                ticket = dict(mode="implement", item=item, binding=i.get("binding", {}))
        version = _version(i, ticket["binding"], ticket.get("requests", []))
        if ticket.get("version") and ticket["version"] != version:
            # A changed target invalidates the old repair before it can start.
            ticket = {**ticket, "mode": "recheck", "item": ticket["original"]}
        mode = ticket["mode"]
        key = digest(name, mode, version, ticket.get("targets", []))
        if mode == "deferred":
            key = digest(name, mode, current, deferred)
        if single:
            # The bounded parent already selected this assignment. A redelivery
            # of the same slot rejoins it above. A new pass owns a new receipt.
            key = digest(name, current, mode)
        elif mode == "implement" and original.get("reviewCorrection"):
            key = digest("review", cause)
            state["reviewClaims"][cause] = current
        claims = state.setdefault("claims", {})
        joined = (mode == "recheck" and key in claims and
                  state.get("releases", {}).get(claims[key], {}).get("action") == "accepted")
        if key in claims and not joined:
            return None, _report(task, {"reason": "This action was already issued for these inputs",
                                         "claim": key, "owner": mode})
        if not joined:
            claims[key] = current
        ticket.update(claim=key, version=version, slot=current,
                      # An old graph derives its receipt binding at the first release,
                      # but cannot forward an explicit claim to the next agent task.
                      requireClaim=bool((i.get("binding") or {}).get("baseTree")),
                      work=str(Path(i["workdir"]).resolve()), requireReceipt=bool(ticket["binding"].get("baseTree")),
                      restored=runner_evidence.ready(ticket["binding"].get("probes", {})))
        if original.get("ownerTests") and not original.get("setupOnly") and mode in ("implement", "repair"):
            from common.model_policy import select_role_tier
            _, resolution = select_role_tier(i, role="coding_loop", worktree=i["workdir"])
            role = resolution["roles"].get("coding_loop") or resolution["roles"]["code"]
            tiers = role["tiers"]
            top = len(tiers) - 1
            tier = min(state.get("nextCodingRung", 0), top)
            ticket.update(codingRung=tier, codingTop=top, codingTier={
                k: tiers[tier][k] for k in ("agent", "model", "effort", "endpoint") if k in tiers[tier]})
        issued[current] = ticket
        state["latest"] = current
        state["attempt"] = ticket["item"]["attempt"]
        return ticket, None


def options(ticket):
    mode = ticket["mode"]
    recovery = mode in ("architect", "check author")
    return {"issuedItem": ticket.get("original", ticket["item"]) if recovery else ticket["item"],
            "workstreamAction": mode, "claim": ticket["claim"],
            "worker": "swarm_coder_resume" if mode in ("recheck", "deferred") else "coding_agent",
            "actor": "plan" if mode == "architect" else "code",
            "template": "swarm_coder_recovery" if recovery else "swarm_coder_work",
            "scope": ticket["item"]["owns"]}


def _previous(ticket):
    report = ticket["report"]
    return {"status": report["status"], "structured": {k: report.get(k) for k in ("done", "summary", "files")},
            "reused": "workstream implementation", "costUsd": 0.0, "cost_usd": 0.0}


def invoke(task, execute=None):
    """Join duplicate deliveries by action identity, including across worker reloads."""
    i = task.input_data
    run, name = i.get("spendRunId"), i.get("feedbackItem")
    if not run or not name or not i.get("worktreePath"):
        return _report(task, {"reason": "Missing workstream identity. Dispatch requires a prepared assignment."})
    with record(run, name) as state:
        ticket = state.get("issued", {}).get(slot(task))
        if not ticket:
            return _report(task, {"reason": "No matching workstream dispatch"})
        key = ticket["claim"]
        if (state.get("latest") != slot(task) or slot(task) in state.get("releases", {})
                or (ticket.get("work") and ticket["work"] != str(Path(i["worktreePath"]).resolve()))
                or (ticket.get("requireClaim") and i.get("claim") != key)
                or (i.get("claim") and i["claim"] != key)):
            return _report(task, {"reason": "Stale workstream dispatch"})
        if ticket["mode"] == "deferred":
            reason = "Prerequisites did not pass: " + ", ".join(ticket["deferredBy"])
            return ok(task, {"status": "deferred", "claim": key, "deferredBy": ticket["deferredBy"],
                             "structured": {"done": False, "summary": reason, "blockers": [reason], "files": []},
                             "costUsd": 0.0})
        if ticket["mode"] == "recheck":
            return ok(task, {**_previous(ticket), "claim": key, "reused": "prior implementation report"})
        if ticket["mode"] in ("architect", "check author"):
            # Also bind old serialized graphs, which hard-coded the code role.
            opts = options(ticket)
            if not opts["scope"]:
                i.update(tools=["Read", "Grep", "Glob"], allowedTools=["Read", "Grep", "Glob"], web=False)
            i.update(templateKey=opts["template"], modelRole=opts["actor"], allowedWriteRoots=opts["scope"],
                     writableRoots=[], spendAuthor=ticket["mode"] + ":" + name)
        elif ticket["mode"] not in ("implement", "repair") or not execute:
            return _report(task, {"reason": "Recovery cannot issue an implementation"})
        elif i.get("templateKey") != "swarm_coder_work":
            return _report(task, {"reason": "Assignment has a different authorized role"})
        else:
            i.update(allowedWriteRoots=options(ticket)["scope"])
            if "codingRung" in ticket:
                i.update(modelRole="coding_loop", modelTier=ticket["codingRung"])
            if ticket["item"].get("ownerTests") and not ticket["item"].get("setupOnly"):
                from swarm import coder
                i["templateKey"] = "swarm_coder_implement"
                i["ownerTestCommands"] = [c.get("fixCommand") or c["command"] for c in coder.check_set(
                    i["worktreePath"], ticket["item"], run)]
                context = dict(i.get("promptContext") or {})
                context["unitTests"] = i["ownerTestCommands"]
                context["steering"] = ticket["item"].get("steering", [])
                i["promptContext"] = context
            elif ticket["item"].get("coderSinglePass"):
                i["fileEditsOnly"] = True
    # Keep the receipt lock separate from the stream lock. A competing delivery
    # joins the original result and cannot start another provider session.
    with record(run, ["session", key]) as receipt:
        if "output" in receipt:
            return ok(task, {**receipt["output"], "reused": "dispatch receipt", "costUsd": 0.0, "cost_usd": 0.0})
        with record(run, name) as state:
            if (state.get("latest") != slot(task) or state["claims"].get(key) != slot(task)
                    or slot(task) in state.get("releases", {})):
                return _report(task, {"reason": "This dispatch was superseded"})
            owner = state.setdefault("started", {}).get(key)
            if owner is not None and owner != task.task_id:
                return _report(task, {"reason": "Dispatch has no terminal receipt. Reconcile before retry.",
                                       "claim": key})
            state["started"][key] = task.task_id
        from conductor.client.http.models.task_result_status import TaskResultStatus
        if owner == task.task_id:
            # The session lock above spans execution. After a worker exits, this
            # delivery owns that lock and can finish the same interrupted task.
            from coding_agent.tasks import _host_result_get
            cached = _host_result_get(task)
            if cached is not None and cached.status == TaskResultStatus.COMPLETED:
                def execute(task):
                    return cached
        from swarm import owner_tests
        result = owner_tests.execute(task, execute) if i.get("ownerTestGroups") else execute(task)
        if result.status == TaskResultStatus.COMPLETED:
            result.output_data["claim"] = key
            receipt["output"] = result.output_data
        elif result.status == TaskResultStatus.IN_PROGRESS:
            # An explicit nonterminal worker result (budget or provider wait)
            # resumes through the original task's normal checkpoint path.
            with record(run, name) as state:
                state["started"].pop(key, None)
        return result

def _ask(i, rows):
    """Use the existing permission policy, including standing grants."""
    from swarm.approval import repo_key
    requested = []
    for row in rows:
        if row.get("outcome") == "PERMISSION_BLOCKED":
            requested.append(dict(kind="sandbox", target=row["command"], why=outcomes.failure_context(row)))
        elif row.get("outcome") in ("DEPENDENCY_BLOCKED", "INFRA_FAILURE", "UNRESOLVED"):
            # A missing host command is different from a project's own output.
            command = (row.get("command") or "").split(" ", 1)[0]
            if (tools.installable(command) and not tools.on_path(command)
                    and any(word in str(row.get("output")) for word in ("not found", "No such file", "ENOENT"))):
                requested.append(dict(kind="tool", target=command, why=outcomes.failure_context(row)))
    actor = [p for p in (i["work"].get("structured") or {}).get("permissions") or []
             if isinstance(p, dict) and p.get("kind") and p.get("target")]
    if requested or actor:
        permissions.submit(i["runId"], i["round"], requested + actor, workdir=i["workdir"],
                           repo_key=repo_key(i.get("target"), i.get("repoPath") or i["workdir"]), by="harness")
    requested.extend(actor)
    return sorted({permissions.request_id(p["kind"], p["target"]) for p in requested})


def _workspace_access(i, entry):
    """A cold npm cache needs a registry decision, never another coding attempt."""
    from swarm.approval import repo_key
    from swarm import coder
    ticket = entry["ticket"]
    if "harness" not in entry["output"]["owners"]:
        return
    work = Path(i["workdir"])
    host = "registry.npmjs.org"
    rid = permissions.request_id("network", host)
    # Older receipts marked the probe done even for missing lockfiles.
    # Only a submitted request establishes that access was considered.
    if rid in ticket["requests"]:
        return
    rows = [row for part in i["ownChecks"].values() for row in part.get("results", [])]
    if not any(r.get("outcome") == "DEPENDENCY_BLOCKED" and
               coder.npm_check(work, r.get("command", "")) for r in rows):
        return
    req = dict(kind="network", target=host, why="Restore the isolated check's missing npm dependencies.")
    permissions.submit(i["runId"], i["round"], [req], workdir=str(work),
                       repo_key=repo_key(i.get("target"), i.get("repoPath") or str(work)), by="harness")
    ticket["requests"].append(rid)


def _normalize(i, ticket):
    """Reject lost fork rows and stale selectors before admission or recording a pass."""
    from swarm import coder
    item, work, run = i["item"], i["workdir"], i["runId"]
    required = coder._names(item)
    expected = {c["id"]: c for c in coder.check_set(work, item, run)}
    rows = [r for branch in (i.get("ownChecks") or {}).values() if isinstance(branch, dict)
            for r in branch.get("results") or [] if isinstance(r, dict)]
    binding = dict(ticket.get("binding") or {})
    observed = set()
    current = git.working_tree(work)
    checked = {}
    for row in rows:
        cid = row.get("id")
        check = expected.get(cid)
        valid = bool(cid in required and check and cid not in observed and current
                     and row.get("command") == check["command"]
                     and bool(row.get("fixTarget")) == bool(check.get("fixTarget"))
                     and row.get("item") == item["id"] and row.get("ranOn"))
        observed.add(cid)
        if ticket.get("requireReceipt") and (cid in checked or not witnessed(run, ticket["claim"], row)):
            valid = False
        if valid and binding.get("baseTree"):
            valid = (binding["baseTree"] == row.get("baseTree") and
                     set(binding["inputPaths"]) <= set(row.get("inputPaths") or []))
        if valid and row.get("baseTree") and row.get("inputPaths"):
            paths = row["inputPaths"]
            valid = matches_tree(work, check, row, coder.projected_tree(work, row["baseTree"], current, paths))
            binding = {"baseTree": row["baseTree"], "inputPaths": paths}
        elif valid:
            valid = current == row["ranOn"]
        classified = outcomes.annotate(row) if valid else None
        if valid and row.get("outcome") in (None, classified["outcome"]):
            checked[cid] = classified
        else:
            checked[cid] = outcomes.annotate(dict(id=cid or "unknown", command=(check or {}).get("command", ""),
                                                  exitCode=None, output="Stale, duplicate or unbound check evidence"))
    for cid in required - observed:
        checked[cid] = outcomes.annotate(dict(id=cid, command=expected.get(cid, {}).get("command", ""),
                                              exitCode=None, output="Required check returned no result"))
    return list(checked.values()), binding, expected


def _resume(task, i, entry):
    if entry["action"] == "held":
        ticket = entry["ticket"]
        _workspace_access(i, entry)
        if ticket["requests"]:
            permissions.settle_tools(i["runId"])
            for rid in ticket["requests"]:
                permissions.install_granted(i["runId"], only=rid)
        version = _version(i, ticket["binding"], ticket.get("requests", []))
        # A prerequisite going away cannot buy a retry. Only its observed
        # return or a relevant change of source, selector or authority can.
        ready = runner_evidence.ready(ticket["binding"].get("probes", {}))
        if (version == ticket["version"] or version in entry["tested"]
                or set(ticket.get("restored", [])) - set(ready)):
            return _report(task, entry["output"])
        ticket.update(mode="recheck", version=version, item=ticket["original"])
        entry["action"] = "recheck"
        entry["output"].update(action="recheck", recover=True, reason="Verification inputs changed")
        team_board.set_state(i["runId"], "harness", i["item"]["id"], team_board.IN_PROGRESS,
                             reason="Verification inputs changed. Rechecking the affected evidence.")
    return ok(task, entry["output"])


def release(task, i, record_report):
    """Return each workstream verdict and its evidence to the parent."""
    run, name = i["runId"], i["item"]["id"]
    with record(run, name) as state:
        current = slot(task)
        history = state.setdefault("releases", {})
        if current in history:
            if i["item"].get("coderSinglePass"):
                return ok(task, history[current]["output"])
            return _resume(task, i, history[current])
        issued = state.get("issued", {}).get(current, {})
        if not issued and (state.get("latest") or i.get("claim")):
            return _report(task, {"reason": "Release has no matching dispatch"})
        if issued and (state.get("latest") != current or i.get("claim") not in (None, issued["claim"])
                       or i["work"].get("claim") != issued["claim"]):
            return _report(task, {"reason": "This attempt has no current dispatch receipt"})
        if issued:
            item = issued.get("original") if issued["mode"] in ("architect", "check author") else issued["item"]
        else:
            # A worker reload can take place after an already-issued session.
            item = {**i["item"], "attempt": int(task.iteration or 1)}
        i = {**i, "item": item}
        if item.get("ownerTests") and i["work"].get("status") == "success":
            from swarm.coder_pass import prepare_setup_lock
            waiting = prepare_setup_lock(task, i)
            if waiting is not None:
                return waiting
        rows, binding, checks = _normalize(i, issued)
        probes = {**issued.get("binding", {}).get("probes", {}), **runner_evidence.probes(i["workdir"], rows)}
        if probes:
            binding = {**binding, "probes": probes}
        # A permission belongs to the obligation across callbacks and repairs.
        # Losing the applied grant here turns new evidence back into a duplicate
        # of the original blocked attempt.
        applied = issued.get("requests", [])
        requests = sorted(set(applied) | set(_ask(i, rows)))
        if issued.get("mode") in ("architect", "check author"):
            recovery = i["work"]
            i["work"] = {**_previous(issued), "costUsd": recovery.get("costUsd", 0),
                         "recovery": (recovery.get("structured") or {}).get("summary", "")}
        done = i["work"].get("status") == "success" and (i["work"].get("structured") or {}).get("done") is True
        # Preserve all rows, including duplicated fork ordinals. The shared
        # release function still owns the budget, report and repair decision.
        i["ownChecks"] = {"bound": {"results": [{**r, "n": n} for n, r in enumerate(rows, 1)]}}
        version = _version(i, binding, requests)
        tested = state.setdefault("tested", [])
        duplicate = version in tested
        result = record_report(task, {**i, "freshEvidence": not duplicate, "submittedPermissions": requests})
        data = result.output_data or {}
        if "accepted" not in data:
            return result
        if item.get("coderSinglePass"):
            # The graph reports even a red or deferred owner. No local decision
            # can pay for another agent, run a second check or wait for a fix.
            action = ("deferred" if issued.get("mode") == "deferred" else
                      "accepted" if data["accepted"] else "reported")
            failures = sorted((row["id"], (row.get("runnerEvidence") or {}).get("cases", []))
                              for row in rows if row["outcome"] != "PASS")
            report = {"status": i["work"].get("status"), **{k: (i["work"].get("structured") or {}).get(k)
                                                             for k in ("done", "summary", "files")}}
            ticket = dict(original=item, binding=binding, report=report, version=version, requests=requests)
            reason = "" if data["accepted"] else ((i.get("review") or {}).get("structured") or {}).get("notes") or report.get("summary")
            attempt = int(task.iteration or 1)
            red = [r for r in rows if r["outcome"] != "PASS"]
            # Spend an attempt only on what the item can change. A runner or
            # dependency failure owned by the harness returns at once with its note.
            factory = [r for r in red if outcomes.ROUTES.get(r["outcome"], ("",))[0] == "harness"]
            if factory and action == "reported":
                reason = "; ".join(f"{r['id']}: {outcomes.ROUTES[r['outcome']][1]} {outcomes.failure_context(r)[-600:]}"
                                   for r in factory)
            if action == "reported" and attempt < ATTEMPTS and not factory and not set(requests) - set(applied):
                # The item's own loop: the next attempt starts from this one's work
                # on the tree with the failing output and the reviewer's reasons.
                # A pending permission request waits for its decision instead.
                why = "\n".join([str(reason or "")] + [outcomes.failure_context(r) for r in red])[-4000:]
                action = "repair"
                ticket.update(mode="repair", item={**item, "attempt": int(item.get("attempt") or 1) + 1,
                                                   "previousAttempt": {"attempt": attempt, "why": why}})
            elif action == "reported":
                team_board.set_state(run, "agent:" + name, name, team_board.BLOCKED, attempt=attempt,
                                     waiting_for="architect",
                                     reason=f"Not delivered after {attempt} attempt(s): {str(reason)[:1500]}")
            elif action == "deferred":
                team_board.set_state(run, "harness", name, team_board.BLOCKED, waiting_for="architect",
                                     reason="Skipped: prerequisites not delivered: " + ", ".join(issued.get("deferredBy", [])))
            output = dict(action=action, accepted=data["accepted"], again=action == "repair", recover=False, reason=reason,
                          results=[{k: r.get(k) for k in ("id", "outcome", "output")} for r in rows if r["outcome"] != "PASS"],
                          deferredBy=issued.get("deferredBy", []), failed=[] if action=="deferred" else [r["id"] for r in rows if outcomes.repairable(r)],
                          unverified=[r["id"] for r in rows if action=="deferred" or outcomes.blocked(r)])
            history[current] = dict(action=action, ticket=ticket, output=output, failures=failures)
            return ok(task, output)
        owners = outcomes.destinations([r["outcome"] for r in rows], data["accepted"], data["again"], done)
        if not duplicate:
            tested.append(version)
        targets = sorted(r["id"] for r in rows if r["outcome"] != "PASS")
        report = {"status": i["work"].get("status"), **{k: (i["work"].get("structured") or {}).get(k)
                                                        for k in ("done", "summary", "files")}}
        access = dict(issued.get("access", {}))
        for cid in issued.get("targets", []):
            if applied:
                access[cid] = applied
        ticket = dict(original=item, item=item, binding=binding, report=report, requests=requests,
                      version=version, targets=targets, access=access)
        ticket["restored"] = runner_evidence.ready(probes)
        # Scope the allowance to the remaining demonstrated cases. A new
        # candidate requires a new check, never a new allowance by itself.
        remaining = sorted((r["id"], (r.get("runnerEvidence") or {}).get("cases", []))
                           for r in rows if r["outcome"] != "PASS")
        cause = digest(name, remaining)
        remedies = state.setdefault("remedies", {})
        prior = remedies.get(cause, "fresh")
        defect = any(outcomes.repairable(r) for r in rows) and not any(outcomes.blocked(r) for r in rows)
        intent = decide("build", "mismatch" if defect else "gap", prior)
        reason = " · ".join(outcomes.describe(r) for r in rows if r["outcome"] != "PASS")
        action = "held"
        if owners == {"accepted"}:
            action = "accepted"
        elif (not duplicate and owners == {"implementer"} and intent == "repair"):
            remedies[cause] = "attempted"
            action = "repair"
            ticket.update(mode=action, item=data["next"])
        elif (intent == "diagnose" and done and owners <= {"implementer", "architect", "check author"}):
            blockers = [r for r in rows if r["outcome"] in ("UNRESOLVED", "INVALID_CHECK")
                        or (defect and outcomes.repairable(r))]
            if blockers:
                remedies[cause] = "diagnosed"
                if defect:
                    owners = {"architect"}
                    reason = "The same defect remains after repair. Diagnose without another implementation."
                affected = [checks[r["id"]] for r in blockers if r["id"] in checks]
                repair = outcomes.recovery_item(item, blockers, affected)
                # Never grant application ownership to an evidence repair.
                paths = {c["file"] for c in affected if c.get("file") and c["id"] not in item.get("retainedChecks", [])}
                allowed = sorted(p for p in paths | set(repair["owns"]) if git.within_write_roots(p, item["owns"]))
                action = "architect" if "architect" in owners else "check author"
                ticket.update(mode=action, item={**repair, "owns": [] if defect else allowed})
        granted = _signal(run, set(requests) - set(applied))
        if action == "held" and granted and version not in state.setdefault("grants", []):
            state["grants"].append(version)
            action = "recheck"
            ticket.update(mode=action)
        if action == "held":
            reason = reason or "Missing completed work report or explicit repair authority"
            if prior == "diagnosed" and owners <= {"implementer", "architect", "check author"}:
                owners = {"architect"}
                reason = "No progress after diagnosis. Waiting for changed evidence. " + reason
            elif duplicate:
                reason = "No new evidence. " + reason
            team_board.set_state(run, "harness", name, team_board.BLOCKED, attempt=item["attempt"],
                                 waiting_for=", ".join(sorted(owners)), reason=reason)
        output = {**data, "action": action, "owners": sorted(owners), "targets": targets, "reason": reason,
                  "attempt": item["attempt"], "accepted": action == "accepted", "again": action == "repair",
                  "recover": action in ("architect", "check author", "recheck"), "next": ticket["item"]}
        history[current] = entry = dict(action=action, ticket=ticket, output=output, tested=list(tested))
        blackboard.post_fact(run, "harness", KIND, {k: v for k, v in
                             dict(item=name, step=current, **output).items() if k not in ("next", "reviewRepair")})
        return _resume(task, i, entry)


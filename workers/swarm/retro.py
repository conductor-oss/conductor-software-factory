"""The retrospective of a finished swarm run (``run_retrospective``): what happened, and what to learn from it.

Every run gets one, however it ends: the run starts it as its last step, Conductor starts it as the
failure workflow of a failed run, the console starts it when a person stops a run, and the next run's
first step (``catch_up``) starts it for a run stopped any other way (the Conductor UI or CLI, a worker
that died). Whichever comes first claims the run on its board; the others see the claim and skip.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time

from conductor.client.worker.worker_task import worker_task

from common import blackboard as bb, conductor_config, retrospective
from common.results import fail, ok

log = logging.getLogger("coding-harness.workers.retro")

# How far back the catch-up looks, and how many retrospectives one run start may begin.
CATCH_UP_DAYS = 7
CATCH_UP_MAX = 5
_POLICY_KEYS = ("modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256", "modelsConfig", "modelOverrides")


def _mapping(v) -> dict:
    return {str(k): val for k, val in v.items()} if isinstance(v, dict) else {}


def _list(v) -> list:
    return v if isinstance(v, list) else ([v] if v else [])


def _workflow(workflow_id: str, *, tasks: bool = False) -> dict:
    """The run's execution from Conductor; {} when it cannot be read."""
    try:
        got = conductor_config.api("GET", f"/workflow/{workflow_id}?includeTasks={'true' if tasks else 'false'}")
        return got if isinstance(got, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def task_failures(workflow_id: str, *, limit: int = 15, depth: int = 4) -> list[dict]:
    """Why tasks actually failed, across the run and its ``swarm_item`` sub-workflows. The board records
    outcomes; the mechanism (a git error, a missing toolchain, a sandbox denial, a model the account cannot
    use) is only in the failed task's reason."""
    seen, out, stack = set(), [], [(workflow_id, 0)]
    while stack and len(out) < limit:
        wid, level = stack.pop()
        for t in _workflow(wid, tasks=True).get("tasks") or []:
            reason = str(t.get("reasonForIncompletion") or "").strip()
            if t.get("status") in ("FAILED", "FAILED_WITH_TERMINAL_ERROR", "COMPLETED_WITH_ERRORS", "TIMED_OUT") \
                    and reason:
                core = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27,}", "<id>", reason)[:400]
                if core not in seen:
                    seen.add(core)
                    out.append({"task": t.get("referenceTaskName"), "type": t.get("taskType"), "reason": core})
            if t.get("taskType") == "SUB_WORKFLOW" and t.get("subWorkflowId") and level < depth:
                stack.append((t["subWorkflowId"], level + 1))
    return out[:limit]


def _since_recovery(run: str) -> float:
    """When the harness last resumed this run after a failure (0 when never): a retrospective and its claim from
    before that were about the failure, and the run that went on gets its own (common/run_recovery.py)."""
    from common import run_recovery
    return max((float(f.get("ts") or 0) for f in bb.read_facts(run, kind=run_recovery.KIND)), default=0.0)


def _first_claim(run: str, me: str) -> bool:
    """Claim the run's retrospective for ``me``; True when this claim is the first one on the board since the run
    was last resumed."""
    since = _since_recovery(run)
    bb.post_fact(run, "retrospective", retrospective.CLAIM_KIND, {"by": me, "ts": time.time()})
    claims = sorted((f for f in bb.read_facts(run, kind=retrospective.CLAIM_KIND) if float(f.get("ts") or 0) > since),
                    key=lambda f: float(f.get("ts") or 0))
    return bool(claims) and str(_mapping(claims[0].get("data")).get("by")) == me


def start(run: str, *, inputs: dict | None = None, domain: str = "") -> str:
    """Start ``run_retrospective`` for a run, on the run's own worker domain (its evidence is in the run's checkout);
    the new execution id, or "" when Conductor refused. ``POST /workflow`` (not ``/workflow/{name}``, which cannot carry
    a domain)."""
    from common import worker_domain
    body = {"runId": run, **{k: v for k, v in _mapping(inputs).items() if v not in (None, "")}}
    try:
        got = conductor_config.api("POST", "/workflow", worker_domain.start_body(
            {"name": "run_retrospective", "input": body}, domain))
        return str(got or "").strip().strip('"')
    except Exception as e:  # noqa: BLE001 - a missed start is caught up by the next run
        log.warning("retrospective of %s not started: %s", run, e)
        return ""


def _epoch_ms(v) -> int:
    """A Conductor time as epoch milliseconds: search rows carry ISO strings (``2026-11-17T07:16:05.603Z``),
    executions carry numbers."""
    if isinstance(v, (int, float)):
        return int(v)
    text = str(v or "").strip()
    if text.isdigit():
        return int(text)
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def catch_up(*, current: str = "", days: int = CATCH_UP_DAYS, limit: int = CATCH_UP_MAX, min_age_s: float = 0,
             settled=None) -> list[str]:
    """Start the retrospective of every recently finished swarm run that never got one (newest first, at most
    ``limit``). ``min_age_s`` leaves runs that ended more recently; ``settled(row)`` leaves runs the caller says are
    not over (a failed run the workers may still resume). Never raises: a run's first step must not fail on it."""
    try:
        since = int((time.time() - days * 86400) * 1000)
        query = (f"workflowType IN ({','.join(retrospective.RUN_TYPES)}) "
                 "AND status IN (COMPLETED,FAILED,TERMINATED,TIMED_OUT)")
        from urllib.parse import quote
        rows = (conductor_config.api(
            "GET", f"/workflow/search?start=0&size=100&sort=startTime:DESC&freeText=*&query={quote(query)}") or {})
        from common import worker_domain
        # Only this worker's own domain's runs: their checkouts are on this machine (common/worker_domain.py).
        rows = [r for r in _list(_mapping(rows).get("results"))
                if _epoch_ms(_mapping(r).get("startTime")) >= since and _mapping(r).get("workflowId") != current
                and worker_domain.owns(_mapping(r))
                and (not min_age_s or _epoch_ms(_mapping(r).get("endTime")) <= (time.time() - min_age_s) * 1000)
                and (settled is None or settled(_mapping(r)))]
        started = []
        for wid in retrospective.needing_retrospective(rows, retrospective.claimed)[:limit]:
            wf = _workflow(wid)
            inp = _mapping(wf.get("input"))
            if start(wid, inputs={k: inp.get(k) for k in _POLICY_KEYS}, domain=worker_domain.of_run(wf)):
                started.append(wid)
        return started
    except Exception as e:  # noqa: BLE001
        log.warning("retrospective catch-up skipped: %s", e)
        return []


def clean_deploy(wf: dict, ev: dict) -> bool:
    """A deploy that packaged by its recipe (no agent session), deployed, and failed nowhere: nothing in it for a team to
    learn, and its retrospective session was the only model call of the run (its report is always set, so `happened`
    was always true)."""
    if str(wf.get("workflowName") or wf.get("workflowType") or "") != "deploy" or ev.get("taskFailures"):
        return False
    agents = [t for t in _list(wf.get("tasks")) if _mapping(t).get("taskType") == "coding_agent"]
    return not agents and str(ev.get("verdict") or "").upper() == "DEPLOYED"


@worker_task(task_definition_name="retro_evidence")
def retro_evidence(task):
    """Gather what happened in a finished run and build the retrospective's prompt. Skips a run whose
    retrospective already ran (or another trigger claimed first) and a run that did nothing."""
    i = task.input_data or {}
    try:
        run = str(i.get("runId") or i.get("workflowId") or "").strip()
        me = str(task.workflow_instance_id or "")
        if not run:
            return ok(task, {"skip": "yes", "reason": "no run"}, ["[retro_evidence] skip: no run"])
        since = _since_recovery(run)
        if any(float(f.get("ts") or 0) > since for f in bb.read_facts(run, kind=retrospective.RETRO_KIND)) \
                or not _first_claim(run, me):
            return ok(task, {"skip": "yes", "reason": "already done", "runId": run},
                      [f"[retro_evidence] skip {run}: its retrospective already ran or is running"])
        wf = _workflow(run, tasks=True)
        setup = next((t for t in _list(wf.get("tasks")) if _mapping(t).get("referenceTaskName") == "setup"), {})
        intake = next((t for t in _list(wf.get("tasks")) if _mapping(t).get("referenceTaskName") == "intake"), {})
        workdir = str(i.get("workdir") or _mapping(_mapping(setup).get("outputData")).get("workdir") or "")
        repo = str(i.get("repoPath") or _mapping(_mapping(intake).get("outputData")).get("repoPath")
                   or _mapping(wf.get("input")).get("repoPath") or "")
        if str(wf.get("workflowName") or wf.get("workflowType") or "") == "qa" and workdir:
            # This step runs once for every QA run that ended, a stopped one included: the one place that can
            # stop the services its tests shared (swarm/qa.py).
            from swarm import qa as qa_tasks
            left = qa_tasks.run_ended(workdir)
            if left:
                log.info("QA run %s ended: stopped %s", run, ", ".join(left))
        ev = retrospective.evidence(run, wf, failures=task_failures(run))
        for k in ("verdict", "report"):  # the run's own last step knows its outcome before Conductor does
            if str(i.get(k) or "").strip():
                ev[k] = str(i[k])[:2500]
        if str(i.get("failureStatus") or i.get("reason") or "").strip() and not ev["report"]:
            ev["report"] = f"{i.get('failureStatus') or 'FAILED'}: {str(i.get('reason') or '')[:2400]}"
        if not retrospective.happened(ev) or clean_deploy(wf, ev):
            return ok(task, {"skip": "yes", "reason": "nothing happened in the run", "runId": run},
                      [f"[retro_evidence] skip {run}: nothing happened"])
        langs = retrospective.detect_languages(workdir if os.path.isdir(workdir) else repo)
        key, host_name = retrospective.repo_key(repo), retrospective.host()
        domain = retrospective.domain_of(workdir if os.path.isdir(workdir) else repo)
        prior = retrospective.on_file(retrospective.lists(repo=key, languages=langs, host_name=host_name, domain=domain),
                                      repo=key)
        worktree = workdir if workdir and os.path.isdir(workdir) else repo
        if not worktree or not os.path.isdir(worktree):
            # The run failed before it had a checkout (a link intake could not fetch): the agent still reads the
            # evidence, from an empty repository of its own, since an environment lesson (a sign-in, a tool) is
            # often all such a run has to teach.
            import tempfile
            from common import git
            worktree = os.path.join(tempfile.gettempdir(), "conductor-retro", run)  # outside every repository
            os.makedirs(worktree, exist_ok=True)
            git.ensure_repo(worktree)
        return ok(task, {"skip": "no", "runId": run, "repoPath": repo, "worktreePath": worktree, "repoKey": key,
                         "languages": langs, "host": host_name, "domain": domain,
                         "promptContext": retrospective.prompt_context(ev, languages=langs, host_name=host_name,
                                                                       prior=prior),
                         "schema": retrospective.SCHEMA, "mergeSchema": retrospective.MERGE_SCHEMA},
                  [f"[retro_evidence] {run} verdict={ev.get('verdict') or ev.get('status')} items={len(ev['items'])} "
                   f"failures={len(ev['taskFailures'])} langs={langs} worktree={worktree}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "retro_evidence", e)


@worker_task(task_definition_name="retro_record")
def retro_record(task):
    """Record the retrospective agent's learnings in the shared store, scoped (repo / environment / language /
    process), and note the outcome on the run's board (the console's run page shows it)."""
    i = task.input_data or {}
    try:
        out = _mapping(i.get("retro"))
        candidates = []
        for src in (out.get("structured"), out.get("result"), out):
            obj = src
            if isinstance(obj, str):
                try:
                    obj = json.loads(obj)
                except (ValueError, TypeError):
                    continue
            if isinstance(obj, dict) and "learnings" in obj:
                candidates.append(obj)
        # The payloads the validator rejected, newest first: the real retrospective when the accepted one is the
        # placeholder the model sent to get past the validator (run R182).
        candidates += [a for a in reversed(_list(out.get("structuredAttempts"))) if isinstance(a, dict)]
        body = retrospective.salvage(candidates)
        run = str(i.get("runId") or "")
        repo, langs = str(i.get("repoKey") or ""), [str(x) for x in _list(i.get("languages"))]
        host_name = str(i.get("host") or retrospective.host())
        # The second pass (``mergeOnly``) only shortens lists: it records nothing that replaces nothing, leaves the
        # run's retrospective note as the first pass wrote it, and never asks for a further pass.
        merge_only = str(i.get("mergeOnly") or "").strip().lower() in ("true", "yes", "1")
        domain = str(i.get("domain") or "").strip()
        refused: list[dict] = []
        written = retrospective.record(_list(body.get("learnings")), repo=repo, languages=langs, host_name=host_name,
                                       run=run, merge_only=merge_only, domain=domain, refused=refused)
        if run and not merge_only:
            # What this run's agents applied, onto the learnings board, where runs that applied a learning are
            # counted (``retro_propose``).
            retrospective.note_applied(run)
            bb.post_fact(run, "retrospective", retrospective.RETRO_KIND,
                         {"summary": str(body.get("summary") or "")[:2000], "learnings": written, "refused": refused})
        by_scope: dict[str, int] = {}
        for x in written:
            by_scope[x["scope"]] = by_scope.get(x["scope"], 0) + 1
        merged = len({m for x in written for m in x.get("merges") or []})
        run_lists = retrospective.lists(repo=repo, languages=langs, host_name=host_name, domain=domain)
        # The first pass sends the lists that are due to the merging agent and notes it at once, so a
        # retrospective finishing beside this one does not send them too; the second notes them again once its
        # answer is recorded, so the rules it wrote do not count as growth.
        long = {} if merge_only else retrospective.due_for_merge(run_lists)
        retrospective.note_merge(retrospective.over_limit(run_lists) if merge_only else long, by=f"retrospective:{run}")
        sizes = {f"{scope}:{key}" if scope in ("language", "environment", "domain") else scope: len(items)
                 for (scope, key), items in run_lists.items() if items}
        return ok(task, {"summary": str(body.get("summary") or ""), "recorded": len(written), "byScope": by_scope,
                         "merged": merged, "learnings": written, "refused": refused, "lists": sizes,
                         "mergeNeeded": "yes" if long else "no",
                         # every learning marked with its project, this run's included: the mark is what moves it
                         "mergeContext": {"lists": retrospective.on_file(long, repo="")} if long else {}},
                  [f"[retro_record] {run}{' merge pass' if merge_only else ''} recorded={len(written)} {by_scope}; "
                   f"refused={len(refused)} {[r['reason'] for r in refused]}; "
                   f"{merged} older learning(s) replaced; lists now {sizes}"
                   + (f"; past their limit: {[k[0] for k in long]}" if long else "")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "retro_record", e)


@worker_task(task_definition_name="retro_propose")
def retro_propose(task):
    """Propose the learning agents applied in the most runs (at least two) and never proposed as a change to the role
    prompts that carried it: push its branch of the factory (common/prompt_proposal.py) and hand ``pr_create`` what
    it opens as a draft if the worker has an explicit proposal checkout. The description names one learning
    and its prompts. Run identifiers remain on the board. The next retrospective can propose another lesson after the pull request is merged or closed
    (``prompt_proposal.open_proposal``). A learning that cannot be proposed does not
    hold up the ones after it: one whose prompts already say it is marked proposed, one whose prompts are not on the
    default branch yet is passed over this time. A step retried after it proposed answers the same again."""
    i = task.input_data or {}
    try:
        from common import prompt_proposal
        run, repo = str(i.get("runId") or ""), prompt_proposal.factory()
        if not run or not repo:
            return ok(task, {"propose": "no", "reason": "no run" if not run else f"{prompt_proposal.REPO_ENV}=off"})
        again = retrospective.proposed_by(run)
        if not again:
            # One learning pull request at a time (prompt_proposal.open_proposal): the next proven learning waits on
            # the board, the most-cited first, until a person merges or closes the open one.
            waiting, unknown = prompt_proposal.open_proposal(repo)
            if waiting or unknown:
                return ok(task, {"propose": "no", "reason": unknown or f"a learning's pull request is still open: {waiting}; "
                                 "the next is proposed when a person merges or closes it"})
        passed: list[str] = []
        base = ""
        for learning in [again] if again else retrospective.proven():
            # Fetched once, and only for a learning a prompt of its roles carried: one that cannot be proposed is
            # passed over before any git command, at every retrospective until a run adds the use.
            if prompt_proposal.keys(learning) and not base:
                base = prompt_proposal.prepare(repo)
            made = prompt_proposal.propose(learning, factory=repo, base=base)
            if made.get("skip"):
                passed.append(f"{learning.get('id')}: {made['skip']}")
                if made["skip"] == prompt_proposal.CARRIED and not again:
                    retrospective.mark_proposed(learning, run=run, branch="")
                continue
            # Marked proposed only once its pull request exists (``retro_proposed``, after ``pr_create``).
            return ok(task, {"propose": "yes", "learning": learning.get("id"), "runs": learning.get("runs"),
                             # what retro_proposed marks, so it need not read every proven learning again
                             "proposal": {k: learning.get(k) for k in ("id", "text", "roles", "runs", "uses")},
                             "repoPath": repo, "head": made["branch"], "base": made["base"], "files": made["files"],
                             "title": made["title"], "summary": made["summary"], "draft": True, "passed": passed},
                      [f"[retro_propose] {learning.get('id')} applied in runs {learning.get('runs')}: pushed "
                       f"{made['branch']} changing {made['files']}" + (f"; passed over {passed}" if passed else "")])
        return ok(task, {"propose": "no", "passed": passed,
                         "reason": "no learning applied in two runs and not yet proposed" if not passed
                         else "none of the candidate learnings could be proposed: " + "; ".join(passed)})
    except Exception as e:  # noqa: BLE001
        return fail(task, "retro_propose", e)


@worker_task(task_definition_name="retro_proposed")
def retro_proposed(task):
    """Mark the learning ``retro_propose`` pushed as proposed, once ``pr_create`` opened or found its pull request
    (``url``). Marked at the push, a pull request that failed to open (``pr_create`` is optional) left the branch on the
    origin with no pull request and the learning never proposed again (2026-12-08 review). Unmarked, the next
    retrospective proposes it again: ``propose`` answers with the branch already on the origin, and ``pr_create`` opens
    its pull request then, or finds the one already open."""
    i = task.input_data or {}
    try:
        proposal = i.get("proposal") if isinstance(i.get("proposal"), dict) else {}
        run, lid = str(i.get("runId") or ""), str(proposal.get("id") or "")
        url, head = str(i.get("url") or "").strip(), str(i.get("head") or "")
        if not url:
            return ok(task, {"marked": False, "reason": "no pull request: the next retrospective proposes it again"})
        missing = [name for name, value in (("runId", run), ("proposal", lid)) if not value]
        if missing:
            return ok(task, {"marked": False, "url": url,
                             "reason": f"the pull request is open, but {' and '.join(missing)} did not arrive"})
        # Marked once, by whichever retrospective got there first: a retried step, or two retrospectives proposing the
        # same learning at once (the second's pr_create finds the first's pull request).
        if retrospective.is_proposed(lid):
            return ok(task, {"marked": True, "learning": lid, "url": url})
        # ``proposal`` is the learning as retro_propose proposed it, so this step does not read every proven learning
        # a second time (2026-12-08 review).
        retrospective.mark_proposed(proposal, run=run, branch=head)
        return ok(task, {"marked": True, "learning": lid, "url": url},
                  [f"[retro_proposed] {lid} proposed in {url}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "retro_proposed", e)

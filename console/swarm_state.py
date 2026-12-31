"""State on demand (§4.8): anyone — a human, the UI, an API client, another agent — can ask a running
swarm where it is, at any moment, and get an answer.

Two layers, both views over the boards (no state of their own):

- ``snapshot(run)`` — a structured, machine-readable state: lifecycle status and phase, progress, the
  teams of a program, what every agent is doing RIGHT NOW (the ``activity`` heartbeat implementers
  post from their tool hook), open escalations, recent events, spend against the ceiling. This is what
  the UI renders and what ``GET /api/state`` returns to other agents.
- ``ask(run, question)`` — a plain-language answer from Claude grounded in that snapshot (and the full
  timeline of any item the question names). This is what the message box and ``POST /api/ask`` use.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from functools import cache

from common import worker_domain

ACTIVE_WINDOW_S = 120.0     # an agent whose last tool call is older than this is not shown as active
MODEL = os.environ.get("SWARM_ASK_MODEL") or "claude-opus-5-5"
_TERMINAL = {"COMPLETED", "FAILED", "TERMINATED", "TIMED_OUT"}


def _console():
    try:
        from . import app as console_mod
    except ImportError:  # loaded as a top-level module next to console.py
        import app as console_mod
    return console_mod


def _trace():
    try:
        from . import board_trace
    except ImportError:
        import board_trace
    return board_trace


def _workflow(run: str, server_url: str | None = None, opener=None) -> dict:
    """The run's Conductor execution (status, name, input, running tasks); {} when unreachable."""
    base = (server_url or os.environ.get("CONDUCTOR_SERVER_URL") or "http://localhost:8080/api").rstrip("/")
    token = os.environ.get("CONDUCTOR_AUTH_TOKEN", "")
    req = urllib.request.Request(f"{base}/workflow/{run}?includeTasks=true",
                                 headers={**({"X-Authorization": token} if token else {})})
    try:
        with (opener or urllib.request.urlopen)(req) as resp:  # noqa: S310 - operator-configured URL
            return json.loads(resp.read() or b"{}")
    except Exception:  # noqa: BLE001 - state still renders from the board alone
        return {}


def _usage_wait(wf: dict) -> str:
    """"waiting for …" while a step of the run waits out a backend's usage limit (workers/common/usage_limit.py), else
    "". The step shows as running in Conductor; this says what it is waiting for and when it goes on."""
    run = str(wf.get("workflowId") or "")
    if not run or str(wf.get("status") or "") in _TERMINAL:
        return ""
    import time
    from common import blackboard as bb
    now = time.time()
    current = [f for f in bb.read_facts(run, kind="usage_limit")
               if float(f.get("ts") or 0) + float((f.get("data") or {}).get("waitSeconds") or 0) > now]
    if not current:
        return ""
    d = current[-1].get("data") or {}
    at = str(d.get("resetsAt") or "")
    when = ""
    if at:
        import datetime as dt
        try:
            when = " at " + dt.datetime.fromisoformat(at).astimezone().strftime("%H:%M")
        except ValueError:
            when = ""
    return (f"waiting for the model's usage limit to reset{when}: the {str(d.get('ref') or 'step').split('__')[0]} step "
            "runs again then, and the run carries on")


def _phase(wf: dict, view: dict) -> str:
    """What the run is doing, in a sentence. A QA run's findings are checked by the harness as they are listed
    (workers/common/qa_live.py): how many it has confirmed and denied so far goes with the sentence."""
    said = _phase_text(wf, view)
    waiting = _usage_wait(wf)
    if waiting:
        return waiting
    checks = view.get("qaChecks") or {}
    so_far = ", ".join(f"{n} {word}" for word, n in (("confirmed", checks.get("confirmed")), ("denied", checks.get("not_reproduced")),
                                                      ("failing sometimes", checks.get("intermittent"))) if n)
    return f"{said} — checked so far: {so_far}" if so_far and str(wf.get("status")) not in _TERMINAL else said


def measuring(wf: dict) -> dict:
    """The newest measurement of a build run (swarm/tasks.py ``swarm_measure``): ``{"round", "running", "pass",
    "checks": [{id, command, status, seconds, exitCode, alone, tail}]}``, or {} before the first. While it runs, its
    checks come from the step's progress; once it ends, from its results."""
    import re
    tasks = wf.get("tasks") or []
    for index in reversed(range(len(tasks))):
        t = tasks[index]
        ref = str(t.get("referenceTaskName") or "")
        if ref.startswith(("repair_plan__", "edit_plan__")):
            patch = tasks[index:]
            if any(x.get("status") in ("IN_PROGRESS", "SCHEDULED") for x in patch):
                return {"round": int(ref.split("__")[-1]), "running": True, "reused": False,
                        **sub_measure(t, child={"tasks": patch})}
        if not ref.startswith(("measure", "remeasure", "baseline", "repair_result", "edit_result")):
            continue
        if (t.get("outputData") or {}).get("skipped"):  # nothing measured on that tree: the measurement before it
            continue
        out = t.get("outputData") or {}
        m = re.search(r"__(\d+)$", ref)
        running = t.get("status") in ("IN_PROGRESS", "SCHEDULED")
        if running and t.get("taskType") == "SUB_WORKFLOW":
            # The ``measure`` workflow (workers/swarm/measure.py): each check is a task of its own in it.
            m = re.search(r"__(\d+)$", ref)
            return {"round": int(m.group(1)) if m else int(ref == "measure"), "running": True, **sub_measure(t), "reused": False}
        if running:
            checks = out.get("checks") if isinstance(out.get("checks"), list) else []
        else:
            checks = [{"id": r.get("id"), "command": r.get("command"), "exitCode": r.get("exitCode"),
                       "seconds": round(float(r.get("seconds") or 0), 1),
                       "status": "stalled" if r.get("stalled") else "passed" if r.get("exitCode") == 0 else
                                 "not measured" if r.get("unmeasured") else "failed",
                       **({"tail": str(r.get("output") or "")[-400:]} if r.get("exitCode") != 0 or r.get("stalled") else {})}
                      for r in (out.get("results") or []) if isinstance(r, dict)]
        return {"round": int(m.group(1)) if m else int(ref == "measure"), "running": running, "pass": out.get("pass") or "",
                "checks": checks, "progress": str(out.get("progress") or "") if running else "",
                "reused": bool(out.get("reused"))}
    return {}


_STEP_WORDS = {"prepare": "committing the tree and deciding which checks run", "build": "building the app once for every check",
               "settle": "running again, alone and one at a time, what failed beside other checks",
               "alone_first": "deciding which checks run again alone", "alone_later": "deciding which checks run again alone",
               "finish": "putting the results together"}


def sub_measure(t: dict, fetch=None, *, child=None) -> dict:
    """A running ``measure`` sub-workflow, from its tasks: every check task's state, and the step it is at."""
    import time as _time
    child = child or (fetch or _workflow)(str(t.get("subWorkflowId") or (t.get("outputData") or {}).get("subWorkflowId") or ""))
    checks, step = [], ""
    tasks = [c for c in child.get("tasks") or [] if not c.get("retried")]
    # The checks that run alone, one after another, are tasks of a chain of their own (swarm/measure.py alone_chain,
    # and a build tool's lane): shown with the rest, and named as the step while one runs.
    for c in list(tasks):
        if c.get("taskType") == "SUB_WORKFLOW" and c.get("subWorkflowId") and any(
                key in str(c.get("referenceTaskName") or "") for key in ("chain", "measurement_graph")):
            inner = (fetch or _workflow)(str(c["subWorkflowId"])) or {}
            tasks.extend(c for c in inner.get("tasks") or [] if not c.get("retried"))
            if c.get("status") in ("IN_PROGRESS", "SCHEDULED") and str(c.get("referenceTaskName")).startswith("alone_"):
                step = _STEP_WORDS["settle"]
    for c in tasks:
        ref = str(c.get("referenceTaskName") or "")
        if c.get("taskType") == "check_run" or str(c.get("taskDefName") or "") == "check_run":
            ids = (c.get("inputData") or {}).get("checks") or [ref]
            done = c.get("status") == "COMPLETED"
            results = {str(r.get("id")): r for r in (c.get("outputData") or {}).get("results") or [] if isinstance(r, dict)}
            if not (c.get("inputData") or {}).get("checks") and results:
                ids = list(results)
            output = c.get("outputData") or {}
            if ref.startswith("prepare_") and "ok" in output:
                results[ref] = {**output, "exitCode": 0 if output["ok"] else None}
            if ids == ["spec"] and results:
                ids = list(results)
            for cid in ids:
                r = results.get(str(cid)) or {}
                status = ("pruned" if r.get("pruned") else "blocked" if r.get("dependencyBlocked") else
                          "running" if c.get("status") in ("IN_PROGRESS", "SCHEDULED") and not r else
                          "stalled" if r.get("stalled") else "passed" if r.get("exitCode") == 0 else
                          "failed" if r else "waiting" if not done else "failed")
                started = (c.get("startTime") or 0) / 1000
                checks.append({"id": cid, "command": r.get("command") or "", "status": status,
                               "seconds": round(float(r.get("seconds") or (_time.time() - started if started and not r else 0)), 1),
                               "exitCode": r.get("exitCode"), "task": ref,
                               "progress": (c.get("outputData") or {}).get("progress") if status == "running" else "",
                               **({"tail": str(r.get("output") or "")[-400:]} if r and (r.get("exitCode") != 0 or r.get("stalled")) else {})})
        elif c.get("status") in ("IN_PROGRESS", "SCHEDULED") and ref in _STEP_WORDS and not step:
            step = _STEP_WORDS[ref]
    return {"checks": checks, "pass": "again alone" if step == _STEP_WORDS["settle"] else "",
            "progress": step or ("running the checks" if checks else "committing the tree and deciding which checks run"),
            "subWorkflowId": child.get("workflowId") or ""}


def measure_words(wf: dict) -> str:
    """A running measurement in a sentence: how many checks are done, how many failed, and what runs now."""
    m = measuring(wf)
    checks = m.get("checks") or []
    if not checks:
        first = (m.get("progress") or "").splitlines()[:1]
        return first[0] if first and first[0] else "committing the tree and running the checks"
    by = lambda s: [c for c in checks if c.get("status") == s]  # noqa: E731
    done = len(by("passed")) + len(by("failed")) + len(by("stalled"))
    now = by("running")
    said = f"{done} of {len(checks)} checks done ({len(by('passed'))} passed, {len(by('failed')) + len(by('stalled'))} failed)"
    if m.get("pass") == "again alone":
        said += "; running the failed ones again, alone, one at a time, so a clash between checks is not counted as a failure"
    if now:
        now.sort(key=lambda c: not c.get("progress"))
        said += "; now " + ", ".join(f"{c.get('progress') or c.get('id')} ({int(c.get('seconds') or 0)} s)" for c in now[:4])
    return said


def qa_test_runs(wf: dict, prefixes: tuple) -> dict:
    """The ``qa_test_run`` tasks of a QA run whose reference starts with one of ``prefixes`` (swarm/qa_runs.py): each run
    of a test is a task of its own, so how far along the runs are is read off their tasks. A chain of runs that go one
    at a time is one sub-workflow here, counted as one until it ends."""
    import time
    runs = [t for t in wf.get("tasks") or [] if str(t.get("referenceTaskName") or "").startswith(prefixes)
            and t.get("taskType") in ("qa_test_run", "SUB_WORKFLOW")]
    done = [t for t in runs if t.get("status") in ("COMPLETED", "COMPLETED_WITH_ERRORS", "FAILED", "FAILED_WITH_TERMINAL_ERROR",
                                                   "CANCELED", "TIMED_OUT", "SKIPPED")]
    failing = [t for t in done if t.get("taskType") == "qa_test_run"
               and (t.get("outputData") or {}).get("exitCode") not in (0, None)]
    now = time.time() * 1000
    running = [{"id": str(((t.get("inputData") or {}).get("test")) or t.get("referenceTaskName")),
                "seconds": int(max(0, now - float(t.get("startTime") or now)) / 1000)}
               for t in runs if t.get("status") == "IN_PROGRESS"]
    return {"total": len(runs), "done": len(done), "failing": len(failing), "running": running}


def qa_prepare_words(wf: dict) -> str:
    """What a QA run's preparation is doing: its prepare step's progress as it goes (swarm/qa.py ``qa_prepare``; it ran
    for 22 minutes in run R239 while this line read the same sentence), then the kept tests' runs, each a task."""
    tasks = wf.get("tasks") or []
    prepared = next((t.get("outputData") or {} for t in tasks
                     if str(t.get("referenceTaskName") or "") == "prepare" and t.get("status") == "COMPLETED"), None)
    if prepared is not None:
        runs = qa_test_runs(wf, ("kept_k", "kept_chain", "kept_again_k", "kept_again_chain"))
        now = ", ".join(f"{r['id']} ({r['seconds']} s)" for r in runs["running"][:4])
        reused = (f" ({prepared.get('keptReused')} more already passed on this code, not run again)"
                  if prepared.get("keptReused") else "")
        return (f"running the {prepared.get('keptRuns') or runs['total']} tests kept from earlier QA runs{reused}: "
                f"{runs['done']} of {runs['total']} run tasks done, {runs['failing']} failing" + (f"; now {now}" if now else ""))
    at = next((dict((t.get("outputData") or {}).get("progress") or {}) for t in reversed(tasks)
               if str(t.get("referenceTaskName") or "") == "prepare" and t.get("status") == "IN_PROGRESS"
               and isinstance((t.get("outputData") or {}).get("progress"), dict)), {})
    stage = at.get("stage")
    return {"tools": "installing the test tools", "snapshot": "building the snapshot every test runs on",
            "app": "starting the app to learn how it runs", "kept": "deciding how the kept tests run",
            "charters": "writing round one's charters", "screens": "comparing the pages with their product screens"}.get(
        str(stage), "installing the test tools and building the snapshot every test runs on")


def _phase_text(wf: dict, view: dict) -> str:
    status = str(wf.get("status") or "")
    if status in _TERMINAL:
        verdict = (wf.get("output") or {}).get("verdict")
        return f"finished ({status.lower()}{', ' + str(verdict) if verdict else ''})"
    running = [str(t.get("referenceTaskName") or "") for t in wf.get("tasks") or []
               if t.get("status") in ("IN_PROGRESS", "SCHEDULED")]
    if any(r.startswith("plan") for r in running) and not view["items"]:
        return "planning"
    if (wf.get("workflowName") or wf.get("workflowType")) == "qa":
        # A QA run (docs/QA.md), said as what it is doing.
        rnd = next((r.rsplit("__", 1)[1] for r in running if "__" in r), "")
        label = f"round {rnd}" if rnd.isdigit() else "this round"
        if "intake" in running or "setup" in running or "memory_read" in running:
            return "preparing the checkout"
        if "plan" in running:
            return "planning: the QA lead is reading the code and mapping where it can break"
        if "prepare" in running or any(r.startswith("kept") for r in running):
            return "preparing: " + qa_prepare_words(wf)
        if any(r.startswith(("measure", "test_r", "load_r")) for r in running):
            # How far along: each run of a test is a task of its own (swarm/qa_runs.py), this round's named test_r<n>
            # and load_r<n>.
            at = qa_test_runs(wf, (f"test_r{rnd}_", f"load_r{rnd}_")) if rnd.isdigit() else {}
            done = (f": {at['done']} of {at['total']} run tasks done, {at['failing']} failing so far"
                    if at.get("total") else "")
            return f"measuring {label}: the harness is running every test itself on fresh copies of the code{done}"
        if any(r.startswith(("evaluate", "architect_review")) for r in running):
            return f"reviewing {label}: the QA lead is ruling on the findings and deciding where to dig next"
        if any(r.startswith(("decide", "report_only")) for r in running):
            return f"settling {label}: writing the report and committing the tests"
        if "permissions" in running:
            return "waiting for approval: the team needs permission for something it cannot do"
        if "finish" in running:
            return "handing the QA branch back"
        states = [it.get("state") for it in view["items"]]
        parts = [f"{n} {word}" for word, n in (("being tested", states.count("in_progress")), ("waiting", states.count("backlog") + states.count("budget")),
                                               ("with their challenger", states.count("review")),
                                               ("reopened", states.count("reopened")), ("done", states.count("done"))) if n]
        if parts:
            return f"testing {label}: charters " + ", ".join(parts)
    if (wf.get("workflowName") or wf.get("workflowType")) == "deploy":
        # A deploy run (docs/DEPLOY.md): its steps say as they go what they are doing (their progress).
        base = [r.split("__")[0] for r in running]
        said = next((str((t.get("outputData") or {}).get("progress") or "") for t in reversed(wf.get("tasks") or [])
                     if t.get("status") in ("IN_PROGRESS", "SCHEDULED") and isinstance((t.get("outputData") or {}).get("progress"), str)), "")
        waiting = next((str((t.get("outputData") or {}).get("waiting") or "") for t in reversed(wf.get("tasks") or [])
                        if t.get("status") in ("IN_PROGRESS", "SCHEDULED") and (t.get("outputData") or {}).get("waiting")), "")
        if waiting:
            return f"waiting for {waiting}"
        for ref, words in (("intake", "preparing the checkout"), ("setup", "preparing the checkout"),
                           ("prepare", "reading how the code is packaged"),
                           ("package", "packaging: an agent is writing the Dockerfile and the release file"),
                           ("build", "building the image with Cloud Build"),
                           ("staging", "putting the release on staging"),
                           ("verify", "QA is testing the release on staging"),
                           ("promote", "sending the release to production without traffic"),
                           ("settle", "live on the new release: settling (a release with one before it is watched, and rolled back if it fails)"),
                           ("finish", "handing the deploy branch back")):
            if ref in base:
                # A step waiting for an approver says so first: "building the image" read as work under way while the
                # run sat on its permission request (deploy run R054).
                if said.startswith("waiting for"):
                    return said
                return f"{words}: {said}" if said and ref not in ("verify", "package") else words
    if not view["items"] and any(r.startswith(("expectations", "host_check", "statements", "listing", "component_")) for r in running):
        return "planning"
    if (wf.get("workflowName") or wf.get("workflowType")) in worker_domain.BUILD_TYPES:
        # The swarm's round, said as what it is doing: its items sit in "review" while the architect
        # judges them, and a done-count alone read "building (0/3 done)" through the whole review.
        rnd = next((r.rsplit("__", 1)[1] for r in running if "__" in r), "")
        label = f"round {rnd}" if rnd.isdigit() else "this round"
        waiting = sum(1 for it in view["items"] if it.get("state") == "review")
        designing = [r for r in running if r.startswith("design_graph_r0") or (r.startswith("item_") and r.rsplit("__", 1)[0].endswith("_r0"))]
        if any(r.startswith("design_review") for r in running):
            return "review: the lead architect is checking the designs for gaps"
        if any(r.startswith(("gap_dispatch", "gaps")) for r in running):
            return "gaps: architects are designing the pieces the review found missing"
        if "kickoff" in running:
            return "split: the lead architect is splitting the system into subsystems"
        if designing or any(r.startswith(("design_dispatch", "designs")) for r in running):
            return f"designing: {len(designing)} architect{'s' if len(designing) != 1 else ''}, one per subsystem"
        if any(r.startswith(("verify_", "verifiers")) for r in running):
            n = sum(1 for r in running if r.startswith("verify_") and not r.startswith("verify_fork"))
            return f"verifying {label}: {n} independent verifier{'s' if n != 1 else ''} at work"
        if any(r.startswith("gate") for r in running):
            return f"verifying {label}: the harness is reproducing the verifiers' findings"
        if any(r.startswith("rule") for r in running):
            return f"verifying {label}: the architect is ruling on reproduced findings"
        if any(r.startswith(("evaluate", "architect_review")) for r in running):
            return f"reviewing {label} ({waiting} item{'s' if waiting != 1 else ''} awaiting the architect)"
        if any(r.startswith(("repair_", "edit_")) and not r.startswith("repair_work") for r in running):
            return f"checking changes in {label}: " + measure_words(wf)
        if any(r.startswith(("measure", "remeasure", "baseline", "repair_result", "edit_result")) for r in running):
            return f"measuring {label}: " + measure_words(wf)
        if any(r.startswith("finish") for r in running):
            return "handing the branch back"
        if "permissions" in running:
            return "waiting for approval: the agents need permission for something they cannot do"
        if "intake" in running:
            return "reading the link and preparing the checkout"
        if "publish" in running:
            return "pushing the branch and opening the pull request"
        if "ci" in running:
            return "waiting for the repository's CI on the pull request"
        if "followup" in running:
            return "CI failed: a follow-up run is fixing it on the pull request"
        states = [it.get("state") for it in view["items"]]
        # Who is at work, by role: designers of delegated parts apart from the builders.
        designing = sum(1 for it in view["items"] if it.get("state") == "in_progress"
                        and str(it.get("kind") or "").lower() == "design")
        parts = [f"{n} {label}" for label, n in (
            ("designing", designing), ("working", states.count("in_progress") - designing),
            ("waiting on dependencies", states.count("backlog")), ("waiting for budget", states.count("budget")),
            ("reviewed", states.count("review")), ("held", states.count("blocked")),
            ("reopened", states.count("reopened")), ("done", states.count("done"))) if n]
        if parts:
            return f"building {label}: " + ", ".join(parts)
    r = view["rollup"]
    if not r.get("total"):
        return "starting" if status else "unknown (no board yet)"
    return f"building ({r.get('done', 0)}/{r.get('total', 0)} done)"


def _activity(runs: list[str]) -> list[dict]:
    from common import blackboard as bb
    now, latest = time.time(), {}
    for run in runs:
        for f in bb.read_facts(run, kind="activity", since=now - ACTIVE_WINDOW_S):
            d = f.get("data") or {}
            key = (run, str(d.get("item")))
            if key not in latest or float(f.get("ts") or 0) > latest[key]["ts"]:
                latest[key] = {"run": run, "item": d.get("item"), "tool": d.get("tool"),
                               "toolCalls": d.get("toolCalls"), "ts": float(f.get("ts") or 0)}
    out = []
    for a in latest.values():
        out.append({**a, "secondsAgo": round(now - a["ts"]), "ts": a["ts"]})
    return sorted(out, key=lambda a: a["secondsAgo"])


def _public_event(kind: str, data: dict) -> str:
    item = data.get("item")
    subject = item if isinstance(item, str) and item else "Work item"
    if kind == "state":
        change = {"backlog": "moved to the backlog", "ready": "is ready to start",
                  "in_progress": "is in progress", "review": "is in review", "budget": "is waiting for budget",
                  "blocked": "is blocked", "reopened": "was reopened", "done": "was marked done"}
        return f"{subject} {change.get(str(data.get('state')), 'changed state')}."
    if kind == "review":
        return f"Changes requested for {subject}." if data.get("verdict") == "changes" else f"Review recorded for {subject}."
    if kind == "exception":
        return f"Escalation {'resolved' if data.get('resolved') is True else 'raised'} for {subject}."
    if kind == "directive":
        return {"lift": "A directive was lifted.", "exempt": "A work item was exempted from a directive."}.get(
            str(data.get("op")), "A new directive was posted.")
    if kind == "lesson":
        return "A lesson was retracted." if data.get("op") == "retract" else "The team recorded a lesson."
    return {"delivery": "A delivery update was recorded.", "contract_event": "A contract update was recorded.",
            "decision": "The architect recorded a decision.", "decision_request": "The team requested an architect decision."}[kind]


def _recent(runs: list[str], limit: int = 12) -> list[dict]:
    from common import actors, blackboard as bb
    label = cache(actors.sender_label)
    trace = _trace()
    events = []
    for run in runs:
        for kind in ("state", "directive", "exception", "delivery", "review", "contract_event",
                     "lesson", "decision", "decision_request"):
            for f in bb.read_facts(run, kind=kind)[-limit:]:
                d = f.get("data") or {}
                if kind == "lesson":
                    summary = f"lesson: {d.get('text') or ''}"
                elif kind == "decision":
                    summary = f"ARCHITECT DECISION: {d.get('decision') or ''}"
                elif kind == "decision_request":
                    summary = f"asked the Architect to decide: {d.get('question') or ''}"
                else:
                    summary = trace._summary(kind, d, author=f.get("author"), label=label)
                events.append({"ts": f.get("ts"), "run": run, "kind": kind, "by": d.get("by") or f.get("author"),
                               "summary": summary, "publicSummary": _public_event(kind, d)})
    events.sort(key=lambda e: e["ts"] or 0)
    return events[-limit:]


def _learnings_used(run: str) -> dict:
    """Per role, the ids of the learnings this run's agents were handed and those they listed as applied
    (``retrospective.usage``). Read from the run's board like ``_retrospective``: a board that cannot be read fails
    the snapshot with the store's own error, as every other read here does."""
    from common import retrospective
    return retrospective.usage(run)


def _retrospective(run: str) -> dict | None:
    """What the run's retrospective concluded, once it ran: the summary, the learnings it recorded on the shared
    learning board (``_swarm_learnings``) and those it refused, with why (``retrospective.refusal``)."""
    from common import blackboard as bb
    facts = bb.read_facts(run, kind="retrospective")
    if not facts:
        return None
    d = facts[-1].get("data") or {}
    return {"summary": str(d.get("summary") or ""), "recorded": len(d.get("learnings") or []),
            "learnings": [{"scope": x.get("scope"), "text": x.get("text")} for x in d.get("learnings") or []
                          if isinstance(x, dict)],
            "refused": [{"reason": x.get("reason"), "text": x.get("text")} for x in d.get("refused") or []
                        if isinstance(x, dict)]}


def snapshot(run: str, *, blackboard_dir: str | None = None, server_url: str | None = None,
             opener=None, wf: dict | None = None, view: dict | None = None, live: dict | None = None) -> dict:
    """The run's current state, structured for UIs, APIs and other agents. ``wf``/``view`` let a caller
    that already fetched the execution and folded the board (the console's run view) pass them in;
    ``live`` (``live.collect``) adds the sessions the orchestrator says are running, so an agent that
    posts no per-tool activity (a Codex session) still shows as working, with what it is doing."""
    console = _console()
    wf = wf if wf is not None else _workflow(run, server_url, opener)
    if view is None:
        # Standalone state reads need the same child execution and session projection as the run page.
        if wf.get("workflowName") == "swarm_coder_v3" and live is None:
            return console._run_progress(run, wf, blackboard_dir, opener=opener, server_url=server_url)[2]
        view = console.board_json(run, blackboard_dir=blackboard_dir)
    runs = [run] + [str(c["run"]) for c in view.get("children") or [] if c.get("run")]
    from common import permissions  # the ceiling with every dollar added since it started (Add budget, a grant)
    ceiling = permissions.ceiling(run, (wf.get("input") or {}).get("ceilingUsd")) or (wf.get("input") or {}).get("ceilingUsd")
    spend = float(view["spend"].get("usd", 0) or 0)
    active = _activity(runs)
    # An agent's last tool call stays on the board for ACTIVE_WINDOW_S, but its session may have ended since: run
    # R231 read "delivered" while "working now" showed the architect, whose ruling session had returned its answer
    # two seconds before the run completed. A finished run has nobody working, and a tool call made by a session the
    # orchestrator says has ended (none still running for that item) is not work in progress.
    if str(wf.get("status") or "") in _TERMINAL:
        active = []
    elif live:
        sessions = live.get("sessions") or []
        running = {(s["run"], str(s["item"])) for s in sessions if s.get("status") == "running"}
        ended: dict = {}
        for s in sessions:
            if s.get("status") != "running" and s.get("endedAt"):
                key = (s["run"], str(s["item"]))
                ended[key] = max(ended.get(key, 0.0), float(s["endedAt"]))
        active = [a for a in active if (a["run"], str(a["item"])) in running
                  or a["ts"] > ended.get((a["run"], str(a["item"])), 0.0)]
    seen = {(a["run"], str(a["item"])) for a in active}
    for s in (live or {}).get("running") or []:
        if (s["run"], str(s["item"])) in seen:
            continue
        last = s.get("lastAction") or (s["lastCommands"][-1] if s["lastCommands"] else "")
        active.append({"run": s["run"], "item": s["item"] or s["role"], "role": s["role"],
                       "tool": (last[:120] or (s["lastText"][:120] if s["lastText"] else "") or "working"),
                       "toolCalls": s.get("toolCalls", s["commands"]), "seconds": s["seconds"], "tokens": s["tokens"], "costUsd": s["costUsd"],
                       "lastText": s["lastText"], "ts": s["updatedAt"] or s["startedAt"] or time.time(),
                       "secondsAgo": round(time.time() - float(s["updatedAt"] or s["startedAt"] or time.time()))})
    teams = [{"subsystem": c.get("subsystem"), "run": c.get("run"), "verdict": c.get("verdict") or "running",
              "done": c["rollup"].get("done", 0), "total": c["rollup"].get("total", 0),
              "escalations": c.get("openExceptions", 0)} for c in view.get("children") or []]
    if (wf.get("workflowName") or wf.get("workflowType")) == "qa":
        # The harness's verdicts on the run's findings so far, the latest for each test.
        from common import blackboard as bb
        latest = {}
        for fact in sorted(bb.read_facts(run, kind="qa_check"), key=lambda f: float(f.get("ts") or 0)):
            data = fact.get("data") or {}
            latest[(data.get("item"), data.get("test"))] = str(data.get("status"))
        tally: dict[str, int] = {}
        for status in latest.values():
            tally[status] = tally.get(status, 0) + 1
        view = {**view, "qaChecks": tally}
    phase = _phase(wf, view)
    if live and str(wf.get("status") or "") == "RUNNING":
        import live as live_mod
        doing = live_mod.phrase(live)
        if doing:
            phase = f"{phase} — {doing}"
    snap = {
        "run": run, "workflow": wf.get("workflowName") or "", "status": wf.get("status") or "unknown",
        "phase": phase, "progress": {"done": view["rollup"].get("done", 0),
                                               "total": view["rollup"].get("total", 0)},
        "items": [{"id": it.get("id"), "state": it.get("state"), "deliverable": it.get("deliverable") or "code",
                   "reason": it.get("reason") or ""} for it in view["items"]],
        "teams": teams, "activeAgents": active,
        "escalations": [{"item": e.get("item"), "kind": e.get("kind"), "detail": e.get("detail")}
                        for e in view["exceptions"]],
        "constraints": [{"id": d.get("id"), "target": d.get("target"), "text": d.get("text"), "by": d.get("by")}
                        for d in view["constraints"]],
        "recentEvents": _recent(runs),
        "spend": {"usd": round(spend, 4), "ceilingUsd": ceiling},
        "retrospective": _retrospective(run),
        "learningsUsed": _learnings_used(run),
        "failure": _failure(wf),
        "updatedAt": time.time(),
    }
    snap["summary"] = summarize(snap)
    return snap


def _failure(wf: dict) -> dict | None:
    """Why a run failed or was stopped, from Conductor: the run's reason and each failed task's, once
    per distinct reason. The board records nothing for a run that died before planning (run R265
    failed on `git rev-parse HEAD` in a directory that was not a repository), so without this a question
    "why did it fail?" was answered "the snapshot does not say"."""
    status = str(wf.get("status") or "")
    if status not in ("FAILED", "TERMINATED", "TIMED_OUT"):
        return None
    tasks, seen = [], set()
    for t in wf.get("tasks") or []:
        if t.get("status") in ("FAILED", "FAILED_WITH_TERMINAL_ERROR", "TIMED_OUT"):
            reason = str(t.get("reasonForIncompletion") or "").strip()
            key = (t.get("referenceTaskName"), reason)
            if reason and key not in seen:
                seen.add(key)
                tasks.append({"task": t.get("referenceTaskName"), "type": t.get("taskType"),
                              "reason": reason[:1500], "attempts": sum(
                                  1 for x in wf.get("tasks") or [] if x.get("referenceTaskName") == t.get("referenceTaskName"))})
    return {"status": status, "reason": str(wf.get("reasonForIncompletion") or "").strip()[:1500], "failedTasks": tasks}


def summarize(s: dict) -> str:
    """One line a human or an agent can read at a glance."""
    parts = [f"{s['workflow'] or 'run'} {s['run'][:8]}: {s['phase']}"]
    if s["teams"]:
        done = sum(1 for t in s["teams"] if t["verdict"] == "DELIVERED")
        parts.append(f"{done}/{len(s['teams'])} teams delivered")
    if s["activeAgents"]:
        parts.append(f"{len(s['activeAgents'])} agent(s) working: "
                     + ", ".join(f"{a['item']} ({a['tool'] or 'thinking'})" for a in s["activeAgents"][:4]))
    if s["escalations"]:
        parts.append(f"{len(s['escalations'])} escalation(s)")
    ceiling = s["spend"].get("ceilingUsd")
    parts.append(f"spend ${s['spend']['usd']:.2f}" + (f" of ${ceiling}" if ceiling else ""))
    if s.get("failure"):
        f = s["failure"]
        cause = (f["failedTasks"][0]["reason"] if f.get("failedTasks") else f.get("reason")) or "no reason recorded"
        parts.append(f"{f['status'].lower()}: {cause.splitlines()[0][:200]}")
    if s.get("retrospective"):
        parts.append(f"retrospective recorded {s['retrospective']['recorded']} learning(s)")
    return " · ".join(parts)


_ASK_SYSTEM = """You answer questions about a running AI software-construction team (a swarm of coding
agents organized as teams, possibly teams of teams) from a live state snapshot of its shared board. Be
direct and specific: name items, teams and agents; say what is done, in progress, stuck and why; quote
numbers from the snapshot. Say plainly when the snapshot does not contain something. Do not invent
progress. Keep it short unless asked for detail. When the run failed or was stopped, "failure" holds the
cause the orchestrator recorded: lead with it in plain words, say what to change, and say the run has
ended (a fix needs a new run). Humans are observers: never ask them to approve anything; if they want a
change to a running team, tell them to say it in the message box."""


def ask(run: str, question: str, *, blackboard_dir: str | None = None, client=None, snap: dict | None = None) -> dict:
    """Answer a plain-language question about the run's current state. ``unavailable`` marks a console with no
    Claude credential: nothing was called, and the board is not read for an answer that cannot be made."""
    from common import backend_auth
    try:
        client = client or backend_auth.claude_client()
    except backend_auth.MissingClaudeCredential as e:
        # The SDK's own error for this was a TypeError naming none of the settings that fix it.
        return {"ok": False, "answer": "", "error": str(e), "unavailable": True}
    snap = snap or snapshot(run, blackboard_dir=blackboard_dir)
    trace = _trace()
    named = [it["id"] for it in snap["items"] if it["id"] and str(it["id"]).lower() in question.lower()][:3]
    timelines = {iid: [{"kind": e["kind"], "by": e["author"], "summary": e["summary"]}
                       for e in trace.item_timeline(run, iid)[-25:]] for iid in named}
    response = client.beta.messages.create(
        model=MODEL, max_tokens=4000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "low"}, system=_ASK_SYSTEM,
        messages=[{"role": "user", "content":
                   f"State snapshot:\n{json.dumps(snap, default=str)}\n\n"
                   + (f"Item timelines:\n{json.dumps(timelines, default=str)}\n\n" if timelines else "")
                   + f"<question>\n{question}\n</question>"}])
    from common import usage
    usage.anthropic_response(response, MODEL, run)
    if response.stop_reason == "refusal":
        return {"ok": False, "answer": "", "error": "question declined", "summary": snap["summary"]}
    answer = "".join(b.text for b in response.content if b.type == "text").strip()
    return {"ok": True, "answer": answer, "summary": snap["summary"]}

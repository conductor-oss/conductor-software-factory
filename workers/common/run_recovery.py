"""Rule one: a run never fails. The workers resume a failed run themselves.

A harness step is retried by the engine for hours (its task definition: 40 retries, backoff capped at five minutes),
long enough for a fix to land and the workers to reload. A run that still ended FAILED is resumed here, from the step
that failed (Conductor's retry keeps everything that finished), as soon as a worker generation with newer code is up,
and at most every ``SPACING_S`` otherwise. Run R120 failed two seconds after its dispatch hit a half-edited module
and stayed failed with the fix already loaded, until someone pressed Retry.

A run that outgrew Conductor's payload limit is not resumed (it would fail again after one round): it is continued as a
new run on its branch (``continue_as_new``). A child run is left to its parent. Stopped runs (TERMINATED) are never touched: a person or an agent ended them on purpose. A run is resumed at most
``MAX_RECOVERIES`` times; each is recorded on the run's board and told to the run's team.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from urllib.parse import quote

from common.worker_domain import BUILD_TYPES

log = logging.getLogger("coding-harness.workers.recovery")

RUN_TYPES = (*BUILD_TYPES, "qa", "ship_run", "product", "deploy")
KIND = "run_recovered"
MAX_RECOVERIES = 8
SPACING_S = 20 * 60          # between two resumptions of one run under the same code
LOOK_BACK_S = 2 * 86400      # failures older than this are history, not runs to resume
PERIOD_S = 120               # how often the workers look (a polling interval, never a deadline)


def _api(method: str, path: str, body=None):
    from common import conductor_config
    return conductor_config.api(method, path, body)


def failed_runs(now: float) -> list[dict]:
    query = quote(f"workflowType IN ({','.join(RUN_TYPES)}) AND status IN (FAILED)")
    rows = (_api("GET", f"/workflow/search?start=0&size=50&sort=endTime:DESC&freeText=*&query={query}") or {})
    out = []
    for row in (rows.get("results") or []) if isinstance(rows, dict) else []:
        # A child run (an item of a run, a CI follow-up) is resumed through its parent, whose retry resumes it
        # (``resumeSubworkflowTasks``); resuming it on its own as well would run it twice.
        if str(row.get("parentWorkflowId") or "").strip():
            continue
        # A run is recovered by the workers of its own domain (its checkout is on their machine), never raced by
        # every fleet on the server (common/worker_domain.py).
        from common import worker_domain
        if not worker_domain.owns(row):
            continue
        ended = _epoch(row.get("endTime") or row.get("updateTime"))
        if ended and now - ended / 1000 <= LOOK_BACK_S:
            out.append({"id": row.get("workflowId"), "type": row.get("workflowType"), "ended": ended / 1000,
                        "reason": str(row.get("reasonForIncompletion") or "")[:300],
                        "domain": worker_domain.of_run(row)})
    return out


def _epoch(v) -> int:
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


def due(run: dict, history: list[dict], generation_started: float, now: float) -> str:
    """Why this failed run is resumed now ("" when it is not): newer code is loaded than it failed under, or it has
    waited ``SPACING_S`` since its last resumption, and it has not been resumed ``MAX_RECOVERIES`` times."""
    if len(history) >= MAX_RECOVERIES:
        return ""
    last = max((float(h.get("ts") or 0) for h in history), default=0.0)
    if generation_started > run["ended"] and generation_started > last:
        return "the workers now run newer code than it failed under"
    if now - max(last, run["ended"]) >= SPACING_S:
        return f"{SPACING_S // 60} minutes have passed since it failed"
    return ""


# A run whose loop outgrew Conductor's payload limit fails again at the end of every round it is resumed into: it keeps
# the definition it started with, and its loop's output holds every round so far. Run R065 failed at round 14
# (11.0 MB of 10.5), was resumed, ran round 15 and failed again (11.2 MB). Such a run is continued as a NEW run on its
# branch, which gets the current definition (its round loop keeps the last rounds only: `keepLastN`).
PAYLOAD_LIMIT = ("payload size", "permissible limit")
# What a step says when the server moved its input to external storage (common/results.py ``externalized_input``).
# Defined here, where it is read: the console calls ``payload_failure`` for its Retry, on a virtualenv with no Conductor
# SDK, and results.py imports the SDK. Read from results.py, every Retry of a failed run from the board raised
# ModuleNotFoundError (run R163's could not be resumed from the console, 2026-12-13).
EXTERNALIZED_INPUT = "task input exceeds the payload size Conductor keeps inline"


def payload_failure(reason: str) -> bool:
    text = str(reason or "").lower()
    return all(p in text for p in PAYLOAD_LIMIT) or EXTERNALIZED_INPUT.lower() in text


def continue_as_new(run_id: str) -> str:
    """Start a run that continues ``run_id`` on its branch (as the console's continuation does): a checkout of the
    branch, ``continueFrom`` the failed run, its own input otherwise, and as ceiling what is left of the money approved
    for the failed run. Returns the new run's id."""
    from common import blackboard as bb, budget_gate, git, permissions
    earlier = [f.get("data") or {} for f in bb.read_facts(run_id, kind=KIND)]
    done = next((h.get("continued") for h in earlier if h.get("continued")), "")
    if done:
        return str(done)  # continued once already, from the console or by the workers: that run carries on
    wf = _api("GET", f"/workflow/{run_id}?includeTasks=true") or {}
    inp = dict(wf.get("input") or {})
    setup = next((t for t in wf.get("tasks") or [] if t.get("referenceTaskName") == "setup"), {})
    handoff = (wf.get("output") or {}).get("sourceHandoff")
    if not (isinstance(handoff, dict) and handoff.get("branch")):
        handoff = {"branch": (setup.get("outputData") or {}).get("branch"), "sourceRepoPath": inp.get("repoPath")}
    branch, repo = str(handoff.get("branch") or ""), git.live_checkout(str(handoff.get("sourceRepoPath") or ""))
    if not branch or not repo:
        raise ValueError(f"run {run_id} has no branch to continue from")
    # A run that failed never handed its branch back (swarm_finish does, at the end): it lives only in the run's own
    # clone, and run R065's continuation found no branch in the repository. Bring it back the way finish does.
    work = str((setup.get("outputData") or {}).get("workdir") or "")
    if work and os.path.isdir(work):
        git.git(repo, "fetch", "--quiet", work, f"+{branch}:{branch}")
    inp["repoPath"] = git.continuation_checkout(repo, branch)
    inp["continueFrom"] = run_id
    approved = permissions.ceiling(run_id, inp.get("ceilingUsd"))
    if approved > 0:
        spent = float(budget_gate.read_spend(run_id).get("usd") or 0)
        inp["ceilingUsd"] = str(round(max(approved - spent, 1.0), 2))
    from common import worker_domain
    new = _api("POST", "/workflow", worker_domain.start_body(
        {"name": wf.get("workflowName") or wf.get("workflowType"), "input": inp, "correlationId": f"continue:{run_id}"},
        worker_domain.of_run(wf)))
    if not isinstance(new, str) or not new.strip():
        raise ValueError(f"Conductor did not start the continuation: {new}")
    bb.post_fact(run_id, "harness", KIND, {"ts": time.time(), "continued": new.strip(),
                                          "failure": str(wf.get("reasonForIncompletion") or "")[:300]})
    return new.strip()


def recover_once(generation_started: float, now: float | None = None) -> list[str]:
    """Resume every failed run that is due; the ids resumed."""
    from common import blackboard as bb, team_board
    now = time.time() if now is None else now
    resumed = []
    for run in failed_runs(now):
        history = [f.get("data") or {} for f in bb.read_facts(run["id"], kind=KIND)]
        if payload_failure(run["reason"]):
            if any(h.get("continued") for h in history):
                continue  # continued once already: the new run carries on
            try:
                new = continue_as_new(run["id"])
            except Exception as e:  # noqa: BLE001 - tried again at the next look
                log.warning("could not continue failed run %s: %s", run["id"], e)
                continue
            team_board.post_lesson(run["id"], "harness",
                                   f"The run outgrew Conductor's payload limit ({run['reason'][:160]}); resuming it would "
                                   f"fail again after one round, so the harness continued it on its branch as run {new}.")
            log.warning("continued failed run %s as %s: its loop outgrew the payload limit", run["id"], new)
            resumed.append(new)
            continue
        why = due(run, history, generation_started, now)
        if not why:
            continue
        try:
            _api("POST", f"/workflow/{run['id']}/retry?resumeSubworkflowTasks=true")
        except Exception as e:  # noqa: BLE001 - tried again at the next look
            log.warning("could not resume failed run %s: %s", run["id"], e)
            continue
        attempt = len(history) + 1
        bb.post_fact(run["id"], "harness", KIND, {"ts": now, "attempt": attempt, "why": why, "failure": run["reason"]})
        team_board.post_lesson(run["id"], "harness",
                               f"The run failed ({run['reason'][:200]}) and the harness resumed it from the step that "
                               f"failed, attempt {attempt} of {MAX_RECOVERIES}: {why}.")
        log.warning("resumed failed run %s (attempt %d): %s", run["id"], attempt, why)
        resumed.append(run["id"])
    return resumed


def settled(row: dict) -> bool:
    """Whether a finished run is over for good: anything but FAILED; a FAILED run once the workers continued it as a
    new run or ran out of resumptions. A FAILED run they may still resume is not over."""
    if str(row.get("status") or "") != "FAILED":
        return True
    from common import blackboard as bb
    history = [f.get("data") or {} for f in bb.read_facts(str(row.get("workflowId") or ""), kind=KIND)]
    return any(h.get("continued") for h in history) or len(history) >= MAX_RECOVERIES


def start(generation_started: float, *, periodic=None) -> threading.Thread:
    """Look for failed runs now and every ``PERIOD_S``, for as long as this generation lives; ``periodic`` (the
    retrospective catch-up) is called at each look too."""
    def loop() -> None:
        while True:
            try:
                recover_once(generation_started)
            except Exception as e:  # noqa: BLE001 - the next look tries again
                log.warning("run recovery skipped this time: %s", e)
            if periodic is not None:
                try:
                    periodic()
                except Exception as e:  # noqa: BLE001 - the next look tries again
                    log.warning("retrospective catch-up skipped this time: %s", e)
            time.sleep(PERIOD_S)
    thread = threading.Thread(target=loop, name="run-recovery", daemon=True)
    if os.environ.get("RUN_RECOVERY", "1") != "0":
        thread.start()
    return thread

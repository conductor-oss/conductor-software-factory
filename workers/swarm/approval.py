"""The round's permission requests (docs/PERMISSIONS.md): decided by the run's history, the repository's
standing grants and the policy where they can be; otherwise the run waits for an approver, a person or
another agent, deciding through the console API. Agents never keep retrying what they are refused."""
from __future__ import annotations

import os
import time

from conductor.client.worker.worker_task import worker_task

from common import permissions
from common.results import fail, ok

POLL_S = 5


def _structured(evaluation) -> dict:
    s = (evaluation or {}).get("structured") if isinstance(evaluation, dict) else None
    if isinstance(s, str):
        import json
        try:
            s = json.loads(s)
        except ValueError:
            s = None
    return s if isinstance(s, dict) else {}


def repo_key(target: dict | None, repo_path: str) -> str:
    slug = str((target or {}).get("slug") or "").strip()
    if not slug:
        return os.path.abspath(repo_path or ".")
    from common import links
    return links.repository_key(target.get("provider") or "github", target.get("host") or "github.com", slug)


@worker_task(task_definition_name="swarm_permissions")
def swarm_permissions(task):
    """Submit the round review's permission requests and wait until every one is decided."""
    i = task.input_data or {}
    run, rnd = str(i.get("runId") or ""), int(i.get("round") or 0)
    # A delivered run needs nothing more, nor does one that ends this round (out of budget with nobody asked, or
    # nothing left to do). A run out of budget with work left comes here with ``askBudget`` and waits for money.
    if any(str(i.get(k)).strip().lower() == "true" for k in ("delivered", "stop")):
        # What the lead's policy or this host settles is settled here too: returning first left a decision about the
        # lead's own checks pending on a delivered run (proof run R289, 2026-12-04).
        settled = permissions.settle_lead(run) + permissions.settle_tools(run) if run else []
        return ok(task, {"decided": settled, "pending": [], "waitedSeconds": 0, **permissions.grants(run)},
                  ["[swarm_permissions] the run is ending: nothing to ask"
                   + (f"; {len(settled)} request(s) the policy settles, settled" if settled else "")])
    from common.progress import ProgressReporter
    reporter = ProgressReporter(task, heartbeat_s=15.0).start()
    try:
        asked = _structured(i.get("evaluation")).get("permissions") or []
        submitted = permissions.submit(run, rnd, asked, workdir=str(i.get("workdir") or "."),
                                       repo_key=repo_key(i.get("target"), str(i.get("repoPath") or "")))
        wait_s = float(i.get("waitMinutes") or 0) * 60
        started = time.monotonic()
        waiting = permissions.pending(run)
        permissions.settle_tools(run)
        permissions.settle_lead(run)        # what is the lead architect's to rule on never waits for an approver
        waiting = permissions.pending(run)
        while waiting and not reporter.ended() and (not wait_s or time.monotonic() - started < wait_s):
            reporter.update({"progress": f"waiting for approval: {len(waiting)} request(s): " + "; ".join(
                f"{r['kind']} {r['target']}" + (" (install it, or grant to have the harness install it)"
                                                if r["kind"] == "tool" else "") for r in waiting[:4]), "pending": waiting})
            time.sleep(POLL_S)
            permissions.settle_tools(run)   # someone installed a missing tool: the run carries on
            permissions.settle_lead(run)
            waiting = permissions.pending(run)
        permissions.install_granted(run)    # "install it for me": installed here, on the run's worker
        granted = permissions.grants(run)
        # The run spent its ceiling (swarm_round asked for more): it goes on only if an approver added money.
        # Denied, or the wait ran out, and this is the last round (the loop reads ``stop``).
        budget_id = str(i.get("askBudget") or "").strip()
        budget = (permissions.decisions(run).get(budget_id) or {}) if budget_id else {}
        stop = bool(budget_id) and budget.get("decision") != "grant"
        return ok(task, {"decided": submitted["decided"], "pending": waiting, "stop": stop,
                         **({"budget": budget or {"decision": "none", "note": "nobody answered"}} if budget_id else {}),
                         "waitedSeconds": round(time.monotonic() - started), **granted},
                  [f"[swarm_permissions] round {rnd}: {len(asked)} asked, {len(submitted['decided'])} decided by "
                   f"policy, {len(waiting)} still pending"
                   + (f"; budget {'+$' + str(budget.get('addUsd')) if not stop else 'not added: the run hands over'}"
                      if budget_id else "")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_permissions", e)
    finally:
        reporter.stop()


def ask_and_wait(run: str, request: dict, *, workdir: str, repo: str, by: str, reporter, progress: str,
                 wait_s: float = 0.0, started: float | None = None) -> dict:
    """Submit one request and wait until an approver decides it: its decision, or {} when the wait ended
    without one (the run was stopped, or ``wait_s`` ran out). Used by the host check (a toolchain a platform
    needs) and by a QA run (a load tool its plan names)."""
    permissions.submit(run, 0, [request], workdir=workdir, repo_key=repo, by=by)
    rid = permissions.request_id(request["kind"], request["target"])
    started = time.monotonic() if started is None else started
    while permissions.pending(run) and rid not in permissions.decisions(run) and not reporter.ended() and (
            not wait_s or time.monotonic() - started < wait_s):
        reporter.update({"progress": progress})
        time.sleep(POLL_S)
        permissions.settle_tools(run)
    permissions.install_granted(run)
    return permissions.decisions(run).get(rid) or {}


@worker_task(task_definition_name="swarm_host_check")
def swarm_host_check(task):
    """Right after planning: record the run's platform packs (the lead's declaration plus what the tree shows,
    common/stacks.py) and check this host has their tools. A missing toolchain (no Xcode for an iOS app) is not
    found half an hour into the build: the run asks an approver to install it and waits, then checks again."""
    from common import stacks
    i = task.input_data or {}
    run, work = str(i.get("runId") or ""), str(i.get("workdir") or ".")
    from common.progress import ProgressReporter
    reporter = ProgressReporter(task, heartbeat_s=15.0).start()
    try:
        declared = [str(x) for x in (_list_of(i.get("planStacks")) + _list_of(i.get("kickoffStacks")))]
        packs = stacks.record(work, declared)
        required = [pack for pack in packs if pack != "docker" or pack in declared]
        missing = stacks.missing_tools(required, work=work)
        started, asked = time.monotonic(), 0
        wait_s = float(i.get("waitMinutes") or 0) * 60
        if missing and run:
            # Ask once, then look at the host itself until its tools work. A grant says "set up": it is the tools
            # working that ends the wait, with or without one. This step used to ask again after a grant that left a
            # tool missing; the request was already decided, so the ask returned at once, and the step looked 872,082
            # times in 519 s (a worker process at 52% CPU, 15,000 database transactions a second) until Go was
            # installed (run R049).
            request = stacks.setup_request(missing)
            permissions.submit(run, 0, [request], workdir=work, by="harness:host-check",
                               repo_key=repo_key(i.get("target"), str(i.get("repoPath") or "")))
            rid = permissions.request_id(request["kind"], request["target"])
            asked = 1
            while missing and not reporter.ended() and not (wait_s and time.monotonic() - started >= wait_s):
                decision = permissions.decisions(run).get(rid) or {}
                if decision and decision.get("decision") != "grant":
                    break  # denied: build without them; the board says what is missing
                reporter.update({"progress": ("granted, but this host still lacks: " if decision else
                                              "waiting for the host to be set up: ") + "; ".join(missing)})
                time.sleep(POLL_S)
                missing = stacks.missing_tools(required, work=work)
            if not missing:  # set up with no answer given: nobody is left to be asked
                permissions.answer(run, rid, by="harness:host-check", note="this host has every tool they need now")
        if missing and run:
            from common import team_board
            team_board.post_lesson(run, "harness", "THIS HOST LACKS: " + "; ".join(missing) + ". Do not try to install "
                                   "them; build what you can and say which checks cannot run here.", confidence="high")
        return ok(task, {"stacks": packs, "missing": missing, "asked": asked,
                         "waitedSeconds": round(time.monotonic() - started)},
                  [f"[swarm_host_check] stacks {', '.join(packs) or 'none'}; "
                   + (f"MISSING: {'; '.join(missing)}" if missing else "the host has every tool they need")])
    except Exception as e:  # noqa: BLE001
        return fail(task, "swarm_host_check", e)
    finally:
        reporter.stop()


def _list_of(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            import json as _json
            got = _json.loads(value)
            return got if isinstance(got, list) else []
        except ValueError:
            return []
    return []

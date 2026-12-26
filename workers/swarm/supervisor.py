"""The supervisor's check (``supervisor`` workflow, docs/SUPERVISOR.md): gather every run in flight, let the chosen model
judge them, then nudge and tell people. The logic is in ``common/supervisor.py``; these are its two steps."""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import time
from urllib.parse import quote

from conductor.client.worker.worker_task import worker_task

from common import actors, blackboard as bb, conductor_config, permissions, supervisor as sv, team_board, worker_domain
from common.results import fail, ok

log = logging.getLogger("coding-harness.workers.supervisor")
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _swarm_state():
    """The console's snapshot of a run (console/swarm_state.py): Conductor and the board only."""
    for path in (_REPO, os.path.join(_REPO, "console")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import swarm_state
    return swarm_state


def _snapshot(state, run: str) -> tuple[dict, dict]:
    """The run as its page shows it: the board's snapshot with every session of the run and its item sub-runs, from
    Conductor. The board's activity alone counts an agent as working only within two minutes of a tool call, and run
    face0016's sessions took three to five minutes a command: the supervisor called it blocked, "no agent working",
    while two sessions worked (2026-12-03)."""
    from console import app
    import live as live_mod
    status, wf = app._conductor("GET", f"/workflow/{run}?includeTasks=true")
    wf = wf if status == 200 and isinstance(wf, dict) else {}

    def fetch(wid):
        st, body = app._conductor("GET", f"/workflow/{wid}?includeTasks=true")
        return body if st == 200 and isinstance(body, dict) else None
    live = live_mod.collect({**wf, "workflowId": run}, fetch) if wf else {}
    snap = state.snapshot(run, wf=wf or None, live=live or None)
    snap["measurement"] = state.measuring(wf)
    return snap, live


def _title(row: dict) -> str:
    """The run's title as the console shows it: the one kept on the board (its line's title with its kind and number,
    console/titles.py), made now if it has none. Asked through the run list, a worker's first check got the request's
    first line instead, because the list answers with that while the title is being made."""
    try:
        from console import app
        made = app._title_one(str(row.get("workflowId") or ""), str(row.get("workflowType") or row.get("workflowName") or ""))
        return str(made or app._run_row(row).get("title") or "")
    except Exception:  # noqa: BLE001 - a run without a readable title is named by its id
        return ""


def _search(query: str) -> list[dict]:
    return (conductor_config.api("GET", f"/workflow/search?size=1000&query={quote(query)}") or {}).get("results") or []


def in_flight() -> list[dict]:
    """Every top-level run in flight, of every workflow this repository defines (a new one is watched without a
    change here), except the supervisor's own and a run's housekeeping."""
    kinds = [k for k in worker_domain.workflow_types() if k not in sv.NOT_WATCHED]
    rows = _search(f"workflowType IN ({','.join(kinds)}) AND status IN (RUNNING,PAUSED)")
    return [r for r in rows if not r.get("parentWorkflowId")]


def _another_check_running(me: str) -> bool:
    return any(r.get("workflowId") != me for r in _search(f"workflowType IN ({sv.WORKFLOW}) AND status IN (RUNNING)"))


def _scratch() -> str:
    """The agent's folder: it reads nothing from disk, but every agent session works in one."""
    from common import git
    path = os.path.join(tempfile.gettempdir(), "conductor-supervisor")
    os.makedirs(path, exist_ok=True)
    git.ensure_repo(path)
    return path


def gather(me: str, force: bool, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    cfg = sv.config()
    if not (cfg["enabled"] or force):
        return {"skip": "yes", "callModel": "no", "reason": "the supervisor is off"}
    if _another_check_running(me):
        return {"skip": "yes", "callModel": "no", "reason": "the previous check is still going"}
    state = _swarm_state()
    rows = in_flight()
    digests = []
    for row in rows:
        rid = str(row.get("workflowId") or "")
        try:
            snap, live = _snapshot(state, rid)
        except Exception as e:  # noqa: BLE001 - one unreadable run does not stop the check of the others
            snap, live = {"status": row.get("status"), "summary": f"could not be read: {e}"}, {}
        digests.append(sv.digest(snap, {**row, "title": _title(row)}, now, live=live))
    checks = bb.read_facts(sv.RUN, kind=sv.CHECK_KIND)
    ids = [d["run"] for d in digests]
    prior = sv.history(checks, ids)
    return {"skip": "no", "callModel": "yes" if digests else "no", "runs": digests,
            "model": cfg["model"], "maxBudgetUsd": cfg["maxBudgetUsd"],
            "worktreePath": _scratch(), "schema": sv.SCHEMA,
            "promptContext": {
                "persona": cfg["persona"] or "(none: use your judgement)",
                "everyMinutes": str(cfg["everyMinutes"]),
                "now": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now)),
                "runs": json.dumps(digests, indent=1),
                "history": json.dumps(prior, indent=1)}}


def _ended_since(checks: list[dict], live: set[str]) -> list[dict]:
    """Runs the last check saw in flight that are not any more: their outcome is news."""
    last = (checks[-1].get("data") or {}) if checks else {}
    out = []
    for r in last.get("runs") or []:
        rid = str(r.get("run") or "")
        if rid and rid not in live:
            wf = conductor_config.api("GET", f"/workflow/{rid}?includeTasks=false") or {}
            if str(wf.get("status") or "") in sv.TERMINAL:
                out.append({"run": rid, "title": r.get("title") or "", "status": wf.get("status"),
                            "verdict": str((wf.get("output") or {}).get("verdict") or "")})
    return out


def act(gathered: dict, agent_output, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    if str(gathered.get("skip") or "") == "yes":
        return {"summary": {"skipped": gathered.get("reason") or "skipped"}, "notify": "no"}
    cfg = sv.config()
    runs = {d["run"]: d for d in gathered.get("runs") or []}
    titles = {rid: d.get("title") or rid[:8] for rid, d in runs.items()}
    checks = bb.read_facts(sv.RUN, kind=sv.CHECK_KIND)
    prior = sv.history(checks, list(runs))
    answer = sv.parse(agent_output) if runs else {"runs": []}
    sent = sv.nudges(answer, runs, prior, now)
    for n in sent:
        team_board.post_directive(n["run"], sv.AUTHOR, "team", n["text"], authority="agent", sticky=False,
                                  urgency="advisory")
    recent_stops = [x for c in checks for x in ((c.get("data") or {}).get("stopped") or [])]
    stopped = sv.stops(answer, runs, recent_stops, now)
    for x in stopped:
        # A blocking directive ends the item's running session at its next tool call and reopens the item with these
        # words: an agent's decision, the supervisor's, not a deadline (common/feedback.py).
        team_board.post_directive(x["run"], sv.AUTHOR, x["item"],
                                  f"STOPPED BY THE SUPERVISOR: {x['why']} Instead: {x['instead']}",
                                  authority="agent", sticky=False, urgency="blocking")
        x["ts"] = now
    told = {str(i) for c in checks for i in ((c.get("data") or {}).get("permissionsTold") or [])}
    waiting = {rid: [p for p in permissions.pending(rid) if str(p.get("id")) not in told] for rid in runs}
    waiting = {rid: reqs for rid, reqs in waiting.items() if reqs}
    ended = _ended_since(checks, set(runs))
    items = [{"run": x["run"], "title": titles.get(x["run"]) or x["run"][:8],
              "text": f"Stopped {x['item']}: {x['why'][:300]}"} for x in stopped] \
        + sv.notable(answer, sent, ended, waiting, prior, titles)
    lines = [(f"{it['title']}: " if it.get("run") else "") + it["text"] for it in items]
    verdicts = {str(r.get("run")): r for r in answer.get("runs") or []}
    nudged = {n["run"]: n["text"] for n in sent}
    record = {"ts": now, "model": cfg["model"],
              "costUsd": float((agent_output or {}).get("costUsd") or 0) if isinstance(agent_output, dict) else 0.0,
              "runs": [{**{k: d.get(k) for k in ("run", "workflow", "title", "done", "total", "spendUsd")},
                        "verdict": str((verdicts.get(rid) or {}).get("verdict") or ("unjudged" if runs else "")),
                        "why": str((verdicts.get(rid) or {}).get("why") or "")[:600],
                        "nudge": nudged.get(rid, "")} for rid, d in runs.items()],
              "notable": lines, "stopped": stopped,
              "permissionsTold": [str(p.get("id")) for reqs in waiting.values() for p in reqs]}
    notices = plan_notices(runs, ended, verdicts, nudged, stopped, waiting, items, now)
    bb.post_fact(sv.RUN, sv.AUTHOR, sv.CHECK_KIND, record)
    summary = {"runs": len(runs), "nudged": len(sent), "stopped": len(stopped), "notable": len(lines)}
    return {**summary, "summary": summary, **notices}


def plan_notices(runs, ended, verdicts, nudged, stopped, waiting, items, now):
    tasks, inputs, notices = [], {}, {}
    for rid, row in {**runs, **{entry['run']: entry for entry in ended}}.items():
        owner = actors.launch_record(rid).get("author") or ""
        if not owner.startswith("human:"):
            continue
        prefs = sv.preferences(owner)
        if not (prefs["imessage"] or prefs["slack"]):
            continue
        every = prefs["digestEveryMinutes"]
        due = bool(rid in runs and every and now - sv.delivery_stamp(owner, rid, "digest") >= every * 60)
        if not due and not any(entry["run"] == rid for entry in items):
            continue
        details = [str(row.get("status") or "In progress")]
        if rid in runs:
            details.append(f"{row.get('done', 0)} of {row.get('total', 0)} items done; ${row.get('spendUsd', 0)} spent.")
        elif row.get("verdict"):
            details.append(str(row["verdict"])[:120])
        verdict = (verdicts.get(rid) or {}).get("verdict")
        if verdict in ("on_track", "stuck", "off_plan", "blocked", "slow"):
            details.append(verdict.replace("_", " "))
        if rid in nudged:
            details.append("The supervisor nudged the team.")
        if any(entry["run"] == rid for entry in stopped):
            details.append("The supervisor stopped a session.")
        if rid in waiting:
            details.append(f"{len(waiting[rid])} permission request(s) need a decision.")
        ref = f"notice_{len(tasks)}"
        notices[ref] = {"run": rid, "title": row.get("title") or rid[:8], "facts": " ".join(details), "digest": due}
        # A model rewrites the facts only for a person who gave writing preferences: for anyone else it was a call per
        # notice to say the same facts again, and the facts are what is sent when it gives nothing (send_notices).
        if not str(prefs.get("instructions") or "").strip():
            continue
        tasks.append({"name": "write_notification", "taskReferenceName": ref, "type": "LLM_CHAT_COMPLETE", "optional": True})
        inputs[ref] = {"llmProvider": os.getenv("SUPERVISOR_NOTIFY_PROVIDER") or "anthropic",
                       "model": os.getenv("SUPERVISOR_NOTIFY_MODEL") or "claude-haiku-5-5", "maxTokens": 2048,
                       "messages": [{"role": "system", "message": "Write a short private update for the person who started this run. Report only the supplied facts. Do not supervise, issue instructions to agents, or include a heading. Their writing preferences: " + prefs["instructions"]},
                                    {"role": "user", "message": notices[ref]["facts"]}]}
    return {"notify": "yes" if notices else "no", "tasks": tasks, "inputs": inputs, "notices": notices}


def send_notices(notices, drafts, check, *, deliver=sv.deliver):
    sent = failed = fallback = 0
    for ref, notice in notices.items():
        rid = notice["run"]
        owner = actors.launch_record(rid).get("author") or ""
        if not owner.startswith("human:") or sv.delivery_stamp(owner, rid, check):
            continue
        prefs = sv.preferences(owner)
        draft = (drafts.get(ref) or {}).get("result")
        if not isinstance(draft, str) or not draft.strip():
            draft = notice["facts"]
            fallback += 1
        result = deliver(prefs, f"{notice['title']}\n{draft.strip()[:1500]}", by=owner, run=rid,
                         why="digest" if notice["digest"] else "notable")
        sent += sum(bool(row['ok']) for row in result)
        failed += sum(not row['ok'] for row in result)
        if any(row['ok'] for row in result):
            sv.delivery_stamp(owner, rid, check, timestamp=time.time())
            if notice["digest"]:
                sv.delivery_stamp(owner, rid, "digest", timestamp=time.time())
    return {"sent": sent, "failed": failed, "usedFactsWithoutModel": fallback}


@worker_task(task_definition_name="supervisor_deliver")
def supervisor_deliver(task):
    data = task.input_data or {}
    try:
        out = send_notices(data["notices"], data.get("drafts") or {}, str(task.workflow_instance_id))
        return ok(task, out, [f"[supervisor_deliver] {out}"])
    except Exception as error:
        return fail(task, "supervisor_deliver", error)


@worker_task(task_definition_name="supervisor_gather")
def supervisor_gather(task):
    """Every run in flight, summed up for the supervisor's model, with what earlier checks saw of each."""
    i = task.input_data or {}
    try:
        force = str(i.get("force") or "").strip().lower() in ("true", "yes", "1")
        out = gather(str(task.workflow_instance_id or ""), force)
        return ok(task, out, [f"[supervisor_gather] skip={out['skip']} runs={len(out.get('runs') or [])} "
                              f"{out.get('reason') or ''}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "supervisor_gather", e)


@worker_task(task_definition_name="supervisor_act")
def supervisor_act(task):
    """Nudge the runs the model said need it, tell people what is notable (and the digest when due), record the check."""
    i = task.input_data or {}
    try:
        out = act(i.get("gathered") or {}, i.get("judged"))
        return ok(task, out, [f"[supervisor_act] runs={out.get('runs', 0)} notifications={len(out.get('notices', {}))}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "supervisor_act", e)

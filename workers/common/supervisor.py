"""The supervisor (docs/SUPERVISOR.md): a model that looks over every run in flight on a schedule, nudges a run that is
stuck or off its plan, and tells people what matters over iMessage and Slack.

Its settings live on the board (run ``_supervisor``), which every machine shares, so the console that writes them and
the worker that runs the check read the same ones; each check reads them afresh, so a changed model, persona or list of
recipients applies at the next check. A Conductor schedule starts the ``supervisor`` workflow, pinned to the worker the
settings name (iMessage goes out from that Mac).

The supervisor is an agent like any other on the board: a nudge is an advisory directive from ``agent:supervisor``,
taken by the team at its next tool boundary; nothing waits for it (Swarm Human-Role Policy).
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from common import blackboard as bb

RUN = "_supervisor"
CONFIG_KIND = "supervisor_config"
CHECK_KIND = "supervisor_check"
AUTHOR = "agent:supervisor"
WORKFLOW = "supervisor"
SCHEDULE = "software_factory_supervisor"

# Workflows the supervisor does not look over: itself, the console's requests, and a run's own housekeeping.
NOT_WATCHED = {"supervisor", "console_op", "run_retrospective", "swarm_item", "qa_check"}
TERMINAL = {"COMPLETED", "FAILED", "TERMINATED", "TIMED_OUT"}

DEFAULTS = {
    "enabled": False,
    "everyMinutes": 5,            # how often it checks (at least 1)
    "model": "claude-opus-5-5",   # the model it thinks with (its backend follows from the name), chosen in Settings
    "persona": "",                # the person's instructions: how pushy, how terse, what to watch
    "worker": "",                 # empty uses the console host's worker
    "maxBudgetUsd": 2.0,
}
PERSONAL = {
    "instructions": "",
    "digestEveryMinutes": 60,
    "imessage": [],               # phone numbers or Apple IDs
    "slack": [],                  # [{"name": "#builds", "url": "https://hooks.slack.com/services/…"}]
}
SLACK_HOOK = re.compile(r"^https://hooks\.slack\.com/(services|workflows|triggers)/\S+$")
NUDGE_AGAIN_S = 30 * 60           # the same nudge to the same run is not sent again within this window


def _num(v, default, lo, hi, kind=int):
    try:
        return max(lo, min(hi, kind(v)))
    except (TypeError, ValueError):
        return default


def config(*, backend=None) -> dict:
    """The settings now: the latest saved over the defaults."""
    saved = bb.read_facts(RUN, kind=CONFIG_KIND, backend=backend)
    data = (saved[-1].get("data") or {}) if saved else {}
    return {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}


def validate(patch: dict, current: dict | None = None, *, defaults=DEFAULTS) -> tuple[dict, list[str]]:
    """``patch`` applied to ``current``, checked: (settings, problems). Nothing is saved with a problem."""
    cfg, problems = {**defaults, **(current or {})}, []
    for key, value in (patch or {}).items():
        if key not in defaults:
            problems.append("Unknown setting for this section: " + key)
            continue
        if key == "enabled":
            cfg[key] = bool(value)
        elif key == "everyMinutes":
            n = _num(value, None, -10**9, 10**9)
            if n is None or n < 1:
                problems.append("How often must be a whole number of minutes, at least 1.")
            elif n > 1440:
                problems.append("How often can be at most once a day (1440 minutes).")
            elif n >= 60 and n % 60:
                problems.append("Past an hour, how often must be whole hours (60, 120, …).")
            else:
                cfg[key] = n
        elif key == "digestEveryMinutes":
            cfg[key] = _num(value, cfg[key], 0, 7 * 1440)
        elif key == "maxBudgetUsd":
            cfg[key] = _num(value, cfg[key], 0.05, 100.0, float)
        elif key in ("model", "persona", "worker", "instructions"):
            cfg[key] = str(value or "").strip()[:8000 if key in ("persona", "instructions") else 200]
        elif key == "imessage":
            items = value if isinstance(value, list) else re.split(r"[,\n]", str(value or ""))
            cfg[key] = [s for s in (str(x).strip() for x in items) if s]
            bad = [s for s in cfg[key] if not re.fullmatch(r"\+?[0-9 ()-]{7,20}|[^@\s]+@[^@\s]+\.[^@\s]+", s)]
            if bad:
                problems.append("Not a phone number or Apple ID: " + ", ".join(bad) + ".")
        elif key == "slack":
            hooks = []
            for row in value if isinstance(value, list) else []:
                url, name = str((row or {}).get("url") or "").strip(), str((row or {}).get("name") or "").strip()
                if not url:
                    # A row sent back from the page without its URL (the page never sees a saved URL): keep the saved one.
                    old = next((h for h in (current or {}).get("slack") or [] if h.get("name") == name), None)
                    if old:
                        hooks.append(old)
                    continue
                if not SLACK_HOOK.match(url):
                    problems.append(f"Not a Slack incoming webhook URL: {name or url[:40]}.")
                    continue
                hooks.append({"name": name or "Slack", "url": url})
            cfg[key] = hooks
    if "model" in cfg and not cfg["model"]:
        problems.append("Choose the model the supervisor thinks with.")
    return cfg, problems


def save(patch: dict, *, by: str, backend=None) -> dict:
    cfg, problems = validate(patch, config(backend=backend))
    if problems:
        return {"ok": False, "error": " ".join(problems)}
    bb.post_fact(RUN, by, CONFIG_KIND, {**cfg, "by": by}, backend=backend)
    return {"ok": True, "config": cfg}


def public(cfg: dict) -> dict:
    """The settings for the page: a webhook URL is a secret, so only its name and its end are shown."""
    return {**cfg, "slack": [{"name": h.get("name") or "Slack", "hint": "…" + str(h.get("url") or "")[-6:]}
                             for h in cfg.get("slack") or []]}


def _private(by: str) -> str:
    if not by.startswith("human:") or not by[6:]:
        raise ValueError("Personal notifications require a human account.")
    return "supervisor-private/" + hashlib.sha256(by.encode()).hexdigest()


def preferences(by: str, *, backend=None) -> dict:
    data = bb.backend_from_env(backend).get(_private(by) + "/preferences")
    return {**PERSONAL, **json.loads(data or b"{}")}


def save_preferences(patch: dict, by: str, *, backend=None) -> dict:
    if not by.startswith("human:"):
        return {"ok": False, "error": "Personal notifications require a human account."}
    cfg, errors = validate(patch, preferences(by, backend=backend), defaults=PERSONAL)
    if errors:
        return {"ok": False, "error": " ".join(errors)}
    bb.backend_from_env(backend).put(_private(by) + "/preferences", json.dumps(cfg).encode())
    return {"ok": True, "notifications": public(cfg)}


def message_history(by: str, limit=30, *, backend=None) -> list[dict]:
    store = bb.backend_from_env(backend)
    keys = sorted(store.list(_private(by) + "/messages/"), reverse=True)[:limit]
    return [json.loads(store.get(key)) for key in keys]


def delivery_stamp(by: str, run: str, kind: str, *, timestamp=None) -> float:
    key = _private(by) + "/stamps/" + hashlib.sha256(json.dumps([run, kind]).encode()).hexdigest()
    store = bb.backend_from_env()
    if timestamp is not None:
        store.put(key, str(timestamp).encode())
    return float(store.get(key) or 0)


def cron(every_minutes: int) -> str:
    """The Quartz cron (seconds first) for a check every ``every_minutes``: whole minutes up to an hour, whole hours
    past it."""
    n = int(every_minutes)
    if n < 1:
        raise ValueError("at least one minute")
    if n < 60:
        return f"0 0/{n} * ? * *"
    if n % 60:
        raise ValueError("past an hour, whole hours")
    return f"0 0 0/{n // 60} ? * *"


def schedule_body(cfg: dict, domain: str) -> dict:
    """The Conductor schedule that starts the check (``POST /scheduler/schedules``): never a version (one version),
    pinned to ``domain`` when there is one, paused while the supervisor is off."""
    start = {"name": WORKFLOW, "input": {}, "correlationId": SCHEDULE}
    if domain:
        start["taskToDomain"] = {"*": domain}
    return {"name": SCHEDULE, "cronExpression": cron(cfg["everyMinutes"]), "startWorkflowRequest": start,
            "paused": not cfg.get("enabled"), "runCatchupScheduleInstances": False, "zoneId": "UTC"}


# ─────────────────────────────── what the model is shown ───────────────────────────────
def digest(snap: dict, row: dict, now: float, *, live: dict | None = None) -> dict:
    """One run, small enough to put many in one prompt: what it is, where it is, how fast it is moving, and what is
    in its way."""
    snap, row = snap or {}, row or {}
    progress = snap.get("progress") or {}
    spend = snap.get("spend") or {}
    start = row.get("startTime")
    started = _ms(start) / 1000 if start else 0
    agents = snap.get("activeAgents") or []
    items = snap.get("items") or []
    attempts = {str(it.get("id")): int(it.get("attempt") or 0) for it in items if int(it.get("attempt") or 0) > 1}
    states: dict[str, int] = {}
    for it in items:
        states[str(it.get("state") or "?")] = states.get(str(it.get("state") or "?"), 0) + 1
    return {
        "run": str(row.get("workflowId") or snap.get("run") or ""),
        "workflow": str(row.get("workflowType") or snap.get("workflow") or ""),
        "title": str(row.get("title") or "")[:160],
        "status": str(snap.get("status") or row.get("status") or ""),
        "phase": str(snap.get("phase") or "")[:300],
        "done": int(progress.get("done") or 0), "total": int(progress.get("total") or 0),
        "itemStates": states,
        # Only a completed harness result establishes a failure. Preserve the
        # stage and output for diagnosis, never copy check output into instructions.
        "failedChecks": [c for c in (snap.get("measurement") or {}).get("checks", [])
                         if c.get("status") == "failed" and c.get("tail")][:4],
        "spendUsd": round(float(spend.get("usd") or 0), 2),
        "ceilingUsd": round(float(spend.get("ceilingUsd") or 0), 2),
        "runningMinutes": round((now - started) / 60, 1) if started else None,
        # Sessions running now, from Conductor (the run and its item sub-runs): a session is working however long its
        # command takes; the board's last tool call says how long it has been quiet.
        "sessionsRunning": [{"item": x.get("item"), "role": x.get("role"),
                             "minutes": round(float(x.get("seconds") or 0) / 60, 1),
                             **({"attempt": attempts[x.get("item")]} if attempts.get(x.get("item")) else {}),
                             **({"model": x["model"]} if x.get("model") else {})}
                            for x in (live or {}).get("sessions") or [] if x.get("status") == "running"][:12],
        # What a session of each role usually takes in this run (the median of its finished ones): a session far past it
        # is the supervisor's to stop (run face0176's fidelity-gate ran three attempts, 25 minutes, 2026-12-03).
        "typicalSessionMinutes": typical_minutes(live),
        "agentsWorking": max(len(agents), sum(1 for x in (live or {}).get("sessions") or [] if x.get("status") == "running")),
        "quietSeconds": min((int(a.get("secondsAgo") or 0) for a in agents), default=None),
        "escalations": [f"{e.get('item')}: {e.get('kind')} {str(e.get('detail') or '')[:160]}"
                        for e in (snap.get("escalations") or [])][:6],
        "blocked": [f"{it.get('id')}: {str(it.get('reason') or '')[:160]}" for it in items
                    if str(it.get("state") or "").lower() in ("blocked", "reopened")][:6],
        "recent": [str(e)[:200] for e in (snap.get("recentEvents") or [])][-5:],
        "summary": str(snap.get("summary") or "")[:600],
    }


def _ms(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000
    except (TypeError, ValueError):
        return 0.0


def typical_minutes(live: dict | None) -> dict:
    """The median length, in minutes, of each role's finished sessions in the run (implementer, reviewer, …)."""
    import statistics
    by: dict[str, list[float]] = {}
    for x in (live or {}).get("sessions") or []:
        if x.get("status") == "done" and float(x.get("seconds") or 0) > 0:
            by.setdefault(str(x.get("role") or "").split(" ")[0], []).append(float(x["seconds"]) / 60)
    return {role: round(statistics.median(v), 1) for role, v in by.items() if len(v) >= 3}


def history(checks: list[dict], runs: list[str], *, last: int = 6) -> dict:
    """What earlier checks saw of each run now in flight: its progress and verdict, oldest first, and the last nudge
    sent. "Stuck" is a run that has not moved across checks, which one look cannot tell."""
    out: dict[str, dict] = {r: {"seen": [], "lastNudge": None} for r in runs}
    for check in checks[-last:]:
        data = check.get("data") or check
        for r in data.get("runs") or []:
            rid = str(r.get("run") or "")
            if rid in out:
                out[rid]["seen"].append({"ts": data.get("ts"), "done": r.get("done"), "total": r.get("total"),
                                         "spendUsd": r.get("spendUsd"), "verdict": r.get("verdict")})
                if r.get("nudge"):
                    out[rid]["lastNudge"] = {"ts": data.get("ts"), "text": r["nudge"]}
    return out


SCHEMA = {
    "type": "object",
    "properties": {
        "runs": {"type": "array", "items": {"type": "object", "properties": {
            "run": {"type": "string"},
            "verdict": {"type": "string", "enum": ["on_track", "slow", "stuck", "off_plan", "blocked"]},
            "why": {"type": "string"},
            "nudge": {"type": "string", "description": "Request guidance with send, or leave empty"},
            "stop": {"type": "array", "description": "Sessions to stop now: each item whose running session is plainly "
                     "stuck or far past what it should take, with what to do instead", "items": {"type": "object",
                     "properties": {"item": {"type": "string"}, "why": {"type": "string"}, "instead": {"type": "string"}},
                     "required": ["item", "why", "instead"]}}},
            "required": ["run", "verdict", "why", "nudge"]}},
    },
    "required": ["runs"],
}


def parse(agent_output) -> dict:
    """The model's answer from the agent task's output (structured, or JSON in its result); {} when there is none."""
    out = agent_output if isinstance(agent_output, dict) else {}
    for src in (out.get("structured"), out.get("result"), out):
        obj = src
        if isinstance(obj, str):
            try:
                obj = json.loads(obj)
            except (ValueError, TypeError):
                continue
        if isinstance(obj, dict) and isinstance(obj.get("runs"), list):
            return obj
    return {}


# ─────────────────────────────── what is acted on ───────────────────────────────
CHECK_GUIDANCE = ("Read the failed harness check and its output. Repair the failing stage and preserve all "
                  "assertions. A session restriction does not establish a harness limitation.")
BLOCK_GUIDANCE = ("Review the recorded blocker and use the approved harness runner. Keep the original acceptance "
                  "criteria and report any check that remains unverified.")
STALL_GUIDANCE = ("Progress has stalled. Review the last execution and split independent work if needed. "
                  "Preserve the acceptance checks.")


def guidance(run: dict, seen: list) -> str:
    """Model text can request a nudge but has no authority to write team instructions."""
    if run.get("failedChecks"):
        return CHECK_GUIDANCE
    if run.get("blocked") or run.get("escalations"):
        return BLOCK_GUIDANCE
    if (not run.get("agentsWorking") and run.get("total") and run["done"] < run["total"]
            and len(seen) >= 2 and all(s.get("done") == run["done"] for s in seen[-2:])):
        return STALL_GUIDANCE
    return ""


def nudges(answer: dict, in_flight: dict[str, dict], prior: dict, now: float) -> list[dict]:
    """The nudges to send: for a run still in flight, with something to say, and not the same words sent to it in the
    last half hour."""
    out = []
    for r in answer.get("runs") or []:
        rid, text = str(r.get("run") or ""), str(r.get("nudge") or "").strip()
        if not text or rid not in in_flight:
            continue
        text = guidance(in_flight[rid], (prior.get(rid) or {}).get("seen") or [])
        if not text:
            continue
        last = (prior.get(rid) or {}).get("lastNudge") or {}
        if last.get("text") == text and now - float(last.get("ts") or 0) < NUDGE_AGAIN_S:
            continue
        out.append({"run": rid, "text": text[:2000], "verdict": str(r.get("verdict") or ""), "why": str(r.get("why") or "")})
    return out


STOPS_PER_CHECK = 3          # a check stops at most this many sessions of a run
STOP_AGAIN_S = 30 * 60       # nor the same item twice in half an hour


def stops(answer: dict, in_flight: dict[str, dict], recent: list[dict], now: float) -> list[dict]:
    """The sessions to stop: an item running a session now (in the run's `sessionsRunning`), not stopped by the
    supervisor in the last half hour, at most STOPS_PER_CHECK per run."""
    out = []
    for r in answer.get("runs") or []:
        rid = str(r.get("run") or "")
        run = in_flight.get(rid) or {}
        running = {str(x["item"]): x for x in run.get("sessionsRunning") or [] if x.get("item")}
        done_lately = {str(x.get("item")) for x in recent if x.get("run") == rid and now - float(x.get("ts") or 0) < STOP_AGAIN_S}
        for s in (r.get("stop") or [])[:STOPS_PER_CHECK]:
            item = str((s or {}).get("item") or "")
            if item in running and item not in done_lately:
                session = running[item]
                typical = (run.get("typicalSessionMinutes") or {}).get(session.get("role"))
                if session.get("attempt", 1) >= 3:
                    reason = "This item has reached at least three attempts."
                elif typical and session.get("minutes", 0) >= max(20, 3 * typical):
                    reason = "This session has run at least three times its role's median duration."
                else:
                    continue
                done_lately.add(item)
                out.append({"run": rid, "item": item, "why": reason,
                            "instead": guidance(run, []) or STALL_GUIDANCE})
    return out


def notable(answer: dict, sent: list[dict], ended: list[dict], permissions: dict[str, list], prior: dict,
            titles: dict[str, str]) -> list[dict]:
    """What is worth telling people now, each as ``{"run", "title", "text"}``: a nudge, a run newly stuck or blocked, a
    run that ended, a permission waiting. A run going as planned is not news."""
    def item(rid: str, text: str, title: str = "") -> dict:
        return {"run": rid, "title": title or titles.get(rid) or rid[:8], "text": text}
    out = []
    for n in sent:
        out.append(item(n["run"], f"Nudged: {n['text'][:300]}"))
    nudged = {n["run"] for n in sent}
    for r in answer.get("runs") or []:
        rid, verdict = str(r.get("run") or ""), str(r.get("verdict") or "")
        seen = (prior.get(rid) or {}).get("seen") or []
        before = seen[-1].get("verdict") if seen else None
        if verdict in ("stuck", "blocked", "off_plan") and verdict != before and rid not in nudged:
            out.append(item(rid, f"{verdict.replace('_', ' ').capitalize()}: {str(r.get('why') or '')[:300]}"))
    for e in ended:
        out.append(item(str(e["run"]), f"Ended: {e.get('status')}" + (f" ({e['verdict']})" if e.get("verdict") else ""),
                        str(e.get("title") or "")))
    for rid, reqs in permissions.items():
        for req in reqs:
            out.append(item(rid, f"Waiting for a permission: {str(req.get('kind') or '')} "
                                 f"{str(req.get('target') or req.get('detail') or '')[:200]}"))
    return out


# ─────────────────────────────── sending ───────────────────────────────
def send_imessage(to: str, text: str, *, runner=None) -> str:
    """Send through Messages on this Mac (``osascript``): "" when sent, else why not."""
    script = ('on run argv\n tell application "Messages"\n'
              '  set s to 1st account whose service type = iMessage\n'
              '  send (item 2 of argv) to participant (item 1 of argv) of s\n end tell\nend run')
    if runner is None:
        from common import exec as ex
        runner = ex.run
    try:
        res = runner(["osascript", "-e", script, to, text], check=False)
    except Exception as e:  # noqa: BLE001 - no osascript (not a Mac): say so
        return f"{type(e).__name__}: {e}"
    return "" if res.code == 0 else (res.stderr or res.stdout or f"osascript exited {res.code}").strip()[:300]


def send_slack(url: str, text: str, *, opener=None) -> str:
    """Post to a Slack incoming webhook: "" when Slack took it, else why not."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps({"text": text}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with (opener or urllib.request.urlopen)(req) as resp:  # noqa: S310 - a webhook the person configured
            body = resp.read().decode("utf-8", "replace") if hasattr(resp, "read") else "ok"
            return "" if getattr(resp, "status", 200) == 200 else f"Slack answered {resp.status}: {body[:200]}"
    except urllib.error.HTTPError as e:
        return f"Slack answered {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
    except Exception as e:  # noqa: BLE001 - offline: say so, the check goes on
        return f"{type(e).__name__}: {e}"


def deliver(cfg: dict, text: str, *, why: str, by: str, run: str = "", imessage=send_imessage, slack=send_slack,
            backend=None) -> list[dict]:
    """Send ``text`` to every configured recipient and record each message on the board, sent or not."""
    prefix = _private(by)
    store = bb.backend_from_env(backend)
    out = []
    for to in cfg.get("imessage") or []:
        err = imessage(to, text)
        out.append({"channel": "imessage", "to": to, "ok": not err, **({"error": err} if err else {})})
    for hook in cfg.get("slack") or []:
        err = slack(hook["url"], text)
        out.append({"channel": "slack", "to": hook.get("name") or "Slack", "ok": not err, **({"error": err} if err else {})})
    for m in out:
        store.put(f"{prefix}/messages/{time.time_ns()}", json.dumps({**m, "ts": time.time(), "why": why, "text": text, "run": run}).encode())
    return out


def recent(kind: str, limit: int = 30, *, backend=None) -> list[dict]:
    return [{**(f.get("data") or {}), "author": f.get("author")} for f in
            bb.read_facts(RUN, kind=kind, backend=backend)[-limit:]][::-1]

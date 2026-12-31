"""What a run is doing right now, from the orchestrator: every agent session of the run and its child
runs (role, item, elapsed, the last commands it ran, tokens, cost) and every step with its timing.

The board records what agents decide (items, directives, lessons); it does not record what a session
is doing minute by minute, and a Codex session posts no per-tool activity at all, so the console showed
"Agents working: 0" through a four-minute build and the page read as done-or-not-done (run R283).
Conductor holds the live detail: the agent runner reports each session's turns into its task output as
it works, and every step has a start and an end. This module reads that, through the sub-workflow tree,
into one structure the run page renders as "working now" and as a timeline.
"""

from __future__ import annotations

import json
import re
import time

# Task types that are control flow, not work: never a step on the timeline.
_CONTROL = {"SWITCH", "JOIN", "SET_VARIABLE", "DECISION", "INLINE", "TERMINATE", "FORK_JOIN", "FORK_JOIN_DYNAMIC",
            "DO_WHILE", "START_WORKFLOW", "EXCLUSIVE_JOIN", "EVENT", "WAIT"}
_RUNNING = {"IN_PROGRESS", "SCHEDULED"}
_FAILED = {"FAILED", "FAILED_WITH_TERMINAL_ERROR", "TIMED_OUT"}
_MAX_DEPTH = 10  # a swarm's dependency chain nests one sub-workflow per link
_MAX_STEPS = 400

# The prompt key a session was dispatched with names its role.
ROLES = {
    "pr_review": "reviewer", "pr_review_investigation": "reviewer (investigating)",
    "architect_decide": "architect (deciding)",
    # The swarm: the architect plans and, after every round, reviews the whole tree; implementers build.
    "swarm_coder_plan": "architect (interfaces and graph)", "swarm_coder_section": "architect (planning a section)",
    "swarm_coder_task": "coding agent", "swarm_coder_replan": "architect (replanning)",
    "swarm_coder_work": "implementer", "swarm_coder_recovery": "verification recovery",
    "swarm_coder_expectations": "architect (what people expect)", "swarm_coder_requirements": "architect (planning)",
    "swarm_coder_plan_review": "plan reviewer", "swarm_coder_components": "architect (listing the components)",
    "swarm_coder_component_list": "architect (listing the components)",
    "component_plan_and_build": "implementer", "component_chore": "implementer",
    "swarm_plan": "architect (planning)", "swarm_evaluate": "architect (reviewing the round)",
    "swarm_work": "implementer", "swarm_review_item": "reviewer (item)",
    "swarm_author_check": "check author", "swarm_author_adapter": "adapter author",
    "swarm_verify": "verifier", "swarm_rule": "architect (ruling on verification)",
    "swarm_design": "architect (designing one subsystem)",
    "swarm_kickoff": "lead architect (splitting the system into subsystems)",
    # A QA run (docs/QA.md): the lead maps the risks and reviews each round; testers and challengers work charters.
    "qa_plan": "QA lead (mapping the risks)", "qa_evaluate": "QA lead (reviewing the round)",
    "qa_work": "tester", "qa_challenge": "challenger",
    "swarm_review_design": "lead architect (quick review of the designs for gaps)",
    # A chore: its lead does the work or splits it; two investigators take the split when it is read-only.
    "work": "chore lead", "investigate_1": "chore investigator", "investigate_2": "chore investigator",
    "prepare": "chore router (choosing the tool)",
}
# Steps whose reference names say what they are, for the timeline's labels.
_STEP_LABELS = (
    ("setup", "preparing the run's clone"), ("seed_round", "starting round 1"),
    ("dispatch", "dispatching the round"),
    ("design_review", "lead architect: quick review of the designs for gaps"),
    ("gap_dispatch", "starting gap-filler architects"), ("gaps_join", "waiting for the gap-fillers"),
    ("sections", "dispatching plan sections"), ("plan_parts", "planning in parallel"),
    ("parts_join", "collecting plan sections"), ("lead_plan", "the lead's plan"), ("lead_step", "lead architect"), ("verify_fork", "starting the verifiers"),
    ("verifiers_join", "waiting for the verifiers"), ("verify_", "verifier"),
    ("gate_apply", "applying the architect's rulings"), ("gate_switch", "verification gate"),
    ("rule_switch", "verification rulings"), ("work_join", "waiting for the round's agents"),
    ("fold", "collecting the round"), ("measure", "running the checks on the committed tree"),
    ("decide", "committing and deciding"), ("finish", "handing the branch back"), ("prep", "preparing the item"),
    ("intake", "reading the link and preparing the checkout"), ("publish", "pushing and opening the pull request"),
    ("ci", "waiting for the repository's CI"), ("pr_ready", "marking the pull request ready"),
    ("followup", "follow-up run for failing CI"), ("permissions", "waiting for approval"),
    ("authoring", "starting the check authors"), ("formal", "proving the formal spec"), ("planning", "planning"),
    ("release", "recording the attempt"), ("attempts", "build and review"), ("graph_r", "the round's items"), ("design_graph", "the designs"), ("gap_graph", "the gaps"), ("team_", "team"),
    ("review_", "reviewer"), ("memory_", "memory"), ("model_policy", "model policy"),
)


def _ms(v) -> float:
    try:
        return float(v or 0) / 1000.0
    except (TypeError, ValueError):
        return 0.0


def _structured(o: dict) -> dict:
    s = o.get("structured")
    if isinstance(s, str):
        import json
        try:
            s = json.loads(s)
        except ValueError:
            s = {}
    return s if isinstance(s, dict) else {}


def _status(t: dict) -> str:
    st = str(t.get("status") or "")
    if st in _RUNNING:
        return "running"
    if st in _FAILED:
        return "failed"
    if st == "CANCELED":
        return "canceled"
    if st.startswith("COMPLETED"):
        return "done"
    return st.lower() or "unknown"


def _detail(wf: dict, t: dict) -> str:
    """A running harness step in words. A measurement is told from its checks' states: its own progress line names the
    last check it started, so with checks running side by side it said "check 56 of 69, running for 19 s" while 65 were
    done and four had run for ten minutes (run R024)."""
    ref = str(t.get("referenceTaskName") or "")
    if ref.startswith(("measure", "remeasure", "baseline", "repair_result", "edit_result")):
        try:
            import swarm_state
            return swarm_state.measure_words(wf)[:400]
        except Exception:  # noqa: BLE001 - the step's own line is still something
            pass
    return str((t.get("outputData") or {}).get("progress") or "")[:400]


def _label(ref: str, kind: str) -> str:
    base = ref.split("__")[0]
    if base == "gate":  # the swarm's gate; other workflows have gate_* steps of their own
        return "reproducing the verifiers' findings"
    for prefix, label in _STEP_LABELS:
        if base.startswith(prefix):
            return label
    return base.replace("_", " ")


def _ci_fields(task: dict) -> dict:
    pr = (task.get("inputData") or {}).get("pullRequest") or {}
    if not pr.get("number"):
        return {}
    output = task.get("outputData") or {}
    counts = re.search(r"\b(\d+) of (\d+) checks finished\b", str(output.get("progress") or ""))
    states = {"green": "CI passed", "red": "CI failed", "none": "No CI checks reported",
              "timeout": "CI wait ended"}
    if output.get("notWaitedFor"):
        status = "CI wait ended with checks pending"
    elif _status(task) == "running":
        status = (f"{counts[1]} of {counts[2]} checks finished" if counts else "Waiting for GitHub checks")
    else:
        status = states.get(output.get("state"), "CI wait " + _status(task))
    fields = {"ciStatus": status}
    url = str(pr.get("url") or "")
    if re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[1-9]\d*", url):
        fields["checksUrl"] = url + "/checks"
    return fields


def _check_fields(task: dict) -> dict:
    i, o = task.get("inputData") or {}, task.get("outputData") or {}
    kind = task.get("taskType")
    group = i.get("group") or {}
    if kind == "check_run":
        checks = group.get("checks") or []
        name = ", ".join(str(c.get("id") or "") for c in checks if isinstance(c, dict))
        cmd = "\n".join(str(c.get("command") or "") for c in checks if isinstance(c, dict))
        results = o.get("results") or []
    elif kind in ("qa_test_run", "qa_live_check"):
        job = i.get("job") or i.get("test") or {}
        name, cmd = job.get("id") or job.get("label"), job.get("command")
        results = [o] if "exitCode" in o else []
    else:
        return {}
    if not name:
        return {}
    state = _status(task)
    if task.get("status") == "SCHEDULED":
        state = "queued"
    if state == "done" and results:
        state = "failed" if any(r.get("exitCode") != 0 or r.get("stalled") for r in results) else "passed"
    return {"checkName": str(name)[:400], "checkState": state, "checkCommand": str(cmd or "")[:500],
            "checkOutputAt": o.get("checkOutputAt"), "label": "Local check · " + str(name)[:400]}


def _session(t: dict, *, run: str, item_hint: str) -> dict:
    i, o = t.get("inputData") or {}, t.get("outputData") or {}
    key = str(i.get("templateKey") or "")
    ref = str(t.get("referenceTaskName") or "")
    # The lead's step after a design team integrates the team's designs; the same prompt plans alone without one.
    role = ("lead architect (quick review of the designs for gaps)" if ref.split("__")[0] == "design_review" else "") \
        or ROLES.get(key) or ROLES.get(ref.split("__")[0]) or (("scout " + ref.replace("scout_", "")) if ref.startswith("scout_") else "") \
        or _label(ref, "coding_agent")
    ctx = i.get("promptContext") if isinstance(i.get("promptContext"), dict) else {}
    item = str(i.get("feedbackItem") or ctx.get("item") or item_hint or "")
    turns = o.get("turns") if isinstance(o.get("turns"), list) else []
    commands = [str(c) for tr in turns if isinstance(tr, dict) for c in (tr.get("commands") or [])]
    latest_action = next((str(actions[-1]) for tr in reversed(turns) if isinstance(tr, dict)
                          and (actions := tr.get("commands") or tr.get("tools"))), "")
    if latest_action == "view_file":
        latest_action = "Read file (path not recorded)"
    calls = sum(max(len(tr.get("tools") or []), len(tr.get("commands") or [])) for tr in turns if isinstance(tr, dict))
    complete_trace = int(o.get("numTurns") or 0) <= len(turns)
    text = ""
    for tr in reversed(turns):
        if isinstance(tr, dict) and str(tr.get("text") or "").strip():
            text = readable(str(tr.get("text")))
            break
    s = _structured(o)
    started, ended = _ms(t.get("startTime")), _ms(t.get("endTime"))
    status = _status(t)
    now = time.time()
    return {
        "ref": ref, "role": role, "item": item, "run": run, "status": status,
        "startedAt": started or None, "endedAt": ended or None,
        "seconds": round(((ended or now) - started)) if started else 0,
        "updatedAt": _ms(t.get("updateTime")) or None,
        "turns": int(o.get("numTurns") or len(turns) or 0),
        "tokens": int(o.get("tokenUsed") or 0), "costUsd": float(o.get("costUsd") or 0.0),
        "model": str(o.get("model") or ""),
        "commands": len(commands), "lastCommands": [c[:200] for c in commands[-4:]],
        "lastAction": latest_action[:200], "toolCalls": o.get("toolCalls", calls if complete_trace else None),
        "lastText": text[:400],
        "filesChanged": int(o.get("filesChangedTotal") or len(o.get("filesChanged") or [])),
        "summary": str(s.get("summary") or o.get("result") or "")[:400],
        "pushback": str(s.get("pushback") or "")[:300],
    }


def collect(wf: dict, fetch, *, _depth: int = 0, _label_hint: str = "", _item_hint: str = "",
            _acc: dict | None = None) -> dict:
    """Walk a run and its child runs (``fetch(workflow_id)`` returns an execution with tasks). Returns
    ``{"sessions": [...], "steps": [...]}``, both in start order; a child run's steps are nested one
    level deeper and name their run."""
    acc = _acc if _acc is not None else {"sessions": [], "steps": []}
    run = str(wf.get("workflowId") or "")
    kind = str(wf.get("workflowName") or wf.get("workflowType") or "")
    inp = wf.get("input") if isinstance(wf.get("input"), dict) else {}
    item_hint = (str((inp.get("item") or {}).get("id") or "") if kind == "swarm_item" and isinstance(inp.get("item"), dict)
                 else _item_hint)
    previous_checks = {}
    for t in wf.get("tasks") or []:
        if not isinstance(t, dict) or t.get("taskType") in _CONTROL:
            continue
        ref = str(t.get("referenceTaskName") or "")
        started, ended = _ms(t.get("startTime")), _ms(t.get("endTime"))
        step = {"ref": ref, "type": str(t.get("taskType") or ""), "label": _label(ref, str(t.get("taskType") or "")),
                "status": _status(t), "startedAt": started or None, "endedAt": ended or None,
                "seconds": round(((ended or time.time()) - started)) if started else 0,
                "depth": _depth, "run": run, "item": item_hint, "runKind": kind,
                "reason": str(t.get("reasonForIncompletion") or "")[:300],
                # What a harness step reports while it runs (``progress``): which check, for how long.
                "detail": _detail(wf, t) if _status(t) == "running" else ""}
        check = _check_fields(t)
        if check:
            step.update(check)
            key = (ref.split("__")[0], check["checkName"])
            previous = previous_checks.get(key)
            step["checkAttempt"] = previous["checkAttempt"] + 1 if previous else 1
            if previous:
                step.update(previousCheckState=previous["checkState"], previousCheckSeconds=previous["seconds"])
                step["previousCheckDetail"] = previous.get("checkFailure", "")
            results = (t.get("outputData") or {}).get("results") or []
            if step["checkState"] == "failed":
                for r in results:
                    if r.get("exitCode") != 0:
                        lines = str(r.get("output") or "").splitlines()
                        causes = [line for line in lines if line.strip().endswith(" FAILED") and " > " in line]
                        step["checkFailure"] = "\n".join(causes[:4]) or "\n".join(lines[-3:])
                        step["checkFailure"] = step["checkFailure"][:500]
                        break
            previous_checks[key] = step
        # An agent session is a step that reports turns, whatever its task type: a chore runs its sessions inside
        # chore_lead and chore_intake, and chore R087's lead worked 20 minutes with "Agents working: 0".
        if t.get("taskType") == "coding_agent" or isinstance((t.get("outputData") or {}).get("turns"), list):
            s = _session(t, run=run, item_hint=item_hint)
            step.update({"role": s["role"], "item": s["item"], "costUsd": s["costUsd"], "tokens": s["tokens"]})
            acc["sessions"].append(s)
        if t.get("taskType") == "swarm_ci":
            step.update(_ci_fields(t))
        # A large child graph can fill the history before the parent's CI wait is visited.
        if len(acc["steps"]) < _MAX_STEPS or step["status"] == "running" or step.get("ciStatus"):
            acc["steps"].append(step)
        child = str(t.get("subWorkflowId") or "")
        if t.get("taskType") == "SUB_WORKFLOW" and child and _depth + 1 <= _MAX_DEPTH:
            try:
                cw = fetch(child)
            except Exception:  # noqa: BLE001 - one unreadable child never hides the rest
                cw = None
            if isinstance(cw, dict) and cw.get("tasks") is not None:
                collect({**cw, "workflowId": child}, fetch, _depth=_depth + 1, _item_hint=item_hint, _acc=acc)
    if _acc is None:
        acc["sessions"].sort(key=lambda s: s["startedAt"] or 0)
        acc["steps"].sort(key=lambda s: (s["startedAt"] or 0, s["depth"]))
        acc["running"] = [s for s in acc["sessions"] if s["status"] == "running"]
        acc["roles"] = _roles(acc["sessions"])
    return acc


def _roles(sessions: list[dict]) -> list[dict]:
    """How many sessions of each role ran, are running, failed: the swarm's roster at a glance."""
    out: dict[str, dict] = {}
    for s in sessions:
        r = out.setdefault(s["role"], {"role": s["role"], "done": 0, "running": 0, "failed": 0, "costUsd": 0.0, "seconds": 0})
        r["running" if s["status"] == "running" else "failed" if s["status"] == "failed" else "done"] += 1
        r["costUsd"] = round(r["costUsd"] + s["costUsd"], 4)
        r["seconds"] += s["seconds"]
    return sorted(out.values(), key=lambda r: -(r["running"] * 1000 + r["seconds"]))


_SUMMARY = re.compile(r'"summary"\s*:\s*"((?:[^"\\]|\\.)*)')


def readable(text: str) -> str:
    """An agent's last words as a person reads them: its structured answer (JSON, often still streaming) said by its
    summary. The run page's status line showed `{"summary":"Static inspection shows…` (run face0176, 2026-12-03)."""
    t = text.strip()
    if not t.startswith(("{", "```")):
        return text
    m = _SUMMARY.search(t)
    if not m:
        return ""
    try:
        return json.loads(f'"{m.group(1)}"')
    except ValueError:
        return m.group(1).replace('\\"', '"').replace("\\n", " ")


def phrase(live: dict) -> str:
    """One line for the run page's phase: who is working on what, and for how long."""
    running = list(live.get("running") or [])
    if not running:
        return ""
    parts = []
    for s in running[:3]:
        what = s["lastText"].splitlines()[0][:90] if s["lastText"] else s.get("lastAction", "")[:90]
        parts.append(f"{s['role']}{' on ' + s['item'] if s['item'] else ''} for {s['seconds'] // 60} min"
                     + (f", {s['commands']} commands" if s["commands"] else "") + (f": {what}" if what else ""))
    more = f" and {len(running) - 3} more" if len(running) > 3 else ""
    return "; ".join(parts) + more

"""A round's measurement as a Conductor workflow (``measure``, docs/MEASUREMENT.md): each check its own task.

``swarm_measure`` did it all inside one task: commit, plan, build, every check in a thread pool, the re-runs, the spec.
Conductor showed one step, SCHEDULED for ten minutes while it worked (a long task keeps its lease that way); nobody could
see which check ran, retry one, or tell how long the rest would take, and run face0016's person asked what on earth it
was measuring (2026-12-02). Now:

  measure_prepare   commit the shared tree; the planner (common/measure_plan.py) decides every check; the harness's
                    in-process checks; the checks that run are grouped
  measure_build     compatibility build for unscoped app commands
  check_run × N     explicit preparation and check branches, joining only their prerequisites and shared writers
                    (measure_graph.py). The proof and immutable inputs feed private trace lanes.
  measure_settle    the re-runs that must run alone, one after another; whether the checks held back (rule 6) run
  check_run × M     those checks, if they run
  measure_finish    the re-runs of those; every result in the planner's order; the clone's last measurement

What a check does and when it runs again is unchanged: the same planner, the same rules, the same functions. What one
measurement knows (the plan, the build's variables, the results so far) is kept in a file in the run's own folder,
not passed through Conductor: a plan of 177 checks with their outputs is megabytes.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from conductor.client.worker.worker_task import worker_task

from swarm import fix_targets, measure_graph
from common import check_outcomes as verification
from common import capabilities, experience, git, polling
from common.results import fail, ok, wait

STATE_DIR = os.path.join(".cc-cache", "measurement")
_FILES_LOCK = threading.Lock()   # the time history and the run-alone list: every check_run of a fleet is in one process


def _t():
    from swarm import tasks
    return tasks


def _mapping(v) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v) -> list:
    return v if isinstance(v, list) else []


def state_path(work: str, measurement: str) -> str:
    return os.path.join(work, STATE_DIR, f"{measurement}.json")


def read_state(work: str, measurement: str) -> dict:
    try:
        with open(state_path(work, measurement), encoding="utf-8") as fh:
            return _mapping(json.load(fh))
    except (OSError, ValueError):
        return {}


STATE_KEEP_S = 24 * 3600   # a measurement's file is kept a day: a retried step reads it, nothing later does


def prune_states(work: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    folder = os.path.join(work, STATE_DIR)
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) > STATE_KEEP_S:
                os.remove(path)
        except OSError:
            continue


def write_state(work: str, measurement: str, state: dict) -> None:
    path = state_path(work, measurement)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(tmp, path)


def _key(c: dict) -> str:
    return f"{c.get('id')}|{c.get('command')}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")[:60] or "check"


# ─────────────────────────────── one check ───────────────────────────────
def run_one(work: str, tree: str, env: dict, c: dict, *, alone: bool, stop_if=None, commit="") -> dict:
    from common import measure_plan
    problem = verification.preflight(work, c)
    if problem and not (c.get("fixTarget") and not fix_targets.runnable(c)):
        row = {"exitCode": 2, "invalidCheck": True, "output": problem, "seconds": 0}
    else:
        row = _execute(work, tree, env, c, alone=alone, stop_if=stop_if, commit=commit)
    result = verification.annotate({"id": c.get("id"), "command": c.get("command"),
                                    "fixTarget": bool(c.get("fixTarget")), **row})
    if tree and result["outcome"] == "PASS":
        _t()._checkpoint(work, tree, result)
    if tree and result["outcome"] in ("INVALID_CHECK", "PERMISSION_BLOCKED"):
        measure_plan.checkpoint(work, tree, result)
    return result


def _execute(work, tree, env, c, *, alone, stop_if, commit=""):
    """Run one check on the committed tree, as swarm_measure did: the progress and overrun rules, a device token for a
    smoke check, docker errors under a failure, its pass recorded the moment it finishes, its time in the history."""
    from common import check_execution, device_service as _devices, docker_relay as _docker
    from swarm import spec as _spec
    import uuid as _uuid
    t = _t()
    if stop_if and stop_if():
        return {"id": c.get("id"), "command": c.get("command"), "exitCode": None, "seconds": 0,
                "output": f"not run: {stop_if()}", "alone": alone}
    if c.get("fixTarget") and not fix_targets.runnable(c):
        return {"id": c.get("id"), "command": fix_targets.UNRESOLVED, "exitCode": 2, "seconds": 0,
                "fixTarget": True, "output": fix_targets.unresolved_reason(work, c)}
    qa_env = {}
    if str(c.get("command") or "").split(" ", 1)[0] == ".cc-cache/bin/qa-run":
        # A QA test's check runs through QA's runner, which setup installs only in a tree that had QA's folder when
        # it started. Fix run R014's tree got QA's tests back in its first review: every check of round 3 ended
        # "No such file or directory: '.cc-cache/bin/qa-run'" in 0 s, and the same fixes were handed out again.
        # Its test imports QA's kit (`process.env.QA_KIT`), as under QA: without it every test died on
        # ERR_MODULE_NOT_FOUND (the same run, replayed).
        from swarm import qa as _qa_tasks
        from common import qa_tools as _qa_tools
        _qa_tasks.install_runner(work)
        _qa_tools.install_kit()
        qa_env = _qa_tools.env()
    times = t._read_check_times(work)
    expected, typical = t._check_budget(times, c)
    token = "" if _spec.level(c) == "smoke" else _devices.build_token(env.get("DEVICE_TOKEN", ""), work, _uuid.uuid4().hex)
    errors = _docker.errors_file(work)
    env_c = {**env, **qa_env, _docker.ERRORS_ENV: errors, **({"DEVICE_TOKEN": token} if token else {})}
    # Record the rendered state inside the existing smoke. Never borrow a prior attempt's images.
    render_dir = ""
    if not token and tree and experience.load(work).get("views"):
        render_dir = os.path.join(".cc-cache", "renders", _uuid.uuid4().hex)
        env_c["FACTORY_RENDER_DIR"] = os.path.join(work, render_dir)
    try:
        with measure_graph.workspace(work, env_c, commit) as (cwd, isolated):
            argv = check_execution.check_argv(str(c.get("command") or ""))
            if fix_targets._qa_test(c.get("command")):
                # A QA repair must run against the exact candidate *with* its
                # declared prerequisites. QA's immutable cache serializes
                # simultaneous consumers and binds artifacts to this tree.
                from common import qa_run
                config = qa_run.app_config(cwd)
                prepare = config.get("prepare") or []
                if prepare and not config.get("targetUrl"):
                    from common import git
                    head = git.head(cwd)
                    if git.git(cwd, "rev-parse", head + "^{tree}").stdout.strip() != tree:
                        # Never substitute the last commit for a dirty repair.
                        with measure_graph.workspace(cwd, isolated, git.git(
                                cwd, "commit-tree", tree, "-p", head, "-m", "QA repair inputs").stdout.strip()
                                ) as (candidate, private):
                            return _execute(candidate, tree, private, c, alone=alone, stop_if=stop_if)
                    problem = _qa_tasks.build_base(cwd, head, _qa_tasks._prepare_commands(cwd, prepare), isolated)
                    if problem:
                        return {"exitCode": None, "seconds": 0, "dependencyBlocked": True,
                                "failedProducer": "qa.prepare", "output": problem}
                    # Default mode copies the prepared candidate. --tree would
                    # throw it away and copy only the unbuilt sources again.
                    argv = [argv[0], *argv[2:]]
            r = check_execution.execute(argv, cwd=cwd, env=isolated,
                                        stall_after_s=t.STALL_AFTER_S, expected_s=expected, stop_if=stop_if)
            if render_dir and cwd != work and os.path.isdir(os.path.join(cwd, render_dir)):
                import shutil
                shutil.copytree(os.path.join(cwd, render_dir), os.path.join(work, render_dir), dirs_exist_ok=True)
    except (ValueError, OSError) as e:
        return {"id": c.get("id"), "command": c.get("command"), "exitCode": None, "output": str(e), "alone": alone}
    out = (r.stdout or "") + (r.stderr or "")
    calls = _docker.take_errors(errors)
    failure = _devices.take_failure(token) if token else ""
    if failure:
        return {"exitCode": r.exit_code or 1, "serviceFailure": failure, "seconds": r.duration_seconds,
                "output": failure + "\n" + t._check_output(out, True), "alone": alone}
    # Go exits successfully when an exact -run expression selects no test (including a renamed one).
    if c.get("fixTarget") and str(c.get("command")).startswith("go test ") and r.exit_code == 0 and (
            "[no tests to run]" in out or "[no test files]" in out):
        return {"id": c.get("id"), "command": c.get("command"), "exitCode": 2, "seconds": r.duration_seconds,
                "fixTarget": True, "output": f"{fix_targets.UNRESOLVED}: Go found no matching test."}
    if c.get("fixTarget") and str(c.get("command")).startswith("cargo test ") and r.exit_code == 0:
        case = c["command"].split()[-3]
        if re.findall(r"(?m)^test (\S+) \.\.\. ok\s*$", out) != [case]:
            return {"exitCode": 2, "invalidCheck": True, "seconds": r.duration_seconds,
                    "output": f"{fix_targets.UNRESOLVED}: Cargo did not report exactly one pass for {case}.\n"
                              + t._check_output(out, True)}
    if r.exit_code != 0:
        out = _docker.with_errors(out, calls)
    k = _key(c)
    with _FILES_LOCK:
        times = t._read_check_times(work)
        if r.exit_code == 0 and not (r.stalled or r.overran):
            times[k] = ((times.get(k) or []) + [round(r.duration_seconds, 1)])[-5:]
            times.pop(f"{k}|overran", None)
        elif r.overran:
            times[f"{k}|overran"] = True
        path = os.path.join(work, t.CHECK_TIMES)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(times, fh)
    res = {"id": c.get("id"), "command": c.get("command"), "exitCode": r.exit_code, "seconds": r.duration_seconds,
           "stalled": r.stalled, "overran": r.overran, **({"stoppedBy": r.limited} if r.limited else {}),
           "typicalSeconds": typical, "output": t._check_output(out, r.exit_code != 0), "alone": alone}
    from common import runner_evidence
    observation = runner_evidence.report(out, r.exit_code)
    if observation:
        res["runnerEvidence"] = observation
    if render_dir:
        from pathlib import Path
        renders = sorted(str(p.relative_to(work)) for p in Path(work, render_dir).glob("*.jpg"))
        if renders:
            res.update(renderTree=tree, renders=renders)
            res["layoutNotes"] = {p.stem: p.read_text()[:1200] for p in Path(work, render_dir).glob("*.txt")
                                  if not p.is_symlink()}
    if c.get("fixTarget"):
        res["fixTarget"] = True
    return res


def _alone_known(work: str) -> set:
    try:
        with open(os.path.join(work, _t().RUNS_ALONE), encoding="utf-8") as fh:
            return set(json.load(fh))
    except (OSError, ValueError, TypeError):
        return set()


def _add_alone(work: str, keys: set) -> None:
    if not keys:
        return
    with _FILES_LOCK:
        known = _alone_known(work) | keys
        path = os.path.join(work, _t().RUNS_ALONE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(sorted(known), fh)


def groups(work: str, checks: list[dict], *, spec: bool, prefix: str) -> tuple[list[dict], list[int]]:
    """The fork's tasks for ``checks`` (numbered in the planner's order): each check run side by side is a task of its
    own, the slowest first; a build tool's checks are one task (they share its build directory: run R230's six
    Gradle checks clobbered one test-results folder side by side); the TLA+ proof precedes parallel trace lanes. Checks known to fail beside
    others and pass alone are not forked: they run alone afterwards (``alone`` numbers)."""
    t = _t()
    known = _alone_known(work)
    took = t._read_check_times(work)
    typical = lambda c: max([float(x) for x in took.get(_key(c)) or []] or [float("inf")])  # noqa: E731
    beside, lanes, alone = [], {}, []
    for n, c in enumerate(checks, 1):
        if _key(c) in known:
            alone.append(n)
            continue
        tool = t._build_tool(work, str(c.get("command") or ""))
        (lanes.setdefault(tool, []) if tool else beside).append((n, c))
    beside.sort(key=lambda nc: -typical(nc[1]))
    out, seen = [], set()

    def ref(name: str) -> str:
        r, i = f"{prefix}_{_slug(name)}", 2
        while r in seen:
            r, i = f"{prefix}_{_slug(name)}_{i}", i + 1
        seen.add(r)
        return r
    for n, c in beside:
        out.append({"ref": ref(str(c.get("id"))), "checks": [{"n": n, **c}],
                    "alone": bool(c.get("fixTarget") and len(checks) == 1 and not spec)})
    for tool, items in lanes.items():
        items.sort(key=lambda nc: typical(nc[1]))
        out.append({"ref": ref(f"{tool}_lane"), "checks": [{"n": n, **c} for n, c in items], "alone": True})
    if spec:
        out.append({"ref": ref("spec"), "spec": True, "checks": [], "alone": False})
    return out, alone


def _task_inputs(work: str, measurement: str, grouped: list[dict]) -> tuple[list[dict], dict]:
    tasks = [{"name": "check_run", "taskReferenceName": g["ref"], "type": "SIMPLE"} for g in grouped]
    inputs = {g["ref"]: {"workdir": work, "measurement": measurement, "group": g,
                         # What the Conductor UI shows for the task without opening it.
                         "checks": [c.get("id") for c in g["checks"]] or (["spec"] if g.get("spec") else [])}
              for g in grouped}
    return tasks, inputs


def chain(work: str, measurement: str, grouped: list[dict], name: str, kind: str) -> tuple[list[dict], dict]:
    """``grouped`` as ONE dynamic-fork entry: an inline workflow running their ``check_run`` tasks one after another,
    its output every task's output by reference (read back by ``ran_in``). Empty when there is nothing to run. What
    must run one at a time is a chain of tasks, each with its own status, time, output and retry, never a loop inside
    one task (AGENTS.md, Graph Policy)."""
    if not grouped:
        return [], {}
    tasks, inputs = _task_inputs(work, measurement, grouped)
    steps = [{**tk, "inputParameters": {k: f"${{workflow.input.e{n}.{k}}}" for k in inputs[tk["taskReferenceName"]]}}
             for n, tk in enumerate(tasks)]
    definition = {"name": kind, "version": 1, "schemaVersion": 2, "tasks": steps,
                  "description": "checks that run one after another, each a task of its own",
                  "outputParameters": {tk["taskReferenceName"]: f"${{{tk['taskReferenceName']}.output}}" for tk in tasks}}
    return ([{"name": kind, "taskReferenceName": name, "type": "SUB_WORKFLOW",
              "subWorkflowParam": {"name": kind, "workflowDefinition": definition}}],
            {name: {f"e{n}": inputs[tk["taskReferenceName"]] for n, tk in enumerate(tasks)}})


def fork_inputs(work: str, measurement: str, grouped: list[dict]) -> tuple[list[dict], dict]:
    """``dynamicTasks`` and ``dynamicTasksInput`` for a FORK_JOIN_DYNAMIC: a ``check_run`` task per check that runs
    side by side, and for a build tool's lane (several checks sharing its build directory) a chain of them, one check a
    task. A lane was one task looping over its checks: six Gradle checks showed as one task, with one status and one
    retry for all six (2026-12-03, Graph Policy)."""
    tasks, inputs = [], {}
    for g in grouped:
        if g.get("spec"):
            from swarm import spec_replay
            t, i = spec_replay.workflow(g["ref"], work, measurement)
        elif len(g.get("checks") or []) > 1:
            lane = [{"ref": f"{g['ref']}_{k + 1}_{_slug(str(c.get('id')))}", "checks": [c], "alone": True}
                    for k, c in enumerate(g["checks"])]
            t, i = chain(work, measurement, lane, f"{g['ref']}_chain", "measure_lane_chain")
        else:
            t, i = _task_inputs(work, measurement, [g])
        tasks += t
        inputs.update(i)
    return tasks, inputs


def ran_in(joined) -> tuple[dict[int, dict], list[dict]]:
    """The results a JOIN gathered: by check number, and the spec's."""
    by_n, spec = {}, []
    outs = []
    for out in _mapping(joined).values():
        out = _mapping(out)
        # An alone chain's output holds each of its tasks' outputs (alone_chain).
        outs += [out] if "results" in out else [_mapping(v) for v in out.values()]
    for out in outs:
        for r in _list(_mapping(out).get("results")):
            r = _mapping(r)
            if r.get("n") is not None:
                by_n[int(r["n"])] = r
            else:
                spec.append(r)
    return by_n, spec


def last_line(output) -> str:
    lines = [ln.strip() for ln in str(output or "").splitlines() if ln.strip()]
    return lines[-1][:300] if lines else ""


def alone_groups(checks: list[dict], ran: dict[int, dict], alone: list[int], red_before: set, green_before: set,
                 *, prefix: str, red_tails: dict | None = None) -> list[dict]:
    """The checks that must run alone, one after another (never beside anything), each a ``check_run`` task of its own
    in a chain (``chain``): a check known to need it, or not run yet (``alone`` mode: run, and once more when it
    fails after passing last time); one that failed beside others, unless it hung, overran, ran in its own copy, failed
    with the same last line as before, or already failed alone (``beside`` mode: run R161 re-ran 103 such checks, 79
    failed exactly as before); and a check that passed last time and failed now (``recheck`` mode: once more, as its
    answer, an intermittent pass: run R085's platform-server). These ran inside measure_settle and measure_finish,
    one after another out of Conductor's sight (round 6 of run face0176: 40 s in one task, 2026-12-03)."""
    t = _t()
    out, seen = [], set()
    for n, c in enumerate(checks, 1):
        green_was = (str(c.get("id")), str(c.get("command"))) in green_before
        g = None
        if n in alone or n not in ran:
            g = {"mode": "alone", "confirm": green_was}
        else:
            r = ran[n]
            if verification.blocked(r):
                continue
            same = bool(red_tails) and last_line(r.get("output")) and \
                last_line(r.get("output")) == (red_tails or {}).get(str(c.get("id")))
            if not r.get("alone") and not same and t._runs_again_alone(c, r, red_before):
                g = {"mode": "beside"}
            elif _confirmable(r) and green_was:
                g = {"mode": "recheck", "firstFailure": t._check_output(str(r.get("output") or ""), True, 1500)}
        if g is None:
            continue
        ref, k = f"{prefix}_{_slug(str(c.get('id')))}", 2
        while ref in seen:
            ref, k = f"{prefix}_{_slug(str(c.get('id')))}_{k}", k + 1
        seen.add(ref)
        out.append({"ref": ref, "checks": [{"n": n, **c}], "alone": True, **g})
    return out


def _confirmable(r: dict) -> bool:
    """A failure worth one more run alone: not a hang, an overrun, a refused device or a stopped run."""
    return not verification.blocked(r) and r.get("exitCode") not in (0, None) and not (r.get("stalled") or r.get("overran") or r.get("qaOnly")
                                                       or r.get("stoppedBy"))


def run_alone(work: str, tree: str, env: dict, group: dict, *, stop_if=None, commit="") -> dict:
    """One check of the alone chain (``alone_groups``), with its own second run when its mode asks for one."""
    t = _t()
    c = _list(group.get("checks"))[0]
    r = run_one(work, tree, env, c, alone=True, stop_if=stop_if, commit=commit)
    passed = r.get("exitCode") == 0 and not r.get("stalled")
    mode = str(group.get("mode") or "alone")
    if mode == "alone" and group.get("confirm") and _confirmable(r) and not (stop_if and stop_if()):
        again = run_one(work, tree, env, c, alone=True, stop_if=stop_if, commit=commit)
        if again.get("exitCode") == 0 and not again.get("stalled"):
            again.update(intermittent=True, firstFailure=t._check_output(str(r.get("output") or ""), True, 1500),
                         note="INTERMITTENT: it failed once and passed when run again alone")
        r = again
    elif mode == "beside" and passed:
        r["note"] = "it failed when run beside other checks and passed alone"
        _add_alone(work, {_key(c)})   # it runs alone from then on (273 double runs in 669 measurements)
    elif mode == "recheck" and passed:
        r.update(intermittent=True, firstFailure=group.get("firstFailure") or "",
                 note="INTERMITTENT: it failed once and passed when run again alone")
    return {**r, "n": c["n"]}


def merged(checks: list[dict], ran: dict[int, dict], alone_ran: dict[int, dict]) -> list[dict]:
    """The results of ``checks`` in their order: what ran alone, else what ran beside the others."""
    out = []
    for n, c in enumerate(checks, 1):
        r = alone_ran.get(n) or ran.get(n) or {"id": c.get("id"), "command": c.get("command"), "exitCode": None,
                                               "output": "not run: the measurement ended before it"}
        if r.get("exitCode") is None and not r.get("unmeasured"):
            r = verification.annotate(r)
        out.append({k: v for k, v in r.items() if k != "n"})
    return out


# ─────────────────────────────── the steps ───────────────────────────────
def _planned_spec(decisions: dict) -> list[dict]:
    return [{**d["result"], "note": d.get("note", ""), "planned": True} for d in decisions.values()]


def assigned_repairs(review):
    return any(isinstance(x, dict) and not _t().qa_only_item(x)
               and str(x.get("kind") or "").strip().lower() != "none"
               for x in _list(_mapping(review).get("items")))


def prepare(i: dict, *, run: str, measurement: str) -> dict:
    """Everything before a check runs: the commit, the in-process checks, the plan, the groups. A measurement that needs
    no check run (a skipped review, a tree measured before, the baseline) is finished here (``done``)."""
    t = _t()
    from common import app_launch, app_templates, design_check, measure_plan, ux_themes
    work = str(i["workdir"])
    stage = str(i.get("stage") or "measure")
    prior = read_state(work, measurement)
    if prior:   # a retry of this step after it had decided: the same decision (and nothing committed twice)
        return {"done": "yes" if prior.get("done") else "no", **_mapping(prior.get("forkOut"))} if prior.get("forkOut") else \
            {"done": "yes", "firstTasks": [], "firstInputs": {}}
    prune_states(work)
    git.stage_all(work)
    if git.git(work, "diff", "--cached", "--quiet", check=False).code != 0:
        git.git(work, "commit", "--quiet", "--no-verify", "-m", str(i.get("label") or "swarm round").strip())
    commit = git.head(work)
    tree = git.git(work, "rev-parse", "HEAD^{tree}").stdout.strip()
    changes = git.git(work, "show", "--stat", "--format=", "HEAD", check=False).stdout.strip()[-6000:]
    previous = _mapping(i.get("previous"))
    base = {"tree": tree, "commit": commit, "changes": changes}

    def done(output: dict) -> dict:
        write_state(work, measurement, {"done": True, "final": output})
        return {"done": "yes", "firstTasks": [], "firstInputs": {}, "summary": str(output.get("summary") or "")[:300]}

    merging = bool(str(i.get("mergeBranch") or "").strip())
    markers = git.conflict_markers(work) if merging else []
    harness = ([{"id": "merge-conflicts-resolved", "command": "harness: no git conflict marker left in the tree",
                 "exitCode": 1 if markers else 0, "seconds": 0, "stalled": False,
                 "output": ("conflict markers left:\n" + "\n".join(markers)) if markers else "none left"}]
               if merging else [])
    design = design_check.check(work)
    if design.get("applies"):
        harness.append({"id": "design-matches-product", "command": "harness: the app uses product/ux's tokens and colours",
                        "exitCode": 0 if design["ok"] else 1, "seconds": 0, "stalled": False,
                        "output": design_check.report(design)})
    conformance = app_templates.check(work, run=run)
    if not conformance.get("applies") and os.path.isdir(os.path.join(work, ux_themes.IN_TREE)):
        themed = design_check.check(work, root=ux_themes.IN_TREE)
        if themed.get("applies"):
            harness.append({"id": "design-matches-theme",
                            "command": f"harness: the app uses its UX theme's tokens ({ux_themes.in_tree(work).get('id')})",
                            "exitCode": 0 if themed["ok"] else 1, "seconds": 0, "stalled": False,
                            "output": design_check.report(themed).replace("product's design", "UX theme")})
    if conformance.get("applies"):
        harness.append({"id": app_templates.CHECK_ID, "command": f"harness: the app keeps to its template ({conformance.get('template')})",
                        "exitCode": 0 if conformance["ok"] else 1, "seconds": 0, "stalled": False,
                        "output": app_templates.report(conformance)})
    review = _mapping(_mapping(i.get("evaluation")).get("structured"))
    # "More work" is work a build does: an item that only serves QA's checks (a journey, a load test, a screen) is
    # never built (swarm/tasks.py qa_only_item), so it is no reason to put the measurement off to a next round that
    # will not come. Run face0176's round 13 was 9 of 9 green; its lead named three journey and load repairs, this
    # measurement was skipped for them, the decision dropped them as QA's, and the run, neither green on record nor
    # with anything to build, asked an approver for "rounds" at round 13 of 20 (2026-12-03).
    build_work = assigned_repairs(review)
    follows = t._last_measurement(work)
    # Already-dispatched workflows still ask for remeasurement. A named repair must land
    # before that tree can answer its checks, even if review also edited a producer.
    if build_work and stage in ("remeasure", "patch"):
        return done({**base, "results": None, "allGreen": False, "reused": False, "skipped": True,
                     "summary": "Repair assigned. Check its inputs after implementation."})
    targets = fix_targets.round_targets(run, work) if stage != "baseline" else None
    follows_targeted = any(r.get("fixTarget") for r in follows.get("results") or [])
    if follows.get("tree") and follows.get("tree") != tree and follows.get("results") is not None:
        rows = [_mapping(r) for r in _list(follows["results"])]
        previous = {**previous, "tree": follows["tree"], "results": rows,
                    "allGreen": bool(rows) and all(r.get("exitCode") == 0 for r in rows)}
        previous.setdefault("summary", "")
    granted = t._granted_since(run, work)
    # A pass an item's own check recorded on this tree since ``previous`` (own_check_tasks) is newer than it: then
    # the plan decides, and keeps every result of this tree (rules 3 and 3b), that pass among them.
    since = {str(_mapping(r).get("id")) for r in _list(follows.get("results"))
             if measure_plan.passed(_mapping(r)) and str(_mapping(r).get("ranOn") or "") == tree} \
        - {str(_mapping(r).get("id")) for r in _list(previous.get("results")) if measure_plan.passed(_mapping(r))}
    # A round of review findings only: no finding has a test selector of its own, so a check it must run needs a
    # targeted command, as in a repair (below).
    review_only = targets == []
    comparison = previous
    # A targeted pass cannot answer a full-build request, or a request for a different selector.
    if targets is not None or follows_targeted or any(r.get("fixTarget") for r in previous.get("results") or []):
        previous = {}
    reusable = measure_plan.reusable(previous, tree, granted)
    if reusable:
        from swarm import spec
        required = [c for c in spec.read_checks(work) if spec.build_runs(work, c)]
        if (verification.missing(required, previous.get("results") or [])
                or not verification.green(required, previous.get("results") or [])):
            reusable = False
            previous = {}
    if reusable and not since:
        rows = _list(previous.get("results"))
        # Run R009 already had seven passes on this tree. Keep those measurements and replace the old
        # scaffold verdict, including template-conforms when its only complaint was missing packaging.
        current_template = next((r for r in harness if r["id"] == app_templates.CHECK_ID), None)
        if current_template and current_template["exitCode"] and not any(r.get("id") == app_templates.CHECK_ID for r in rows):
            rows = [*rows, current_template]
            previous = t.measured_output(rows, **base, qa_only=previous.get("qaOnly"),
                                         shared_build=previous.get("sharedBuild"))
        if any(app_launch.legacy_gate(r) or (current_template and r.get("id") == app_templates.CHECK_ID
               and r.get("exitCode") != current_template["exitCode"]) for r in rows):
            rows = [current_template if current_template and r.get("id") == app_templates.CHECK_ID else r
                    for r in rows if not app_launch.legacy_gate(r)]
            previous = t.measured_output(rows, **base, qa_only=previous.get("qaOnly"),
                                         shared_build=previous.get("sharedBuild"))
        t._remember_measurement(work, tree, rows)
        return done({**base, **{k: previous.get(k) for k in ("results", "allGreen", "summary")}, "reused": True})
    if reusable:
        # A newer checkpoint invalidated whole-measurement reuse. The planner reads the clone's newer rows
        # through last below. Giving it the superseded result too would return reuse and no per-check decisions.
        previous = {}
    repair = os.path.isfile(os.path.join(work, fix_targets.REPAIR_MARKER))
    try:
        path = os.path.join(work, ".cc", "checks.json")
        if targets is not None and not os.path.isfile(path):
            checks = []  # a round of fixes in a tree with no registered checks: its targets are all it measures
        else:
            with open(path, encoding="utf-8") as fh:
                checks = [_mapping(c) for c in _list(json.load(fh)) if not app_launch.legacy_gate(_mapping(c))]
        if targets is not None:
            # A round of fixes measures EVERY check (the model's Measure: docs/MEASUREMENT.md): a target by its
            # targeted command, the rest by the round's rule (a pass with the same command carried, what failed or
            # changed run). Given its targets alone, the planner never saw the others: they left the measurement,
            # neither carried nor red, and runs were delivered on what was left. Fix run R014 was delivered with
            # a check its lead had rewritten and no measurement ran; builds R300, R020, R136 and
            # R281 with 2 to 19 checks unmeasured on the tree they delivered (2026-12-20).
            by_id = {str(c.get("id")): c for c in targets}
            ids = {str(c.get("id")) for c in checks}
            # In a repair, a check outside the targets is measured by its own single-test command when it has one;
            # published-head CI runs the repository's full checks (R021).
            checks = [by_id[str(c.get("id"))] if str(c.get("id")) in by_id
                      else (fix_targets.selected(c) if (repair or review_only) and fix_targets.runnable(fix_targets.selected(c))
                            else c)
                      for c in checks] + [c for cid, c in by_id.items() if cid not in ids]
        from swarm import spec as _spec_mod
        graph = measure_graph.read(work, checks, targeted=targets is not None) if stage != "baseline" else {}
        if graph:
            graph["commit"] = commit
        qa_only = [str(c.get("id")) for c in checks if not _spec_mod.build_runs(work, c)]
        checks = [c for c in checks if _spec_mod.build_runs(work, c)]
    except (OSError, ValueError) as e:
        return done({**base, "results": [], "allGreen": False, "summary": f"Invalid check or build definition: {e}",
                     "brief": "", "reused": False})
    # A repair never starts the formal suite (its spec gate skips TLC too): published-head CI and the build it repairs
    # own the spec. Any other round's measurement reports the spec's checks with the rest.
    kind = "none" if targets is not None and repair else str(i.get("specKind") or "none")
    spec_checks = t._spec_checks(kind, work)
    last = t._last_measurement(work)
    own = [_mapping(r) for r in _list(last.get("results"))]
    moved, changed_inputs = measure_graph.invalidation(work, tree, graph, [*checks, *spec_checks],
                                                        comparison, last)
    # Conductor snapshots a workflow at launch. Later rounds of old definitions still send
    # measure/remeasure after a worker upgrade. Apply the same scope without rewriting their history.
    number = str(i.get("round") or "")
    legacy_patch = stage == "remeasure" or (stage == "measure" and number.isdigit() and int(number) > 1)
    incremental = (stage == "patch" or legacy_patch or targets is not None
                   or not built_this_round(run, i.get("round"), work))
    decided = measure_plan.plan([*checks, *spec_checks], tree=tree, incremental=incremental,
                                after_review=targets is None and stage == "remeasure",
                                previous={"tree": previous.get("tree"),
                                          "results": None if previous.get("results") is None
                                          else [_mapping(r) for r in _list(previous.get("results"))]},
                                last={"tree": last.get("tree"), "results": own},
                                shared=t._measured_tree(tree), moved=moved, env_changed=granted,
                                changed_inputs=changed_inputs)["decisions"]
    spec_ids = {s["id"] for s in spec_checks}
    kept = [{**d["result"], "note": d["note"]} for cid, d in decided.items()
            if d["action"] != measure_plan.RUN and cid not in spec_ids]
    if stage == "baseline":
        known = [{**d["result"], "note": d["note"]} for d in decided.values()
                 if d["action"] not in (measure_plan.RUN, measure_plan.UNMEASURED)]
        waiting = [measure_plan.unmeasured(c, "not measured: the baseline runs no check; the delivery measurement runs it")
                   for c in [*checks, *spec_checks]
                   if decided[str(c.get("id"))]["action"] in (measure_plan.RUN, measure_plan.UNMEASURED)]
        results = [*known, *waiting, *harness]
        t._remember_measurement(work, tree, results)
        return done({**base, **t.measured_output(results, tree=tree, commit=commit, changes=changes, qa_only=qa_only)})
    first_ids = set(measure_plan.first(decided))
    later_ids = set(measure_plan.later(decided))
    if targets is not None and repair:
        # A check outside a repair's targets that must run and has no single-test command is not run as a suite:
        # it is red as "Test target unresolved", which says what would make it a target (the Measurement Policy). Only
        # in a repair run: a build's check runs as itself in every round (fix_targets.for_items).
        checks = [fix_targets.selected(c) if str(c.get("id")) in first_ids | later_ids and not c.get("fixTarget") else c
                  for c in checks]
    first = [c for c in checks if str(c.get("id")) in first_ids]
    later = [c for c in checks if str(c.get("id")) in later_ids]
    spec_decided = {s["id"]: decided[s["id"]] for s in spec_checks}
    if graph and "spec-conformance" not in first_ids | later_ids:
        graph["users"].pop("spec-conformance", None)
    spec_later = bool(spec_ids & later_ids)
    # Round 8 of R121 scheduled a worker solely to return two carried passes.
    # A missing spec still needs the check task to report the missing abstraction.
    spec_first = kind == "tla" and not spec_later and (not spec_ids or bool(spec_ids & first_ids))
    if spec_decided and not spec_first and not spec_later:
        kept.extend(_planned_spec(spec_decided))
    red_before = sorted({(str(_mapping(r).get("id")), str(_mapping(r).get("command")))
                         for r in [*_list(previous.get("results")), *own]
                         if _mapping(r).get("exitCode") not in (0, None) and not _mapping(r).get("stalled")
                         and _mapping(r).get("alone") is True})
    green_before = sorted({(str(_mapping(r).get("id")), str(_mapping(r).get("command")))
                           for r in [*_list(previous.get("results")), *own]
                           if _mapping(r).get("exitCode") == 0 and not _mapping(r).get("stalled")})
    # How each check failed last time, by its last line: the same failure again is the code's, not a clash with another
    # check, and running it again alone only doubles its time (run face0176's measure__3: two checks that waited 3.7
    # minutes for a stack and failed, then again alone, 6.2 more minutes, 2026-12-03).
    red_tails = {str(_mapping(r).get("id")): last_line(_mapping(r).get("output"))
                 for r in [*_list(previous.get("results")), *own]
                 if _mapping(r).get("exitCode") not in (0, None) and not _mapping(r).get("stalled")}
    grouped, alone = groups(work, first, spec=spec_first, prefix="check")
    state = {
        "done": False, "run": run, "tree": tree, "commit": commit, "changes": changes, "kind": kind,
        "targeted": targets is not None, "reviewOnly": review_only, "decided": decided, "kept": kept,
        "required": [{"id": c["id"], "command": c.get("command", "")} for c in checks],
        "harness": harness, "qaOnly": qa_only, "first": first, "later": later,
        "graph": graph, "firstAlone": alone, "specDecided": spec_decided, "specLater": spec_later,
        "redBefore": red_before, "greenBefore": green_before, "redTails": red_tails, "env": {}, "sharedBuild": None}
    tasks, inputs = (measure_graph.compile_fork(work, measurement, graph, grouped, [first[n - 1] for n in alone])
                     if graph else fork_inputs(work, measurement, grouped))
    # What the planner was given beside the results: a replay of this measurement needs both (scripts/replay_measurements.py).
    out = {"firstTasks": tasks, "firstInputs": inputs, "tree": tree, "incremental": incremental,
           "afterReview": stage == "remeasure", "moved": moved[:200], "changedInputs": changed_inputs,
           "summary": f"{len(first) + int(spec_first)} task(s) due now, {len(later) + int(spec_later)} held, {len(kept)} kept or carried"}
    if not graph and not state["targeted"] and (first or later):
        state["buildPlan"] = t._build_plan(work)
        if state["buildPlan"].get("error"):
            out["summary"] += f". Checks will build independently. {state['buildPlan']['error']}"
    state["forkOut"] = out
    write_state(work, measurement, state)
    return {"done": "no", **out}


def built_this_round(run: str, iteration, work: str) -> bool:
    """Whether the round just measured BUILT something: then everything without a pass on this tree runs once. A round
    of fixes re-tests only what failed, is new or changed (build, test everything once, then targeted fixes: the
    person's rule, 2026-11-30). Run face0016's seventh round was two repair items, and its measurement ran 15 checks
    as if they had built something (2026-12-02).

    An item is a fix when its kind says so (the lead's `fix`, the harness's `repair` for a red, the verification
    gate's `defect`) or when it names what it turns green (`fixes`): a lead writes any word as an item's kind. Run
    R147's round 2 was five items that each named the red checks they fixed, their kinds the names of their parts
    (`stdlib`, `tooling`, `compiler`), and its round 3 was the gate's two `defect` items. Both rounds were measured as
    if they had built something: with the measurements after the lead's reviews, the four measurements of the two
    rounds ran 174 checks where 47 had failed, were new or had changed (2026-12-03)."""
    t = _t()
    if not run:
        return False
    from common import blackboard as bb
    dispatched = [_mapping(f.get("data")).get("round") for f in bb.read_facts(run, kind=t.ROUND_KIND)]
    rounds = [int(r) for r in dispatched if str(r).lstrip("-").isdigit()]
    try:
        rnd = rounds[-1] if rounds else int(iteration)
    except (TypeError, ValueError):
        return False
    return round_built(run, rnd)


def round_built(run: str, rnd: int) -> bool:
    """Whether round ``rnd`` of ``run`` built something, from its board: an item reported in it that is not a fix."""
    t = _t()
    planned = {str(_mapping(x).get("id")): _mapping(x)
               for f in t._round_facts(run, rnd, t.ROUND_KIND) for x in _list(f.get("items"))}

    def fix(report: dict) -> bool:
        named = _list(planned.get(str(report.get("item")), {}).get("fixes"))
        return str(report.get("kind") or "") in FIX_KINDS or any(str(f).strip() for f in named)
    return any(not fix(_mapping(x)) for x in t._round_facts(run, rnd, t.REPORT_KIND))


FIX_KINDS = fix_targets.FIX_KINDS


# ─────────────────────────────── a fix's own checks ───────────────────────────────
# A fix is accepted on proof: the checks it names (`fixes`) run when its agent finishes, before its review, each a
# check_run task of the item (swarm_item.json `own_checks`). One still red sends the fix back with the check's output,
# and no review is spent on it; a pass is recorded for the tree it ran on, so the round's measurement keeps it (the
# same tree) or carries it (a round of fixes) and runs it once, not twice (the person's decision, 2026-12-03). Until
# then nothing ran as an item landed: run face0176 handed out repairs for the same three checks for nine rounds and
# $276, each accepted by a review that could not run the check, each found red a round later.
OWN_NONE = {"tasks": [], "inputs": {}, "ids": []}


def own_checks(work: str, item: dict, run: str = "") -> list[dict]:
    """The checks ``item`` names in ``fixes`` that a build runs (swarm/spec.py ``build_runs``): by id, and for a
    verification finding (`v1`) the check adopted for it (`verify-v1-...`). None for an item that names none."""
    return fix_targets.for_items(work, [item], run) if fix_targets.is_fix(item) else []


def own_check_tasks(work: str, item: dict, rnd: int, run: str = "") -> dict:
    """``{"tasks", "inputs", "ids"}`` for the item's FORK_JOIN_DYNAMIC: a check_run task per check of ``own_checks``
    (a build tool's checks one chain, as in a measurement), each optional: a check the harness cannot run stops no
    item, it only proves nothing. Empty for an item that fixes no check."""
    if item.get("workstreamChecks"):
        from swarm import coder
        checks = coder.check_set(work, item, run)
        workstream_groups = [{"ref": f"check_{_slug(item['id'])}_{n}", "checks": [{**c, "n": n}],
                   "workstream": item, "run": run} for n, c in enumerate(checks, 1)]
        tasks, inputs = _task_inputs(work, f"item-{_slug(item['id'])}-r{rnd}", workstream_groups)
        return {"tasks": tasks, "inputs": inputs, "ids": [c["id"] for c in checks]}
    checks = own_checks(work, item, run)
    if not checks:
        return dict(OWN_NONE)
    slug = _slug(str(_mapping(item).get("id")))
    grouped, alone = groups(work, checks, spec=False, prefix=f"own_{slug}")
    # A check that runs alone in a measurement (it fails beside others) is one task here too: an item runs few.
    grouped += [{"ref": f"own_{slug}_alone_{n}", "checks": [{"n": n, **checks[n - 1]}], "alone": True} for n in alone]
    tasks, inputs = fork_inputs(work, f"item-{slug}-r{int(rnd)}", grouped)
    for v in inputs.values():
        for e in ([v] if "group" in v else v.values()):   # a lane's chain holds one entry per check
            if isinstance(e, dict) and isinstance(e.get("group"), dict):
                e["group"]["own"] = True   # run_group: it runs on the working tree, not on a measurement's
                e["group"]["run"] = run
                e["group"]["owns"] = item.get("owns") or []
    return {"tasks": [{**t, "optional": True} for t in tasks], "inputs": inputs, "ids": [str(c.get("id")) for c in checks]}


def own_results(joined) -> list[dict]:
    """What the item's fork gathered: one result per check, in the order they were named."""
    by_n, _spec_rows = ran_in(joined)
    return [by_n[n] for n in sorted(by_n)]


def own_red(r: dict) -> bool:
    """The check gave its own failing answer: it ran to an exit code that is not 0, and was not stopped (stalled, far
    past its history, stopped by its step). A check the harness could not run proves nothing either way."""
    r = _mapping(r)
    if r.get("outcome"):
        return verification.repairable(r)
    return (r.get("exitCode") not in (0, None, "") and not r.get("stalled") and not r.get("overran")
            and not r.get("stoppedBy") and not r.get("qaOnly"))


def build(work: str, measurement: str) -> dict:
    """The app built once for every check, when ``.cc/build.json`` says how and there is a check to run."""
    from common import check_execution, test_budget
    from common.coding_agent import _tool_cache_env
    t = _t()
    state = read_state(work, measurement)
    if state.get("done") or state.get("graph") or state.get("targeted") or not (state.get("first") or state.get("later")):
        return {"built": False}
    if "targeted" not in state and state.get("run") and fix_targets.round_targets(state["run"], work) is not None:
        return {"built": False}
    env = {**check_execution.inherited_environment(_tool_cache_env(work)), **test_budget.HARNESS_ENV}
    from common import device_service as _devices
    if os.path.isfile(os.path.join(work, _devices.CLIENT_REL)):
        _devices._install_client(work)
    plan = state.get("buildPlan")
    if plan is None:
        plan = t._build_plan(work)
    if plan.get("command") and not plan.get("error") and state.get("run"):
        try:
            capabilities.require_repositories(state["run"], work, commands=[plan["command"]])
        except capabilities.RepositoryPermission as exc:
            if exc.pending:
                raise
            plan = {**plan, "error": str(exc)}
    built, record = t._shared_build(work, str(state.get("tree") or ""), env, check_execution, plan=plan)
    state.update(env=built, sharedBuild=record)
    write_state(work, measurement, state)
    return {"built": bool(record and record.get("ok")), "sharedBuild": record}


def _env(state: dict, work: str) -> dict:
    from common import check_execution, test_budget
    from common.coding_agent import _tool_cache_env
    return {**check_execution.inherited_environment(_tool_cache_env(work)), **test_budget.HARNESS_ENV,
            **_mapping(state.get("env"))}


def run_group(work: str, measurement: str, group: dict, *, stop_if=None, progress=None) -> list[dict]:
    """One fork task: its checks, one after another (one check, or a build tool's lane), or the TLA+ spec."""
    t = _t()
    state = read_state(work, measurement)
    env, tree = _env(state, work), str(state.get("tree") or "")
    if group.get("workstream"):
        from swarm import coder
        return coder.run_check_group(work, group, env, stop_if)
    # Tasks queued before a worker reload still hold the old broad command.
    repair = os.path.isfile(os.path.join(work, fix_targets.REPAIR_MARKER))
    if "targeted" not in state and state.get("run") and not group.get("own") and repair:
        targets = fix_targets.round_targets(state["run"], work)
        if targets is not None:
            by_id = {c["id"]: c for c in targets}
            if group.get("spec"):
                return [run_one(work, tree, env, fix_targets.selected({"id": "spec-conformance"}), alone=True)]
            group = {**group, "checks": [{**c, **by_id.get(c["id"], fix_targets.selected({"id": c["id"]}))}
                                         for c in group.get("checks") or []]}
    blocked_results = {}
    if group.get("own"):
        # An item's own check (own_check_tasks): no measurement committed this tree, so the check names what it runs
        # on. Its pass is recorded for that tree (run_one), and the round's measurement keeps or carries it.
        tree = git.working_tree(work)
        # Prep precedes the edit. In R121 the item added API startup to nine commands, then
        # its fork ran the nine old clients. Keep the fork's ids and order, resolve the commands now.
        queued = group.get("checks") or []
        item = {"fixes": [c["id"] for c in queued], "owns": group.get("owns") or []}
        current = {c["id"]: c for c in fix_targets.for_items(work, [item])}
        group = {**group, "checks": [{**current.get(c["id"], fix_targets.selected({"id": c["id"]})), "n": c["n"]}
                                     for c in queued]}
        from common import measure_plan
        prior = measure_plan.last_measurement(work).get("results") or []
        granted = t._granted_since(str(group.get("run") or ""), work)
        for c in group["checks"]:
            cached = next((r for r in prior if verification.reuse_blocker(r, c, tree, granted)), None)
            if cached:
                blocked_results[c["n"]] = {**cached, "reused": True, "seconds": 0}
    if group.get("spec"):
        results: list[dict] = []
        current = {"tree": tree, "stop_if": stop_if, "progress": progress}
        t._run_formal(results, current, work, env, _mapping(state.get("specDecided")))
        return results
    commit = ""
    if state.get("graph") and not group.get("own"):
        check, = group["checks"]
        graph = state["graph"]
        needs = graph["users"].get(check["id"], [])
        extra, why = measure_graph.environment(work, measurement, graph, needs)
        if why:
            return [{**measure_graph.blocked(check, why), "n": check["n"]}]
        env.update(extra)
        if needs and "app" not in needs:
            commit = state["commit"]
    run = group.get("run") or state.get("run")
    if run:
        for check in _list(group.get("checks")):
            if check["n"] in blocked_results:
                continue
            try:
                capabilities.require_repositories(run, work, commands=[check["command"]])
            except capabilities.RepositoryPermission as exc:
                if exc.pending:
                    raise
                blocked_results[check["n"]] = measure_graph.blocked(check, {"output": str(exc),
                                                                           "failedProducer": "dependencies"})
    if group.get("mode") and not blocked_results:
        return [run_alone(work, tree, env, group, stop_if=stop_if, commit=commit)]
    return [{**(blocked_results.get(c["n"]) or run_one(work, tree, env, c, alone=bool(group.get("alone")),
                                                      stop_if=stop_if, commit=commit)), "n": c["n"]}
            for c in _list(group.get("checks"))]


def alone_step(work: str, measurement: str, phase: str, joined) -> dict:
    """The alone chain after the first fork (``phase`` "first") or the held checks' fork ("later"): which checks run
    alone, as one chain of check_run tasks. A retried step answers as it did."""
    state = read_state(work, measurement)
    key = f"alone_{phase}"
    if state.get("done"):
        return {"aloneTasks": [], "aloneInputs": {}}
    if key in state:
        return state[key]
    ran, _spec = ran_in(joined)
    checks = _list(state.get(phase)) if phase == "first" or state.get("green", True) else []
    grouped = alone_groups(checks, ran, [int(n) for n in _list(state.get("firstAlone" if phase == "first" else "laterAlone"))],
                           {tuple(x) for x in _list(state.get("redBefore"))},
                           {tuple(x) for x in _list(state.get("greenBefore"))},
                           prefix=f"alone_{phase}", red_tails=_mapping(state.get("redTails")))
    prefix = "edit_" if "-edit-" in measurement else ""
    tasks, inputs = chain(work, measurement, grouped, f"{prefix}alone_{phase}_chain", "measure_alone_chain")
    out = {"aloneTasks": tasks, "aloneInputs": inputs, "alone": [g["checks"][0].get("id") for g in grouped]}
    state[key] = out
    write_state(work, measurement, state)
    return out


def settle(work: str, measurement: str, joined, *, alone=None) -> dict:
    """After the first fork: what must run alone, then whether the checks held back run (rule 6: only when everything
    in doubt passed). Returns the second fork's tasks, empty when nothing more runs."""
    from common import measure_plan
    from common import app_launch
    t = _t()
    state = read_state(work, measurement)
    if state.get("done"):
        return {"laterTasks": [], "laterInputs": {}}
    tree = str(state.get("tree") or "")
    ran, spec = ran_in(joined)
    alone_ran, _ = ran_in(alone)
    first = merged(_list(state.get("first")), ran, alone_ran)
    results = [*_list(state.get("kept")), *first]
    kind = str(state.get("kind") or "none")
    if kind == "openspec":
        t._run_openspec(results, {"tree": tree}, work)
    results += spec
    green = all(r.get("exitCode") == 0 for r in results if not app_launch.legacy_gate(r))
    decided = _mapping(state.get("decided"))
    settled = measure_plan.settle({**decided}, green)
    later = _list(state.get("later"))
    held = []
    if not green:
        held = [{**settled[str(c.get("id"))]["result"], "note": settled[str(c.get("id"))]["note"]} for c in later]
        later = []
    # R121: a carried proof can still leave a required replay. Only check_run executes it.
    run_spec = kind == "tla" and state.get("specLater")
    if run_spec:
        decisions = {k: settled[k] for k in state["specDecided"]}
        state["specDecided"] = decisions
        run_spec = any(d["action"] == measure_plan.RUN for d in decisions.values())
        if not run_spec:
            held.extend(_planned_spec(decisions))
    grouped, alone = groups(work, later, spec=bool(run_spec), prefix="later")
    state.update(firstResults=results, held=held, laterAlone=alone, green=green)
    write_state(work, measurement, state)
    graph = state.get("graph")
    tasks, inputs = (measure_graph.compile_fork(work, measurement, graph, grouped, [later[n - 1] for n in alone])
                     if graph else fork_inputs(work, measurement, grouped))
    return {"laterTasks": tasks, "laterInputs": inputs, "green": green,
            "summary": (f"{sum(1 for r in first if r.get('exitCode') == 0)}/{len(first)} passed"
                        + (f"; {len(later)} held check(s) run now" if later else ""))}


def finish(work: str, measurement: str, joined, *, stop_if=None, alone=None) -> dict:
    """Every result in the planner's order, the harness's checks and the screens with them; the clone's last
    measurement; the output the swarm reads (the same as swarm_measure's)."""
    from common import app_launch
    t = _t()
    state = read_state(work, measurement)
    if state.get("done"):
        final = _mapping(state.get("final"))
        if final.get("reused") and not final.get("brief"):
            # R143 handed its verifiers a blank summary when it reused all 29 passing checks.
            return {**final, "brief": t._brief(_list(final.get("results")))}
        return final
    tree = str(state.get("tree") or "")
    ran, spec = ran_in(joined)
    alone_ran, _ = ran_in(alone)
    later = merged(_list(state.get("later")), ran, alone_ran) if state.get("green", True) else []
    results = [*_list(state.get("firstResults")), *later, *spec, *_list(state.get("held")),
               *_list(state.get("harness"))]   # screens against their mocks are QA's (swarm/spec.py QA_NAMED)
    qa_only = list(_list(state.get("qaOnly")))
    # Only the planner can designate QA work. Refusal during a build is missing evidence.
    results = [verification.annotate(r) if r.get("qaOnly") else r for r in results if not app_launch.legacy_gate(r)]
    results.extend(verification.missing(state.get("required") or [], results))
    kept_ids = {str(r.get("id")) for r in _list(state.get("kept"))} | {str(r.get("id")) for r in _list(state.get("held"))}
    for r in results:
        if state.get("targeted"):
            r["fixTarget"] = True
        if str(r.get("id")) not in kept_ids and not r.get("carried"):
            r["ranOn"] = tree
    t._remember_measurement(work, tree, results)
    flaky = [{"id": r.get("id"), "command": r.get("command"), "tree": tree, "firstFailure": r.get("firstFailure")}
             for r in results if r.get("intermittent")]
    if flaky and state.get("run"):
        from common import blackboard as bb
        bb.post_fact(str(state["run"]), "harness", t.INTERMITTENT_KIND, {"checks": flaky})
    if state.get("graph"):
        state["sharedBuild"] = measure_graph.record(measure_graph.root(work, measurement), "app") or None
    out = t.measured_output(results, tree=tree, commit=str(state.get("commit") or ""), changes=str(state.get("changes") or ""),
                            qa_only=qa_only, shared_build=state.get("sharedBuild"))
    if state.get("reviewOnly") and not results:
        out.update(allGreen=True, summary="No executable repair targets. The required review skill judges these findings.")
    state.update(done=True, final=out)   # a retry of this step answers the same, running nothing again
    write_state(work, measurement, state)
    if state.get("graph"):
        from common import fs
        folder = measure_graph.root(work, measurement)
        measure_graph.retain(work, folder, state["graph"])
        fs.remove_tree(str(folder))
    return out


# ─────────────────────────────── the worker tasks ───────────────────────────────
def _watch(task):
    from common import task_watch
    return task_watch.Watch(getattr(task, "task_id", "") or "").start()


def _scope(task):
    patch = (task.input_data or {}).get("patch")
    if patch:
        if not re.fullmatch(r"(?:repair|edit)-[1-9][0-9]*", str(patch)):
            raise ValueError("Invalid repair checkpoint")
        return f"{task.workflow_instance_id}-{patch}"
    return str(task.workflow_instance_id or "")


@worker_task(task_definition_name="swarm_patch")
def swarm_patch(task):
    """Plan only missing evidence. Never release held suites or start a full measurement here."""
    i = task.input_data
    try:
        work, key = str(i["workdir"]), _scope(task)
        if not i.get("patch"):
            raise ValueError("Missing repair checkpoint")
        plan = prepare({**i, "stage": "patch"}, run=str(task.workflow_instance_id), measurement=key)
        state = read_state(work, key)
        if state.get("later") or state.get("specLater"):
            raise ValueError("Repair checks cannot schedule a held suite")
        # The two forks of one iteration share Conductor's reference namespace.
        # Keep IDs distinct even when the architect edits the same check that just failed.
        tasks, inputs = [], {}
        for entry in plan.get("firstTasks") or []:
            old = entry["taskReferenceName"]
            new = i["patch"].split("-")[0] + "_" + old
            tasks.append({**entry, "taskReferenceName": new})
            inputs[new] = plan["firstInputs"][old]
        return ok(task, {**plan, "firstTasks": tasks, "firstInputs": inputs,
                         "build": bool(plan.get("buildPlan", {}).get("command") and not state.get("done"))})
    except Exception as e:
        return fail(task, "swarm_patch", e)


@worker_task(task_definition_name="measure_prepare")
def measure_prepare(task):
    """Commit the shared tree, plan every check, and group the checks that run (docs/MEASUREMENT.md)."""
    i = task.input_data or {}
    try:
        out = prepare(i, run=str(i.get("run") or ""), measurement=str(task.workflow_instance_id or ""))
        return ok(task, out, [f"[measure_prepare] {out.get('summary') or ''}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "measure_prepare", e)


@worker_task(task_definition_name="measure_build")
def measure_build(task):
    """Build the app once for every check of this measurement (``.cc/build.json``), when there is one to run."""
    i = task.input_data or {}
    try:
        out = build(str(i["workdir"]), _scope(task))
        return ok(task, out, [f"[measure_build] {out}"])
    except capabilities.RepositoryPermission as exc:
        return wait(task, 10, {"progress": str(exc)}, [str(exc)])
    except Exception as e:  # noqa: BLE001
        return fail(task, "measure_build", e)


# Independent clients mostly wait for their services. Writers still share their build-tool lane.
@worker_task(task_definition_name="check_run", thread_count=polling.item_step_threads())
def check_run(task):
    """Run one check (or a build tool's lane of checks, or the TLA+ spec) on the measurement's committed tree."""
    i = task.input_data or {}
    watch = _watch(task)
    reporter = parent = None
    try:
        from swarm.verify import read_group
        group = read_group(i["group"]) if isinstance(i.get("group"), str) else _mapping(i.get("group"))
        if i.get("requiredReleases"):
            pending = [k for k, accepted in i["requiredReleases"].items() if accepted is not True]
            if pending:
                return ok(task, {"results":[],"deferredBy":pending})
        if group.get("workstream") and i.get("deferredBy"):
            # The prerequisite failed. No build, test or successful receipt.
            return ok(task, {"results": [], "deferredBy": i["deferredBy"]})
        if group.get("workstream") and group.get("producer"):
            from swarm import coder
            work = str(i["workdir"])
            return ok(task, coder.prepare(work, group, task.task_id, _env({}, work), watch.reason))
        if group.get("workstream") and i.get("prepared"):
            group = {**group, "prepared": i["prepared"]}
        if group.get("prepare"):
            work, measurement = str(i["workdir"]), str(i["measurement"])
            state = read_state(work, measurement)
            consumers = group.get("consumers")
            if consumers is None:
                # Older queued graphs did not transport demand. Recover it from the durable plan.
                phase = "later" if "firstResults" in state else "first"
                consumers = [c["id"] for c in state.get(phase, [])]
                if bool(state.get("specLater")) == (phase == "later"):
                    consumers.append("spec-conformance")
            out = measure_graph.materialize(work, measurement, state["graph"], group["prepare"],
                                            _env(state, work), watch.reason, consumers=consumers, run=state.get("run"))
            return ok(task, out)
        if group.get("spec") and not group.get("phase"):
            from swarm import spec_replay
            return spec_replay.resume_queued(task)
        if group.get("spec"):
            from common.progress import ProgressReporter
            reporter = ProgressReporter(task).start()
        if group.get("spec") and group.get("phase"):
            from swarm import spec_replay
            work, measurement = str(i["workdir"]), str(i["measurement"])
            state = read_state(work, measurement)
            if i.get("sourceTask"):
                from common import task_watch, conductor_config
                source = str(i["sourceTask"])
                if task_watch.ended_reason(conductor_config.api("GET", "/tasks/" + source)):
                    raise RuntimeError("Original measurement has ended")
                parent = task_watch.Watch(source).start()

            def stopped():
                return watch.reason() or (parent.reason() if parent else "")
            graph = state.get("graph") or {}
            needs = graph.get("users", {}).get("spec-conformance", [])
            if group["phase"] in ("proof", "proof_only", "fanout"):
                if group["phase"] == "fanout":
                    results = i["proof"]["results"]
                    current = {"tree": state["tree"], "replay": i["proof"].get("replay")}
                    if current["replay"]:
                        _, why = measure_graph.environment(work, measurement, graph, needs)
                        if why:
                            results.append(measure_graph.blocked({"id": "spec-conformance",
                                                                  "command": current.pop("replay")}, why))
                else:
                    results = []
                    current = {"tree": state["tree"], "forkReplay": True}
                    _t()._run_formal(results, current, work, _env(state, work), state["specDecided"])
                    if group["phase"] == "proof_only":
                        if not current.get("replay") and not stopped():
                            measure_graph.no_replay(work, measurement)
                        return ok(task, {"results": results, "replay": current.get("replay", "")})
                current.update(graph=graph, commit=state.get("commit"))
                return ok(task, spec_replay.prepare(work, measurement, results, current, i.get("sourceTask") or ""))
            if group["phase"] == "recover":
                extra, why = measure_graph.environment(work, measurement, graph, needs)
                if why or stopped():
                    return ok(task, {"attempted": False})
                return ok(task, spec_replay.recover(work, measurement, i.get("plan"), i.get("joined") or {},
                                                    {**_env(state, work), **extra}, stopped, reporter.update))
            if group["phase"] == "lane":
                extra, why = measure_graph.environment(work, measurement, graph, needs)
                if why:
                    return ok(task, {"index": group["index"], "stopped": why["output"], "stalled": False})
                return ok(task, spec_replay.lane(work, measurement, i["plan"], group["index"],
                                                 {**_env(state, work), **extra}, stopped, reporter.update))
            if group["phase"] == "verdict":
                return ok(task, spec_replay.verdict(work, measurement, i.get("plan"), i["results"],
                                                    i.get("joined") or {}, i.get("recovery")))
            raise ValueError("Unknown replay phase")
        results = run_group(str(i["workdir"]), str(i["measurement"]), group, stop_if=watch.reason,
                            progress=reporter.update if reporter else None)
        bad = [r for r in results if r.get("exitCode") != 0]
        return ok(task, {"results": results, "passed": not bad},
                  [f"[check_run] {r.get('id')}: " + ("stalled" if r.get("stalled") else f"exit {r.get('exitCode')}")
                   + f" in {float(r.get('seconds') or 0):.0f} s" for r in results])
    except capabilities.RepositoryPermission as exc:
        if exc.pending:
            return wait(task, 10, {"progress": str(exc), "reason": str(exc)}, [str(exc)])
        return ok(task, {"ok": False, "passed": False, "output": str(exc)}, [str(exc)])
    except Exception as e:  # noqa: BLE001
        return fail(task, "check_run", e)
    finally:
        if reporter:
            reporter.stop()
        if parent:
            parent.stop()
        watch.stop()


@worker_task(task_definition_name="measure_alone")
def measure_alone(task):
    """Which checks run alone now, one after another, each a check_run task of its own (alone_step)."""
    i = task.input_data or {}
    try:
        out = alone_step(str(i["workdir"]), _scope(task), str(i.get("phase") or "first"),
                         i.get("joined"))
        return ok(task, out, [f"[measure_alone] {len(out.get('alone') or [])} check(s) run alone, one after another: "
                              + ", ".join(str(x) for x in (out.get("alone") or [])[:12])])
    except Exception as e:  # noqa: BLE001
        return fail(task, "measure_alone", e)


@worker_task(task_definition_name="measure_settle")
def measure_settle(task):
    """The re-runs that must run alone, then whether the checks held back run."""
    i = task.input_data or {}
    try:
        out = settle(str(i["workdir"]), str(task.workflow_instance_id or ""), i.get("joined"),
                     alone=i.get("alone"))
        return ok(task, out, [f"[measure_settle] {out.get('summary') or ''}"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "measure_settle", e)


def evidence(work, context, out):
    out = {**out, "reds": [str(_mapping(r).get("id")) for r in _list(out.get("results"))
                           if _mapping(r).get("exitCode") != 0]}
    if context:
        from common import blackboard
        from swarm import verify
        reason = verify.review_reason(work, context, out)
        out.update(review="lead" if reason else "none",
                   reviewReason=reason or "Every item independently reviewed and the measured checks passed")
        blackboard.post_fact(context["run"], "harness", "round_review",
                             {"round": context["round"], "review": out["review"], "reason": out["reviewReason"],
                              "tree": out.get("tree")})
    return out


@worker_task(task_definition_name="measure_finish")
def measure_finish(task):
    """Every result, in the planner's order: the measurement's output."""
    i = task.input_data or {}
    watch = _watch(task)
    try:
        work, key = str(i["workdir"]), _scope(task)
        if i.get("patch"):
            if not read_state(work, key):
                raise ValueError("Missing repair checkpoint")
            remaining = settle(work, key, i.get("joined"), alone=i.get("alone"))
            if remaining.get("laterTasks"):
                raise ValueError("Unexpected held checks after repair")
        out = finish(work, key, {} if i.get("patch") else i.get("joined"), stop_if=watch.reason,
                     alone=None if i.get("patch") else i.get("alone"))
        out = evidence(str(i["workdir"]), _mapping(i.get("reviewContext")), out)
        green = sum(1 for r in _list(out.get("results")) if _mapping(r).get("exitCode") == 0)
        return ok(task, out, [f"[measure_finish] {green}/{len(_list(out.get('results')))} green"])
    except Exception as e:  # noqa: BLE001
        return fail(task, "measure_finish", e)
    finally:
        watch.stop()
        # Nothing in the tree runs once the measurement is over: the stacks its checks left up go (common/compose_sweep).
        from common import compose_sweep
        compose_sweep.sweep(str(i.get("workdir") or ""))

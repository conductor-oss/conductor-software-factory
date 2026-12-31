"""Conductor-visible conformance lanes. Each adapter owns its entire mutable checkout."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from contextlib import closing

from common import check_outcomes, conformance, csf_home, fs, polling, retrospective
from swarm import measure_graph


def workflow(ref, work, measurement, *, preproved=False):
    shared = {"sourceTask": "${workflow.input.sourceTask}", "workdir": "${workflow.input.workdir}", "measurement": "${workflow.input.measurement}"}

    def step(name, **params):
        return {"name": "check_run", "type": "SIMPLE", "taskReferenceName": name,
                "inputParameters": {**shared, "group": {"spec": True, "phase": name}, **params}}

    definition = {"name": "measure_spec", "version": 1, "schemaVersion": 2, "tasks": [
        ({**step("fanout", proof="${workflow.input.proof}"), "taskReferenceName": "proof"}
         if preproved else step("proof")),
        {"name": "fork", "taskReferenceName": "traces", "type": "FORK_JOIN_DYNAMIC",
         "dynamicForkTasksParam": "dynamicTasks", "dynamicForkTasksInputParamName": "dynamicTasksInput",
         "inputParameters": {"dynamicTasks": "${proof.output.tasks}", "dynamicTasksInput": "${proof.output.inputs}"}},
        {"name": "join", "taskReferenceName": "replayed", "type": "JOIN", "joinMode": "SYNC"},
        step("recover", plan="${proof.output.plan}", joined="${replayed.output}"),
        step("verdict", plan="${proof.output.plan}", results="${proof.output.results}",
             joined="${replayed.output}", recovery="${recover.output}")
    ], "outputParameters": {"results": "${verdict.output.results}", "passed": "${verdict.output.passed}"}}
    return [{"name": "measure_spec", "type": "SUB_WORKFLOW", "taskReferenceName": ref,
             "subWorkflowParam": {"name": "measure_spec", "workflowDefinition": definition}}], {
                 ref: {"workdir": work, "measurement": measurement, "sourceTask": ""}}


def _suite(work):
    return (Path(work) / ".cc/conformance/traces.json").read_bytes()


def _db(work, plan, *, reader=False):
    if len(plan["key"]) != 64 or any(x not in "0123456789abcdef" for x in plan["key"]):
        raise ValueError("Invalid replay key")
    folder = Path(work) / ".cc-cache/replay"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (plan["key"] + ".sqlite")
    if reader:
        # The watcher and trace loop share only this read connection.
        return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
    db = sqlite3.connect(path)
    # Lazily migrate plans already handed to Conductor before a fleet reload.
    db.execute("CREATE TABLE IF NOT EXISTS interruptions (measurement TEXT, isolated INTEGER, failure TEXT, "
               "PRIMARY KEY(measurement, isolated))")
    return db


def _policy(work, digest):
    # Share scheduling evidence across worktrees, never test results. Store no
    # checkout path, repository URL or adapter output outside the measurement.
    identity = retrospective.repo_key(work) + "\0" + digest
    return Path(csf_home.cache("replay-isolation")) / hashlib.sha256(identity.encode()).hexdigest()


def _incident(db, measurement, isolated=False):
    row = db.execute("SELECT failure FROM interruptions WHERE measurement=? AND isolated=?",
                     (measurement, int(isolated))).fetchone()
    return json.loads(row[0]) if row else None


def prepare(work, measurement, results, current, source=""):
    tasks, inputs, plan = [], {}, {}
    if current.get("replay"):
        # cf186a0a forked 18 copies of an ignored multi-GB output directory and
        # compiled the same packages in each. Never guess what a reset can share.
        why = measure_graph.replay_error(current.get("graph") or {})
        if why or not current.get("commit"):
            results.append(check_outcomes.annotate(dict(id="spec-conformance", command=current["replay"],
                exitCode=1, seconds=0, invalidCheck=True, output=why or "Replay requires the measured commit")))
            return dict(tasks=[], inputs={}, plan={}, results=results)
        try:
            data = _suite(work)
            suite = json.loads(data)
            if not suite.get("adapter"):
                raise ValueError("the spec names no adapter")
            total = len(suite["traces"])
            if not total:
                raise ValueError("empty trace suite")
        except (OSError, KeyError, ValueError, TypeError) as exc:
            results.append({"id": "spec-conformance", "command": current["replay"], "exitCode": 1,
                            "seconds": 0, "output": f"Invalid trace suite: {exc}"})
        else:
            width = min(total, polling.item_step_threads(), os.cpu_count() or 2)
            digest = hashlib.sha256(data).hexdigest()
            if _policy(work, digest).is_file():
                width = 1
            # Prior runners could accept absent observations as null.
            identity = "observations-v2:" + (current["tree"] or measurement) + ":" + current["replay"] + ":" + digest
            plan = dict(width=width, total=total, digest=digest, command=current["replay"],
                        key=hashlib.sha256(identity.encode()).hexdigest(), started=time.time())
            plan["commit"] = current["commit"]
            with closing(_db(work, plan)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS passed (n INTEGER PRIMARY KEY)")
                db.execute("CREATE TABLE IF NOT EXISTS errors (measurement TEXT, n INTEGER, failure TEXT, "
                           "PRIMARY KEY(measurement,n))")
                # A worker upgraded during a replay may already have a checkpoint
                # from the single-adapter runner. Keep only this exact tree and spec.
                old = Path(work) / ".cc-cache/conformance-progress.json"
                if old.is_file() and current["tree"]:
                    try:
                        saved = json.loads(old.read_text())
                        if saved.get("of") == current["tree"] + ":" + current["replay"]:
                            db.executemany("INSERT OR IGNORE INTO passed VALUES (?)",
                                           [(n,) for n in saved["passed"] if type(n) is int and 0 <= n < total])
                    except (OSError, KeyError, TypeError, ValueError):
                        pass
            for index in range(width):
                name = f"trace_lane_{index + 1}"
                tasks.append({"name": "check_run", "taskReferenceName": name, "type": "SIMPLE"})
                inputs[name] = dict(workdir=work, measurement=measurement, plan=plan, sourceTask=source,
                                    group=dict(spec=True, phase="lane", index=index))
    return dict(tasks=tasks, inputs=inputs, plan=plan, results=results)


def _errors(db, measurement):
    return [json.loads(row[0]) for row in db.execute(
        "SELECT failure FROM errors WHERE measurement=? ORDER BY n", (measurement,))]


def checkout(work, dest, plan):
    """Never copy ignored worktree outputs, Git metadata or a mutable tool cache."""
    measure_graph.checkout(work, dest, plan["commit"])
    traces = Path(dest, ".cc/conformance/traces.json")
    traces.parent.mkdir(parents=True, exist_ok=True)
    if not traces.resolve().is_relative_to(Path(dest).resolve()):
        raise ValueError("Trace suite outside private checkout")
    traces.write_bytes(_suite(work))
    return dest


def lane(work, measurement, plan, index, env, stop, progress, *, retry=None):
    if not plan.get("commit"):  # already queued by an older worker
        return dict(index=index, checked=0, stopped=measure_graph.replay_error({}), stalled=False)
    # cf186a0a: an old attempt and its redelivery can both see an unfinished
    # trace. Serialize only the same lane of the same measurement. Take the
    # checkpoint snapshot *after* acquisition, including for isolated recovery.
    folder = Path(work) / ".cc-cache/replay"
    folder.mkdir(parents=True, exist_ok=True)
    slot = "recover" if retry is not None else str(index)
    key = hashlib.sha256(json.dumps([measurement, plan["key"], slot]).encode()).hexdigest()
    with (folder / (key + ".lock")).open("a") as lock, closing(_db(work, plan)) as db:
        while True:
            if reason := stop():
                return dict(index=index, checked=0, stopped=reason, stalled=False)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(0.2)
        seen = {row[0] for row in db.execute("SELECT n FROM passed UNION SELECT n FROM errors WHERE measurement=?",
                                             (measurement,))}
        todo = [n for n in range(index, plan["total"], plan["width"]) if n not in seen]
        if retry is not None:
            todo = [n for n in range(plan["total"]) if n not in seen]
            if retry in todo:
                todo.remove(retry)
                todo.insert(0, retry)
        checked = 0

        def blocked(connection):
            return _incident(connection, measurement, retry is not None)

        def full():
            return db.execute("SELECT count(*) FROM errors WHERE measurement=?", (measurement,)).fetchone()[0] >= conformance.MAX_DIVERGING

        def checkpoint(n, failure):
            nonlocal checked
            if stop():
                return False
            with db:
                db.execute("BEGIN IMMEDIATE")
                if full() or blocked(db):
                    return False
                if conformance.obstruction(failure):
                    db.execute("INSERT INTO interruptions VALUES (?,?,?)",
                               (measurement, int(retry is not None), json.dumps(dict(failure, trace=n))))
                    return False
                if failure:
                    db.execute("INSERT OR IGNORE INTO errors VALUES (?,?,?)",
                               (measurement, n, json.dumps(dict(failure, trace=n))))
                else:
                    db.execute("INSERT OR IGNORE INTO passed VALUES (?)", (n,))
                checked += 1
                return not full()

        result = {"stopped": stop() or ""}
        if todo and not full() and not blocked(db) and not result["stopped"]:
            directory = tempfile.mkdtemp(prefix="csf-replay-", dir=os.path.dirname(os.path.abspath(work)))
            try:
                copy = checkout(work, os.path.join(directory, "tree"), plan)
                if hashlib.sha256(_suite(copy)).hexdigest() != plan["digest"]:
                    raise RuntimeError("Trace suite changed after the proof")
                if os.path.isfile(os.path.join(copy, ".git")):
                    raise RuntimeError("Replay needs an independent checkout, not a linked Git index")
                isolated = measure_graph.isolate(env, work, copy)
                # The command watchdog runs on another thread. Use a separate
                # connection there, and also check between traces in this lane.
                def halt():
                    reason = stop()
                    if reason:
                        return reason
                    if blocked(reader):
                        return "replay interrupted"
                    if reader.execute("SELECT count(*) FROM errors WHERE measurement=?",
                                      (measurement,)).fetchone()[0] >= conformance.MAX_DIVERGING:
                        return "divergence limit"
                    return ""

                try:
                    with closing(_db(work, plan, reader=True)) as reader:
                        result = conformance.run(copy, env=isolated, should_stop=halt, progress=progress,
                                                 indices=todo, checkpoint=checkpoint)
                except OSError as exc:
                    checkpoint(todo[0], dict(step=0, action="adapter", what="adapter", expected="ok",
                                             actual=str(exc), fatal=True, path=[]))
                if result.get("stopped") in ("replay interrupted", "divergence limit"):
                    result["stopped"] = ""
                if stop():
                    result["stopped"] = stop()
            finally:
                fs.remove_tree(directory)
        return dict(index=index, checked=checked, stopped=result.get("stopped") or "",
                    stalled=bool(result.get("stalled")), seconds=result.get("seconds", 0))


def recover(work, measurement, plan, joined, env, stop, progress):
    """One visible attempt with exclusive replay resources. Never retry an assertion."""
    if not plan or plan["width"] <= 1 or stop() or len(joined) != plan["width"]:
        return {"attempted": False}
    if any(x.get("stopped") or x.get("stalled") for x in joined.values()):
        return {"attempted": False}
    with closing(_db(work, plan)) as db:
        first = _incident(db, measurement)
        if conformance.obstruction(first) != "timeout" or _errors(db, measurement):
            return {"attempted": False}
    result = lane(work, measurement, plan, 0, env, stop, progress, retry=first["trace"])
    return {"attempted": True, **result}


def verdict(work, measurement, plan, results, joined, recovery=None):
    if plan:
        lanes = list(joined.values())
        if sorted(x["index"] for x in lanes) != list(range(plan["width"])):
            raise RuntimeError("Missing or duplicate trace lane")
        with closing(_db(work, plan)) as db:
            passed = db.execute("SELECT count(*) FROM passed WHERE n>=0 AND n<?", (plan["total"],)).fetchone()[0]
            errors = _errors(db, measurement)
            first = _incident(db, measurement)
            retried = bool(first and recovery and recovery.get("attempted"))
            incident = _incident(db, measurement, True) if retried else first
        total = plan["total"]
        attempts = lanes + ([recovery] if retried else [])
        stopped = next((x["stopped"] for x in attempts if x["stopped"]), "")
        stalled = any(x["stalled"] for x in attempts)
        if passed + len(errors) < total and len(errors) < conformance.MAX_DIVERGING and not stopped and not incident:
            stopped = "missing trace results"
        interrupted = bool(stopped or stalled) and len(errors) < conformance.MAX_DIVERGING
        unique = {}
        for failure in sorted(errors, key=lambda x: (not x.get("fatal"), len(x["path"]), x["trace"])):
            unique.setdefault((failure["action"], failure["what"]), failure)
        summary = f"{passed} of {total} traces conform, {len(errors)} diverged across {len(lanes)} lanes"
        if passed + len(errors) < total:
            summary += f", {total - passed - len(errors)} not replayed"
        if stopped:
            summary += f" ({stopped})"
        complete = passed == total and total > 0 and not (errors or incident or stopped or stalled)
        if retried:
            summary += f"; isolated replay after trace {first['trace'] + 1} timed out"
            if complete:
                marker = _policy(work, plan["digest"])
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.touch()
        if incident:
            summary += f"; adapter blocked at trace {incident['trace'] + 1}: " + conformance._describe(incident)
        row = {"id": "spec-conformance", "command": plan["command"],
                        "exitCode": 0 if complete else 1,
                        "seconds": round(time.time() - plan["started"], 1), "stalled": stalled,
                        **({"unmeasured": True, "stoppedBy": stopped} if interrupted else {}),
                        "output": conformance.report(dict(summary=summary,
                            mismatches=list(unique.values())[:conformance.MAX_REPORTED]))[:3000]}
        if incident:
            row = check_outcomes.annotate({**row, "replayBlocker": conformance.obstruction(incident)})
        if retried:
            row["firstFailure"] = conformance._describe(first)
            row["intermittent"] = complete
        results.append(row)
    return dict(results=results, passed=check_outcomes.green([], results))


def resume_queued(task):
    """Lift a pre-upgrade check_spec into the same graph on redelivery.

    A persisted SIMPLE task cannot turn into a fork. Its callback releases the
    slot while the graph runs on its original domain. Reuse it after a crash.
    """
    from common import conductor_config, results
    from urllib.parse import quote

    api = conductor_config.api
    inputs = task.input_data
    key = "replay-" + str(task.task_id)
    execution = (task.output_data or {}).get("replayWorkflow")
    if not execution:
        found = api("GET", "/workflow/measure_spec/correlated/" + quote(key, safe="") + "?includeClosed=true")
        if found:
            execution = found[0]["workflowId"]
        else:
            tasks, values = workflow("spec", inputs["workdir"], inputs["measurement"])
            definition = tasks[0]["subWorkflowParam"]["workflowDefinition"]
            execution = api("POST", "/workflow", {
                "name": "measure_spec", "workflowDef": definition,
                "correlationId": key, "idempotencyKey": key, "idempotencyStrategy": "RETURN_EXISTING",
                "taskToDomain": {"*": task.domain} if task.domain else {},
                "input": {**values["spec"], "sourceTask": task.task_id}})
    wf = api("GET", "/workflow/" + quote(execution, safe="") + "?includeTasks=false")
    if wf["status"] == "COMPLETED":
        output = wf.get("output") or {}
        if not output.get("results"):
            raise RuntimeError("Replay completed without a measurement verdict")
        return results.ok(task, {**output, "replayWorkflow": execution})
    if wf["status"] not in ("RUNNING", "PAUSED"):
        raise RuntimeError(f"Replay {execution} ended {wf['status']}")
    return results.wait(task, 5, {"replayWorkflow": execution, "progress": f"Parallel replay in {execution}"})

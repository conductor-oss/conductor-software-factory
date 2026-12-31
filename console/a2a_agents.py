"""Factory authentication, launch policy and result projection for Conductor native A2A."""

import fcntl
import hashlib
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path

import catalog
from console import a2a_inputs
from common import actors, csf_home, factory_db, turn_history, worker_domain

AGENTS = {"build": worker_domain.BUILD, "qa": "qa", "product": "product",
          "deploy": "deploy", "chores": "chore", "review": "pr_review"}
CARD = "/.well-known/agent-card.json"
RUN_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
RESULT_FIELDS = ("verdict", "outcome", "verificationStatus", "summary", "report", "delivered", "branch", "head", "spendUsd",
                 "pullRequest", "url", "revision", "exitCode", "reviewUrl", "publicationState", "event", "costUsd")
NATIVE = "/a2a/workflow/"
START_AGENT = "factory_a2a_start"


@contextmanager
def _message_lock(key):
    if factory_db.dsn():
        with factory_db.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
            yield
    else:
        folder = csf_home.home() / "a2a-locks"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / key[-2:]).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield


def _native(call, workflow, method, params, **connection):
    status, body = call("POST", NATIVE + workflow,
                        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, **connection)
    if status != 200 or not isinstance(body, dict):
        raise RpcError(-32603, "Conductor native A2A is unavailable.")
    if "error" in body:
        code = (body["error"] or {}).get("code")
        if code == -32001:
            raise RpcError(code, "Task not found.")
        raise RpcError(-32603, "Conductor could not complete the A2A request.")
    result = body.get("result")
    if not isinstance(result, dict) or not RUN_ID.fullmatch(str(result.get("id", ""))):
        raise RpcError(-32603, "Conductor returned an invalid A2A task.")
    return result


def _data(task):
    for artifact in task.get("artifacts") or []:
        for part in artifact.get("parts") or []:
            if part.get("kind") == "data" and isinstance(part.get("data"), dict):
                return part["data"]
    return {}


def start_once(start, author, payload, call, **connection):
    # Native sends have no taskToDomain field. The START_WORKFLOW system task carries the
    # factory's validated launch input and domain to a normal, top-level factory execution.
    # Preserve the build idempotency namespace across the cutover. Retrying an
    # old message must return its original execution, never start a second build.
    build = start["name"] in worker_domain.BUILD_TYPES
    identity = "swarm" if build else start["name"]
    digest = hashlib.sha256(json.dumps([author, identity, payload["a2aMessageId"]]).encode()).hexdigest()
    key = "a2a-" + digest
    with _message_lock(key):
        # Recover both legacy and native submissions, even after a lost HTTP response.
        names = worker_domain.BUILD_TYPES if build else (start["name"],)
        for name in (*names, START_AGENT):
            path = f"/workflow/{name}/correlated/{key}?includeClosed=true&includeTasks=false"
            status, runs = call("GET", path, **connection)
            if status != 200 or not isinstance(runs, list):
                return 503, {"error": "Could not check for a previous submission."}
            existing = next((r["workflowId"] for r in runs if r.get("correlationId") == key and r.get("workflowId")), None)
            if existing:
                if name != START_AGENT:
                    return 200, existing
                break
        settings = dict(start["input"])
        if payload.get("a2aTurnHistory"):
            settings["a2aTurnHistory"] = True
        if payload.get("a2aContextId"):
            settings["a2aContextId"] = payload["a2aContextId"]
        try:
            if existing:
                task = _native(call, START_AGENT, "tasks/get", {"id": existing}, **connection)
            else:
                # factory_a2a_start does not admit swarm_coder_v3 yet, so these builds still use swarm_coder.
                data = {"agent": "swarm_coder" if build else start["name"], "settings": settings, "domains": start.get("taskToDomain", {})}
                message = {"kind": "message", "role": "user", "messageId": key, "contextId": key,
                           "parts": [{"kind": "data", "data": data}]}
                task = _native(call, START_AGENT, "message/send", {"message": message}, **connection)
            while task["status"]["state"] in ("submitted", "working"):
                time.sleep(0.2)
                task = _native(call, START_AGENT, "tasks/get", {"id": task["id"]}, **connection)
            run = _data(task).get("run")
            if task["status"]["state"] == "completed" and isinstance(run, str) and RUN_ID.fullmatch(run):
                return 200, run
            return 503, {"error": "Conductor could not dispatch the factory run."}
        except RpcError as exc:
            return 503, {"error": str(exc)}


def discover(origin, path, call):
    if path.rstrip("/") == "/a2a":
        return 200, {name: f"{origin}/a2a/{name}{CARD}" for name in AGENTS}
    name = path.removeprefix("/a2a/").removesuffix(CARD)
    if name not in AGENTS or path != f"/a2a/{name}{CARD}":
        return 404, {"error": "Unknown agent card."}
    status, card = call("GET", NATIVE + AGENTS[name] + CARD)
    if status != 200 or not isinstance(card, dict) or not card.get("protocolVersion"):
        return 503, {"error": "Conductor native A2A is unavailable."}
    spec = catalog.CATALOG[AGENTS[name]]
    schema, requirements = a2a_inputs.contract(AGENTS[name])
    example = a2a_inputs.EXAMPLES[AGENTS[name]]
    endpoint = f"{origin}/a2a/{name}"
    extension = {"uri": a2a_inputs.EXTENSION, "required": False,
                 "description": "JSON Schema for the merged launch fields. Send these as a data part, or use a text part naming the target and the work.",
                 "params": {"inputSchema": schema, "messageSchema": a2a_inputs.message_schema(),
                            "conductorInput": {"agentType": "a2a", "agentUrl": endpoint, "text": example},
                            "messageSendParams": {"message": {"kind": "message", "role": "user", "messageId": "your-unique-id",
                                                               "parts": [{"kind": "text", "text": example}]}}}}
    card.update(url=f"{origin}/a2a/{name}", name=f"Software Factory · {name.title()}",
                provider={"organization": "Software Factory", "url": origin},
                defaultInputModes=["text/plain", "application/json"],
                defaultOutputModes=["application/json"], capabilities={"streaming": False, "pushNotifications": False, "extensions": [extension, {
                    "uri": turn_history.URI, "required": False,
                    "description": "Ordered, resumable user-visible turns and tool events",
                    "params": {"pageSize": turn_history.PAGE}}]},
                securitySchemes={"factory": {"type": "http", "scheme": "bearer"}}, security=[{"factory": []}])
    for skill in card.get("skills", []):
        skill.update(id=name, name=spec.action, description=f"{spec.blurb} {requirements} Plain text can supply the target and brief. See capabilities.extensions for the input schema.",
                     examples=[example],
                     inputModes=card["defaultInputModes"], outputModes=card["defaultOutputModes"])
    return 200, card


class RpcError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _launch_request(name, params):
    config = params.get("configuration", {})
    msg = params.get("message")
    if not isinstance(config, dict) or not isinstance(msg, dict):
        raise RpcError(-32602, "Expected a message and an optional configuration object.")
    if config.get("blocking") or config.get("pushNotificationConfig"):
        raise RpcError(-32004, "Factory runs use polling. Send a nonblocking request and call tasks/get.")
    modes = config.get("acceptedOutputModes")
    if modes and (not isinstance(modes, list) or "application/json" not in modes):
        raise RpcError(-32005, "Request application/json output.")
    if (msg.get("role") != "user" or msg.get("kind") != "message" or
            not isinstance(msg.get("messageId"), str) or not msg["messageId"].strip() or
            not isinstance(msg.get("parts"), list) or not msg["parts"]):
        raise RpcError(-32602, "Supply a user message with a messageId and at least one part.")
    if msg.get("taskId") or msg.get("referenceTaskIds"):
        raise RpcError(-32004, "Each message starts one run. Use the console for follow-ups.")
    context = msg.get("contextId", "")
    if not isinstance(context, str):
        raise RpcError(-32602, "contextId must be a string.")
    workflow = AGENTS[name]
    fields = {"worker", *(f.name for f in catalog.CATALOG[workflow].fields)}
    values, text = {}, []
    for part in msg["parts"]:
        if isinstance(part, dict) and part.get("kind") == "text" and isinstance(part.get("text"), str):
            text.append(part["text"])
        elif isinstance(part, dict) and part.get("kind") == "data" and isinstance(part.get("data"), dict):
            data = part["data"]
            if data.keys() - fields or data.keys() & values.keys():
                raise RpcError(-32602, "Use unique launch form fields for this agent in the data part.")
            values.update(data)
        else:
            raise RpcError(-32005, "Use text or structured launch form data.")
    if text:
        try:
            a2a_inputs.apply_text(workflow, "\n".join(text), values)
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from None
    return {"workflow": workflow, "worker": values.pop("worker", ""), "values": values, "a2aMessageId": msg["messageId"], "a2aContextId": context}


# A tool receipt may contain a command, arguments, or model prose. Only emit known
# tool names. Never copy a receipt, prompt, or arbitrary tool payload into a caller's log.
_TOOLS = {"Read", "Write", "Edit", "Bash", "Glob", "Grep", "StructuredOutput", "view_file",
          "run_command", "exec_command", "apply_patch", "read_file", "write_file", "search_files"}


def _tool_name(receipt):
    words = receipt.split(None, 1) if isinstance(receipt, str) else []
    return words[0] if words and words[0] in _TOOLS else "tool"


def _active_progress(run, lookup):
    import live
    import swarm_state

    # Follow active children only. A long build can have hundreds of closed item
    # workflows. The polling response is a snapshot, with bounded fan-out.
    pending, seen, lines = [run], set(), []
    while pending and len(seen) < 8 and len(lines) < 4:
        wid = pending.pop(0)
        if wid in seen:
            continue
        seen.add(wid)
        status, wf = lookup("GET", f"/workflow/{wid}?includeTasks=true")
        if status != 200 or not isinstance(wf, dict):
            continue
        if wf.get("status") == "PAUSED":
            lines.append("Workflow paused")
            continue
        for task in reversed(wf.get("tasks") or []):
            if task.get("status") not in ("SCHEDULED", "IN_PROGRESS"):
                continue
            kind = task.get("taskType", "")
            if kind == "SUB_WORKFLOW":
                child = task.get("subWorkflowId", "")
                if RUN_ID.fullmatch(child or ""):
                    pending.append(child)
                continue
            if kind in live._CONTROL:
                continue
            inputs, output = task.get("inputData") or {}, task.get("outputData") or {}
            label = live.ROLES.get(inputs.get("templateKey")) or kind.replace("_", " ")
            state = "Running" if task.get("startTime") else "Queued"
            line = f"{state} · {label}"
            turns = output.get("turns") or []
            recent = []
            for turn in turns[-4:]:
                for tool in turn.get("tools") or []:
                    recent.append(_tool_name(tool))
                if turn.get("commands") and not turn.get("tools"):
                    recent.append("shell")
            if recent:
                line += " · " + ", ".join(recent[-4:])
            elif kind in ("chore_lead", "chore_run"):
                if (inputs.get("plan") or {}).get("command"):
                    line += " · shell command"
                elif task.get("startTime"):
                    activity = swarm_state._activity([wid])
                    if activity:
                        line += " · " + _tool_name(activity[0]["tool"])
            for field, unit in (("toolCalls", "tool calls"), ("numTurns", "turns")):
                if type(output.get(field)) is int:
                    line += f" · {output[field]} {unit}"
            lines.append(line)
            if len(lines) == 4:
                break
    return "\n".join(lines) or "Waiting for the next workflow step"


def _present(name, task, wf, origin, lookup):
    run = task["id"]
    prefix = {"build": "", "chores": "chore/"}.get(name, name + "/")
    url = f"{origin}/#/{prefix}run/{run}"
    # Conductor emits data artifacts on completion. Failed or stopped runs can still have a partial report.
    output = _data(task) or wf.get("output") or {}
    state = task["status"]["state"]
    if state == "completed" and name != "qa" and (output.get("delivered") is False or
                                     output.get("outcome") in ("Command failed", "Chore incomplete")):
        state = "failed"
    # Native status messages can contain internal failure details, and its data artifact contains
    # the full workflow output. Publish only the factory result contract.
    result = {"id": run, "kind": task["kind"], "contextId": (wf.get("input") or {}).get("a2aContextId") or run,
              "status": {"state": state}, "metadata": {"consoleUrl": url, "workflowStatus": wf.get("status")}}
    if state in ("submitted", "working"):
        try:
            text = _active_progress(run, lookup)
        except Exception as exc:
            # Conductor may cancel a remote task after repeated poll errors. Optional
            # telemetry must not turn a healthy native task status into an RPC failure.
            logging.getLogger(__name__).warning("Progress unavailable for %s (%s)", run, type(exc).__name__)
            text = "Factory run in progress"
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        result["status"]["message"] = {"kind": "message", "role": "agent", "messageId": f"{run}-{digest}",
                                       "taskId": run, "contextId": result["contextId"],
                                       "parts": [{"kind": "text", "text": text}]}
    if state in ("completed", "failed", "canceled"):
        fields = {k: output[k] for k in RESULT_FIELDS if k in output}
        result["artifacts"] = [{"artifactId": run, "name": "Run result",
                                "parts": [{"kind": "data", "data": {"consoleUrl": url, **fields}}]}]
    return result


def _load(name, run, author, lookup):
    if not isinstance(run, str) or not RUN_ID.fullmatch(run) or not actors.can_change(author, run):
        raise RpcError(-32001, "Task not found.")
    status, wf = lookup("GET", f"/workflow/{run}?includeTasks=false")
    if status == 404:
        raise RpcError(-32001, "Task not found.")
    if status != 200 or not isinstance(wf, dict):
        raise RpcError(-32603, "Conductor could not read the task.")
    if worker_domain.launch_name(wf.get("workflowType") or wf.get("workflowName")) != AGENTS[name] or wf.get("parentWorkflowId"):
        raise RpcError(-32001, "Task not found.")
    return wf


def rpc(name, body, author, origin, post, lookup):
    request_id = None
    try:
        try:
            req = json.loads(body)
        except (ValueError, UnicodeError):
            raise RpcError(-32700, "Invalid JSON.") from None
        if (not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or
                type(req.get("id")) not in (str, int) or not isinstance(req.get("method"), str)):
            raise RpcError(-32600, "Expected a JSON-RPC 2.0 request with an id.")
        request_id, method = req["id"], req["method"]
        params = req.get("params")
        if not isinstance(params, dict):
            raise RpcError(-32602, "Expected an object for params.")
        options = params.get("configuration", {}) if method == "message/send" else params
        source = params.get("message", {}) if method == "message/send" else params
        if not isinstance(source, dict) or not isinstance(options, dict) or not isinstance(source.get("metadata", {}), dict):
            raise RpcError(-32602, "Invalid message or metadata.")
        detail = source.get("metadata", {}).get(turn_history.URI)
        after = None
        if detail is not None:
            if not isinstance(detail, dict):
                raise RpcError(-32602, "Expected turn-history options.")
            after = detail.get("after", 0)
            if type(after) is not int or not 0 <= after < 2**63 or (method == "message/send" and after):
                raise RpcError(-32602, "Invalid turn-history cursor.")
        length = options.get("historyLength", 0)
        if type(length) is not int or length < 0:
            raise RpcError(-32602, "historyLength must be a nonnegative integer.")
        if method == "message/send":
            payload = _launch_request(name, params)
            if after is not None:
                payload["a2aTurnHistory"] = True
            status, result = post("/api/launch", payload)
            if status != 200:
                raise RpcError(-32603 if result.get("unavailable") else -32602, result.get("error", "Launch refused."))
            run = result["run"]
        elif method in ("tasks/get", "tasks/cancel"):
            run = params.get("id")
        else:
            raise RpcError(-32601, "Method not found.")
        wf = _load(name, run, author, lookup)
        if method == "tasks/cancel" and wf.get("status") not in ("RUNNING", "PAUSED"):
            raise RpcError(-32002, "Only active runs can be canceled.")
        native_method = "tasks/cancel" if method == "tasks/cancel" else "tasks/get"
        if (wf.get("workflowType") or wf.get("workflowName")) == "swarm":
            # The retired agent has no native card. Existing, ownership-checked
            # task IDs must still return their result on a message redelivery.
            state = {"COMPLETED": "completed", "TERMINATED": "canceled",
                     "RUNNING": "working", "PAUSED": "working"}.get(wf.get("status"), "failed")
            if method == "tasks/cancel":
                status, _ = lookup("DELETE", f"/workflow/{run}?reason=Canceled%20through%20A2A")
                if status not in (200, 204):
                    raise RpcError(-32603, "Conductor could not cancel the task.")
                state = "canceled"
            task = {"kind": "task", "id": run, "status": {"state": state}}
        else:
            task = _native(lookup, AGENTS[name], native_method, {"id": run})
        if task["id"] != run:
            raise RpcError(-32603, "Conductor returned a different task.")
        if method == "tasks/cancel" and task["status"]["state"] == "canceled":
            import board
            body = board.termination_retrospective(run, wf, f"terminated by {author}: Canceled through A2A")
            status, _ = lookup("POST", "/workflow", body)
            if status != 200:
                logging.getLogger(__name__).warning("Retrospective start failed for canceled run %s", run)
            wf = {**wf, "status": "TERMINATED"}
        result = _present(name, task, wf, origin, lookup)
        traced = (wf.get("input") or {}).get("a2aTurnHistory") is True
        if after is not None:
            if not traced:
                raise RpcError(-32602, "This task was started without turn history.")
            result["metadata"][turn_history.URI] = turn_history.page(run, after)
        if length and traced:
            events = turn_history.page(run, limit=min(length, turn_history.PAGE))["events"]
            result["history"] = [{"kind": "message", "role": "agent", "taskId": run, "contextId": result["contextId"],
                                  "messageId": f"{run}-{event['sequence']}",
                                  "parts": [{"kind": "text", "text": event["text"]}],
                                  "metadata": {turn_history.URI: event}} for event in events]
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    except RpcError as exc:
        error = {"code": exc.code, "message": str(exc)}
    except Exception:
        logging.getLogger(__name__).exception("Factory A2A request failed")
        error = {"code": -32603, "message": "Internal factory error."}
    return {"jsonrpc": "2.0", "id": request_id, "error": error}

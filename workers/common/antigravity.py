"""The Antigravity backend: Google's agent SDK (``google-antigravity``), which replaced the Gemini CLI.

The SDK runs Antigravity's own agent loop in a bundled runtime (``localharness``) it starts and talks to over stdio;
this module drives one session of it to the result dict every backend returns (common/coding_agent.py). What the SDK
does on this host was measured before any of this was written (Antigravity Step 0, 2026-12-01) and each rule below
rests on that:

- Writes: the runtime itself refuses a file tool outside its workspaces (the session's tree, its own app-data folder
  and TMPDIR); the harness's policy handler also refuses ``.git`` and anything not in the tree or a granted root, and
  every refusal is a denial the run can turn into a permission request. A file tool names its path in ``TargetFile``
  (``canonical_path`` was empty).
- Commands: ``run_command`` runs inside the runtime's sandbox (``RunCommandConfig(enable_sandbox=True)``): a write
  to the home folder failed with "Operation not permitted" and the network is closed (DNS fails), so a command that
  needs the network runs through the harness as ``.cc-cache/bin/with-network <command>`` (common/docker_relay.py). A
  host whose sandbox is unavailable gets no commands at all, never an unsandboxed agent.
- Off: ``run_workflow`` (it ran Python and listed the tree when ``run_command`` was denied), sub-agents (spend outside
  the harness's accounting), ``schedule``, image generation and ``ask_question`` (nobody answers).
- The person's own Antigravity settings and skills are not loaded (``app_data_dir`` under the harness home): the run's
  skills arrive through ``skills_paths``, which the runtime lists itself.
- The runtime's own refusal of a write outside its workspaces reaches neither the policy handler nor a tool hook: it
  is a step with status ERROR and the text 'Access to path "<p>" is denied. It is outside the allowed workspace
  directories' (measured 2026-12-01), read from the conversation's history after the session (``runtime_denials``).
- Structured output: a JSON Schema dict as ``response_schema`` (the SDK puts it on its finish tool).
- Resume: ``conversation_id`` with ``CREATE_OR_RESUME`` (a new id with plain RESUME fails: "cannot resume").
- Errors: a bad key is ``AntigravityConnectionError`` (HTTP 400 API_KEY_INVALID), an unknown model
  ``AntigravityExecutionError`` (404), a budget stop and quota are ``stop_reason`` values, not exceptions.
"""
from __future__ import annotations

from common import turn_history

import asyncio
import os
import re
import time
import uuid
from typing import Any

from . import backend_auth, check_execution, local_model
from .cost import price_usage

from common import csf_home

THINKING = {"minimal": "MINIMAL", "low": "LOW", "medium": "MEDIUM", "high": "HIGH", "xhigh": "EXTRA_HIGH",
            "max": "EXTRA_HIGH"}
# A file tool's path argument, by tool (measured: create_file and edit_file both use TargetFile).
PATH_ARGS = ("TargetFile", "path", "file_path", "directory_path", "output_path")
QUOTA_TEXT = "usage limit: the Antigravity quota is exhausted (QUOTA_EXHAUSTED); try again later"


def home() -> str:
    base = str(csf_home.home())
    return os.path.join(base, "antigravity")


def sdk_available() -> bool:
    try:
        import google.antigravity  # noqa: F401
        return True
    except ImportError:
        return False


def tool_path(call) -> str:
    """The path a file tool writes, from the call (``canonical_path`` when the runtime fills it, else its argument)."""
    if getattr(call, "canonical_path", None):
        return str(call.canonical_path)
    args = getattr(call, "args", None) or {}
    return next((str(args[k]) for k in PATH_ARGS if args.get(k)), "")


def read_activity(call, worktree: str) -> str:
    args = getattr(call, "args", None) or {}
    path = str(args.get("AbsolutePath") or tool_path(call) or "")
    if not path:
        return "Read (path not reported)"
    relative = os.path.relpath(os.path.realpath(os.path.join(worktree, path)), os.path.realpath(worktree))
    if relative == ".." or relative.startswith(".." + os.sep):
        return "Read (outside worktree)"
    # The SDK's native event uses zero-based inclusive offsets; model arguments are one-based.
    start = args["start_line"] + 1 if type(args.get("start_line")) is int else args.get("StartLine")
    end = args["end_line"] + 1 if type(args.get("end_line")) is int else args.get("EndLine")
    lines = (f":{start}" if type(start) is int else "") + (f"-{end}" if type(end) is int else "")
    return f"Read {relative[:180]}{lines}"


def write_allowed(path: str, worktree: str, granted_roots: list[str] | None = None) -> bool:
    """A write the harness allows: inside the tree or a granted root, never ``.git``."""
    if not path:
        return False
    root = os.path.realpath(worktree)
    target = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    rel = os.path.relpath(target, root)
    if rel == ".git" or rel.startswith(".git" + os.sep):
        return False
    if not rel.startswith(".."):
        return True
    from .codex import writable_roots
    return any(target == r or target.startswith(r + os.sep) for r in writable_roots(worktree, granted_roots))


_OUTSIDE = re.compile(r'Access to path "(?P<path>[^"]+)" is denied\. It is outside the allowed workspace directories')


def runtime_denials(steps) -> list[dict]:
    """The writes the runtime refused itself (outside its workspaces), from the session's steps, as denials."""
    out: list[dict] = []
    for step in steps or []:
        status = getattr(getattr(step, "status", None), "name", str(getattr(step, "status", "")))
        m = _OUTSIDE.search(str(getattr(step, "error", "") or "")) if status.endswith("ERROR") else None
        if m and all(d["path"] != m["path"] for d in out):
            out.append({"tool": "file access", "path": m["path"],
                        "reason": "outside the session's workspace (refused by the Antigravity runtime)"})
    return out


_SANDBOX: dict[str, tuple[bool, str]] = {}


async def sandbox_available(env: dict, local_model_name: str = "", local_host: str | None = None) -> tuple[bool, str]:
    """Whether the runtime can sandbox commands on this host (asked once per worker process: it is the host's).
    ``local_model_name``: the session's model when it is served locally, so the question is asked of a runtime that
    needs no Google credential (a host that runs only local models has none)."""
    if "host" not in _SANDBOX:
        from google.antigravity import Agent, LocalAgentConfig, LocalOpenAIAgentConfig
        from google.antigravity.hooks import policy
        os.makedirs(os.path.join(home(), "app"), exist_ok=True)
        shared = dict(workspaces=[home()], app_data_dir=os.path.join(home(), "app"), policies=[policy.deny("*")], env=env)
        config = (LocalOpenAIAgentConfig(model=local_model_name, base_url=local_model.openai_url(local_host), **shared)
                  if local_model_name else LocalAgentConfig(**shared))
        async with Agent(config) as agent:
            status = agent.sandbox_status
        _SANDBOX["host"] = (bool(getattr(status, "available", False)), str(getattr(status, "unavailable_reason", "") or ""))
    return _SANDBOX["host"]


def make_guard(worktree: str, write: bool, granted_roots: list[str] | None, denials: list, *, measure_only=False, readiness=None, write_roots=None):
    """The policy handler for the file tools: a write the harness allows, else a recorded denial (which the run can
    turn into a permission request)."""
    def guard(call, reason=None):
        if call.name == "run_command":
            from .coding_agent import refused_command
            args = call.args or {}
            reason = refused_command(str(args.get("CommandLine") or args.get("command_line") or ""),
                                     measure_root=worktree if measure_only else "")
            if reason:
                denials.append({"tool": call.name, "path": "", "reason": reason})
            return write and not reason
        path = tool_path(call)
        ok = write and write_allowed(path, worktree, granted_roots)
        target = os.path.realpath(os.path.join(worktree, path or ""))
        if ok and write_roots:
            ok = any(target == root or target.startswith(root + os.sep)
                     for root in (os.path.realpath(os.path.join(worktree, r)) for r in write_roots))
        if ok and readiness:
            try:
                readiness.authorize_write(target)
                ok = target == os.path.realpath(os.path.join(worktree, path))
            except (RuntimeError, PermissionError) as exc:
                denials.append({"tool": call.name, "path": path, "reason": str(exc)})
                return False
        if not ok:
            denials.append({"tool": str(getattr(call, "name", "")), "path": path,
                            "reason": "outside the tree, in .git, or a read-only session"})
        return ok
    return guard


def reported(refusals: list[dict]) -> tuple[list[str], list[str]]:
    """The refusals in the shape every driver reports: ``denials`` as log lines, and ``denied_writes``, the paths the
    harness's guard refused a file tool (what the run turns into a permission request or a wider scope)."""
    lines = [f"{r['tool']}: {r['path']} ({r['reason']})".replace(":  (", ": (") for r in refusals]
    writes: list[str] = []
    for r in refusals:
        if r["tool"] in ("create_file", "edit_file") and r["path"] and r["path"] not in writes:
            writes.append(r["path"])
    return lines, writes


def _agent_class():
    from google.antigravity import Agent
    return Agent


def _usage(meta) -> dict[str, int]:
    """The SDK's usage, in the split ``cost.price_usage`` prices: thinking billed as output, cached reads apart."""
    g = lambda name: int(getattr(meta, name, 0) or 0)  # noqa: E731
    cached = g("cached_content_token_count")
    return {"input_tokens": max(g("prompt_token_count") - cached, 0), "cache_read_input_tokens": cached,
            "output_tokens": g("candidates_token_count") + g("thoughts_token_count")}


def _model_target(model: str | None, effort: str | None, auth: dict, api_key: str):
    from google.antigravity import GeminiAPIEndpoint, GeminiModelOptions, ModelTarget, ModelType, ThinkingLevel, VertexEndpoint
    options = GeminiModelOptions(thinking_level=getattr(ThinkingLevel, THINKING[effort])) if effort in THINKING else None
    if auth["mode"] == "adc":
        endpoint = VertexEndpoint(project=auth.get("project") or None, location=auth.get("location") or None, options=options)
    elif auth["mode"] == "express":
        endpoint = VertexEndpoint(api_key=api_key, options=options)
    else:
        endpoint = GeminiAPIEndpoint(api_key=api_key or None, options=options)
    return ModelTarget(name=model or None, types=[ModelType.TEXT], endpoint=endpoint)


def command_receipts(on_command):
    """The SDK streams requests to the UI. Its post-tool hook receives the actual result."""
    from google.antigravity import hooks
    from google.antigravity.types import HookResult
    pending = {}
    trace = turn_history.recorder()
    turns = {}

    @hooks.pre_tool_call_decide
    def started(call):
        if trace:
            turns[call.id] = len(turns) + 1
            turn_history.event(turns[call.id], call.name, "started", call_id=call.id, current=trace)
        if call.name == "run_command" and call.id and not call.args.get("background"):
            pending[call.id] = call.args.get("CommandLine") or call.args.get("command_line")
        return HookResult(allow=True)

    @hooks.post_tool_call
    def finished(result):
        command = pending.pop(result.id, None)
        value = result.result.model_dump() if hasattr(result.result, "model_dump") else result.result
        if trace and result.id in turns:
            failed = result.error or result.exception or (isinstance(value, dict) and value.get("exit_code", 0) != 0)
            turn_history.event(turns[result.id], result.name, "failed" if failed else "completed",
                               call_id=result.id, current=trace)
        if (on_command and command and result.name == "run_command" and not result.error and not result.exception
                and isinstance(value, dict) and "output" in value and not value.get("command_id")
                and value.get("exit_code", 0) == 0):
            from common.exec import record_command_success
            record_command_success(on_command, command, value["output"])

    return [started, finished]


def _config(*, worktree, model, effort, write, output_schema, conversation_id, resumed, granted_roots, web,
            skill_dirs, budget_tokens, env, denials, sandboxed, response_only=False, planning=False, local=False, host=None,
            readiness=None, write_roots=None):
    from google.antigravity import BuiltinTools, CapabilitiesConfig, LocalAgentConfig, LocalOpenAIAgentConfig, types
    from google.antigravity.hooks import policy
    off = [BuiltinTools.RUN_WORKFLOW, BuiltinTools.SCHEDULE, BuiltinTools.INVOKE_SUBAGENT,
           BuiltinTools.GENERATE_IMAGE, BuiltinTools.ASK_QUESTION]
    if not web:
        off += [BuiltinTools.SEARCH_WEB, BuiltinTools.READ_URL_CONTENT]
    if planning or not write or not sandboxed:
        off.append(BuiltinTools.RUN_COMMAND)
    if not write:
        off += [BuiltinTools.CREATE_FILE, BuiltinTools.EDIT_FILE]

    if response_only:
        off = [tool for tool in BuiltinTools if tool != BuiltinTools.FINISH]

    check = make_guard(worktree, write, granted_roots, denials, readiness=readiness, write_roots=write_roots,
                       measure_only=env.get("CSF_MEASURE_ONLY") == "1")

    async def guard(call, reason=None):
        return await asyncio.to_thread(check, call, reason)

    policies = [policy.ask_user("create_file", handler=guard), policy.ask_user("edit_file", handler=guard)]
    policies.append(policy.ask_user("run_command", handler=guard) if write and sandboxed and not planning else policy.deny("run_command"))
    policies.append(policy.allow("*"))
    os.makedirs(os.path.join(home(), "app"), exist_ok=True)
    os.makedirs(os.path.join(home(), "conversations"), exist_ok=True)
    # The same runtime, sandbox, tools and policies whichever serves the model: only the model's endpoint differs.
    shared = dict(
        workspaces=[worktree],
        policies=policies,
        capabilities=CapabilitiesConfig(enable_subagents=False, disabled_tools=list(dict.fromkeys(off)),
                                        run_command_config=types.RunCommandConfig(enable_sandbox=True)),
        response_schema=output_schema or None,
        skills_paths=list(skill_dirs or []),
        app_data_dir=os.path.join(home(), "app"),
        save_dir=os.path.join(home(), "conversations"),
        conversation_id=conversation_id,
        session_continuation_mode=(types.SessionContinuationMode.RESUME if resumed
                                   else types.SessionContinuationMode.CREATE_OR_RESUME),
        budget_config=types.BudgetConfig(max_total_tokens=budget_tokens) if budget_tokens else None,
        env=env,
    )
    if local:
        # The SDK's own configuration for an OpenAI-compatible server (common/local_model.py). `effort` is a Gemini
        # model option and is not sent.
        window = local_model.context_tokens(model or "", host)
        compaction = (types.CompactionConfig(token_threshold=int(window * local_model.ANTIGRAVITY_COMPACT_AT))
                      if window else None)
        return LocalOpenAIAgentConfig(model=model, base_url=local_model.openai_url(host),
                                      **({"compaction_config": compaction} if compaction else {}), **shared)
    auth = backend_auth.antigravity_auth()
    return LocalAgentConfig(models=[_model_target(model, effort, auth, backend_auth.antigravity_key())], **shared)


async def run_antigravity_agent(prompt: str, *, worktree: str, model: str | None = None, write: bool = True,
                                effort: str | None = None, output_schema: dict | None = None,
                                resume_session_id: str | None = None, on_turn=None, extra_env: dict | None = None,
                                max_budget_usd: float | None = None, granted_roots: list[str] | None = None,
                                web: bool = False, skill_dirs: list[str] | None = None,
                                response_only: bool = False, planning: bool = False, on_command=None, readiness=None, write_roots=None,
                                endpoint: str | None = None, host: str | None = None) -> dict[str, Any]:
    """One Antigravity session in ``worktree`` to completion; the uniform result dict. ``endpoint="local"`` runs
    ``model`` at the local model server ``host`` names (common/local_model.py): no Google credential is needed or
    given."""
    local = local_model.is_local(endpoint)
    # R306 failed before the first tool call. Carbon (design) and Flash
    # (check authors) reject XHIGH. Neon and Hydrogen accept it on the same SDK.
    requested_effort = effort
    if not local and model in ("gemini-4-carbon", "gemini-3.8-flash") and THINKING.get(effort) == "EXTRA_HIGH":
        effort = "high"
    session_id = resume_session_id or uuid.uuid4().hex
    denials: list[dict] = []  # structured here; reported() turns them into the shared shape
    turns: list[dict] = []
    turn_log: list[str] = []
    commands: list[list] = []  # [seconds since the session started, command], as every driver reports them
    usage_total = {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
    base = {"result": "", "structured": None, "model": model or "", "session_id": session_id, "num_turns": 0,
            "turns": [], "tokens": 0, "cost_usd": 0.0, "denials": [], "denied_writes": [], "turn_log": [], "stderr": ""}
    if not local and effort in THINKING:
        base.update(requested_effort=requested_effort, effective_effort=effort)
    if not sdk_available():
        return {**base, "ok": False, "status": "antigravity_error",
                "error": "the Antigravity SDK is not installed on this worker: pip install google-antigravity"}
    auth = ({"mode": "local", "source": local_model.antigravity_source(host)} if local else backend_auth.antigravity_auth())
    if auth["mode"] == "none":
        return {**base, "ok": False, "status": "antigravity_error", "error": f"Antigravity has no credential: {auth['detail']}"}
    Agent = _agent_class()

    def cost() -> float:
        return price_usage(usage_total, model or "gemini-4-hydrogen")

    # A ceiling the runtime enforces too: the most tokens the budget buys at the model's input rate (input is the
    # cheaper side, so this never stops a session the harness's own check would let finish).
    budget_tokens = None
    if max_budget_usd:
        per_token = price_usage({"input_tokens": 1_000_000}, model or "gemini-4-hydrogen") / 1_000_000
        budget_tokens = max(int(max_budget_usd / per_token), 1) if per_token else None
    env = check_execution.inherited_environment({**(extra_env or {}), **(local_model.ANTIGRAVITY_ENV if local
                                                                          else backend_auth.extra("antigravity"))})
    over_budget = False
    try:
        sandboxed, why = ((await (sandbox_available(env, model or "", host) if local else sandbox_available(env)))
                          if write else (True, ""))
        if write and not sandboxed:
            denials.append({"tool": "run_command", "path": "",
                            "reason": f"the command sandbox is unavailable here ({why}): no commands run unsandboxed"})
        # Off the loop: for a local model it asks the server for the model's window.
        config = await asyncio.to_thread(
            lambda: _config(worktree=worktree, model=model, effort=effort, write=write, output_schema=output_schema,
                            conversation_id=session_id, resumed=bool(resume_session_id), granted_roots=granted_roots,
                            web=web, skill_dirs=skill_dirs, budget_tokens=budget_tokens, env=env, denials=denials,
                            sandboxed=sandboxed, response_only=response_only, planning=planning, local=local, host=host,
                            readiness=readiness, write_roots=write_roots))
        if on_command or turn_history.recorder():
            config.hooks.extend(command_receipts(on_command))
        async with Agent(config) as agent:
            started_at = time.monotonic()
            response = await agent.chat(prompt)
            async for call in response.tool_calls:
                name = str(getattr(call, "name", ""))
                args = getattr(call, "args", None) or {}
                # A command as it ran; a file tool as "edit <path>", as the Codex driver records it (tasks.timing).
                ran = (str(args["command_line"])[:200] if name == "run_command" and args.get("command_line") else
                       read_activity(call, worktree) if name == "view_file" else
                       f"edit {tool_path(call)}".rstrip() if name in ("create_file", "edit_file") else "")
                if ran:
                    commands.append([round(time.monotonic() - started_at, 1), ran])
                turns.append({"turn": len(turns) + 1, "commands": [ran] if ran else [], "tools": [name], "text": "",
                              "tokens": 0})
                turn_log.append(f"turn={len(turns)} tool={name} {ran}".rstrip())
                if on_turn:
                    try:
                        on_turn({"status": "IN_PROGRESS", "turns": turns[-20:], "numTurns": len(turns),
                                 "toolCalls": len(turns),
                                 "tokenUsed": sum(usage_total.values()), "sessionId": session_id})
                    except Exception:  # noqa: BLE001 - progress never costs the session
                        pass
                if max_budget_usd and getattr(response, "usage_metadata", None) is not None:
                    usage_total = _usage(response.usage_metadata)
                    if cost() > max_budget_usd:
                        over_budget = True
                        await response.cancel()
                        break
            text = await response.text()
            if response.usage_metadata is not None:
                usage_total = _usage(response.usage_metadata)
            stop = getattr(response, "stop_reason", None)
            structured = None
            if output_schema and not over_budget:
                try:
                    structured = await response.structured_output()
                except Exception:  # noqa: BLE001 - the corrective turn below asks once more
                    structured = None
                if not isinstance(structured, dict) or not structured:
                    # The tool is named: asked for "the schema", Qwen3.8 at vLLM reasoned that "no explicit schema
                    # was provided in this conversation" after writing its report as prose, and ended two of eleven
                    # sessions with no result although the work was done (2026-12-17).
                    again = await agent.chat("Call the `finish` tool now, with every required field of its schema "
                                             "filled from the work you did. Do not write the result as text.")
                    await again.text()
                    if again.usage_metadata is not None:
                        u = _usage(again.usage_metadata)
                        usage_total = {k: usage_total[k] + u[k] for k in usage_total}
                    try:
                        structured = await again.structured_output()
                    except Exception:  # noqa: BLE001
                        structured = None
            known = {d.get("path") for d in denials}
            denials.extend([d for d in runtime_denials(agent.conversation.history) if d["path"] not in known])
    except asyncio.CancelledError:
        if not over_budget:
            raise
        text, stop, structured = "", None, None
    except Exception as e:  # noqa: BLE001 - every failure is a result the task reports, never a crash
        kind = type(e).__name__
        detail = str(e)[:600]
        if "API_KEY_INVALID" in detail or kind == "AntigravityConnectionError":
            detail = f"{detail} (credential: {auth['mode']} from {auth['source']})"
        lines, writes = reported(denials)
        return {**base, "ok": False, "status": "antigravity_error", "error": f"{kind}: {detail}",
                "denials": lines, "denied_writes": writes,
                "turns": turns, "num_turns": len(turns), "tokens": sum(usage_total.values()), "cost_usd": round(cost(), 6)}

    quota = stop is not None and getattr(stop, "name", str(stop)).endswith("QUOTA_EXHAUSTED")
    budget_stop = stop is not None and "EXCEEDED" in getattr(stop, "name", str(stop))
    over_budget = over_budget or budget_stop
    ok = not over_budget and not quota and (structured is not None or not output_schema)
    lines, writes = reported(denials)
    return {
        **base,
        "denials": lines,
        "denied_writes": writes,
        "ok": ok,
        "status": "error_max_budget_usd" if over_budget else "success" if ok else "antigravity_error",
        "result": (text or "").strip(),
        "structured": structured if isinstance(structured, dict) else None,
        "num_turns": max(len(turns), 1),
        "turns": turns,
        "tokens": sum(usage_total.values()),
        "cost_usd": round(cost(), 6),
        "command_times": commands,
        "turn_log": turn_log,
        "error": (QUOTA_TEXT if quota else "the session ended without the structured result its schema asks for"
                  if not ok and not over_budget else None),
    }

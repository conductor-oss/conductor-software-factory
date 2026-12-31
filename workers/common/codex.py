"""OpenAI Codex backend for the coding_agent worker.

Primary driver: the official **`openai-codex` Python SDK** (`AsyncCodex` controlling
the local codex app-server over JSON-RPC — the wheel bundles its own runtime and
reuses the existing `~/.codex` auth). Native async (runs directly on the worker's
AsyncTaskRunner event loop), native `output_schema` structured output, `effort`
pass-through, `thread_resume` for sessions, and typed per-item notifications for the
live progress trace. Verified against openai-codex 0.1.0b3.

Fallback driver: the original `codex exec` CLI shelling (`_run_codex_cli`), selected
when the SDK isn't importable or `CODEX_DRIVER=cli` is set — an escape hatch while
the SDK is beta. Both map into the SAME uniform result dict `run_coding_agent`
returns for every backend.

SDK notification stream (per `AsyncTurnHandle.stream()`):
  turn/started, item/agentMessage/delta,
  item/completed  (payload.item.root.type: agentMessage | commandExecution |
                   fileChange | reasoning | webSearch | mcpToolCall | ...),
  thread/tokenUsage/updated (payload.token_usage: ThreadTokenUsage), turn/completed.

Gotchas baked in: Codex enforces OpenAI *strict* JSON Schema (objects need
additionalProperties:false and every property in `required`) — `_strictify_schema`
normalizes arbitrary schemas for BOTH drivers. Unattended runs use
`ApprovalMode.deny_all` (nothing ever blocks on an approval; the sandbox governs,
exactly like non-interactive `codex exec`). The CLI fallback additionally needs
`stdin=DEVNULL` (hangs otherwise).
"""

from __future__ import annotations

from common import turn_history

import asyncio
import copy
import json
import logging
import os
import shlex
import subprocess
import tempfile
import time
from typing import Any

from . import backend_auth, check_execution, local_model
from .cost import price_usage

log = logging.getLogger("coding_agent.codex")

CODEX_BIN = os.environ.get("CODEX_BIN", "codex")
# "sdk" (default) or "cli" — escape hatch while the openai-codex SDK is beta.
CODEX_DRIVER = os.environ.get("CODEX_DRIVER", "sdk").strip().lower()


# Constraint keywords the strict structured-output validator rejects outright
# (400 invalid_json_schema). Dropping them only relaxes validation — the response
# shape is unchanged — and the workers re-validate structured output themselves.
# `pattern`, `minLength`, `minItems`/`maxItems` and the numeric bounds ARE accepted
# and are deliberately left in place.
_UNSUPPORTED_KEYWORDS = (
    "uniqueItems", "contains", "minContains", "maxContains",
    "patternProperties", "propertyNames", "dependentRequired", "dependentSchemas",
    "unevaluatedItems", "unevaluatedProperties",
)


def _strictify_schema(node: Any) -> Any:
    """Normalize a JSON Schema for OpenAI strict structured-output: every object gets
    additionalProperties:false and lists ALL its properties in `required`; a property
    that was NOT originally required becomes nullable so the model can still omit it;
    keywords the validator refuses (see _UNSUPPORTED_KEYWORDS) are dropped."""
    if not isinstance(node, dict):
        return node
    out = copy.deepcopy(node)
    for keyword in _UNSUPPORTED_KEYWORDS:
        if out.pop(keyword, None) is not None:
            log.debug("codex: dropped unsupported schema keyword %r", keyword)
    kinds = out.get("type") if isinstance(out.get("type"), list) else [out.get("type")]
    if "object" in kinds and isinstance(out.get("properties"), dict):
        props = out["properties"]
        original_required = set(out.get("required") or [])
        out["additionalProperties"] = False
        out["required"] = list(props.keys())
        for key, sub in props.items():
            props[key] = _strictify_schema(sub)
            if key not in original_required:
                t = props[key].get("type")
                if isinstance(t, str) and t != "null":
                    props[key]["type"] = [t, "null"]
                elif isinstance(t, list) and "null" not in t:
                    props[key]["type"] = t + ["null"]
                if isinstance(props[key].get("enum"), list) and None not in props[key]["enum"]:
                    props[key]["enum"] = [*props[key]["enum"], None]
    if "items" in out:
        out["items"] = _strictify_schema(out["items"])
    return out


def _omit_strict_nulls(value: Any, schema: Any) -> Any:
    """Undo what strict mode forces: a property the schema left optional comes back as null instead of
    absent. Consumers are written for "absent", and an all-null ``pushback`` object is truthy, so every
    Codex delivery would have read as a refused directive. Required properties are left as returned."""
    if not isinstance(schema, dict):
        return value
    if isinstance(value, list):
        return [_omit_strict_nulls(v, schema.get("items")) for v in value]
    if not isinstance(value, dict) or not isinstance(schema.get("properties"), dict):
        return value
    required = set(schema.get("required") or [])
    return {k: _omit_strict_nulls(v, schema["properties"].get(k)) for k, v in value.items()
            if v is not None or k in required or k not in schema["properties"]}


def _restore_optional(result: dict[str, Any], output_schema: dict | None) -> dict[str, Any]:
    """The run result with strict-mode nulls removed from its structured output (and its JSON text)."""
    if not output_schema or not isinstance(result.get("structured"), (dict, list)):
        return result
    structured = _omit_strict_nulls(result["structured"], output_schema)
    return {**result, "structured": structured, "result": json.dumps(structured)}


# Directories Codex's workspace-write sandbox keeps read-only inside the workspace (its own config and
# agent folders; .git too, but the harness commits for the agents). A repository can track files there
# (an install guide for Codex users in .codex/INSTALL.md): run R223's agents agreed on a one-line fix
# to it for six rounds and were refused every write.
SANDBOX_PROTECTED = (".codex", ".agents")


def writable_roots(worktree: str, granted: list[str] | None = None) -> list[str]:
    """Explicit writable roots for the sandbox: the protected directories holding files the repository
    tracks, and the paths an approver granted the run (docs/PERMISSIONS.md; a granted path inside a
    protected directory is opened as its directory). Never .git, never outside the worktree."""
    from . import git
    root = os.path.realpath(worktree)
    roots = []
    for name in SANDBOX_PROTECTED:
        path = os.path.join(worktree, name)
        if not os.path.islink(path) and os.path.isdir(path) and git.git(worktree, "ls-files", "--", name, check=False).stdout.strip():
            roots.append(os.path.realpath(path))
    for rel in granted or []:
        path = os.path.realpath(os.path.join(root, str(rel)))
        inside = os.path.relpath(path, root)
        if inside.startswith("..") or inside == ".git" or inside.startswith(".git" + os.sep):
            continue
        top = inside.split(os.sep, 1)[0]
        if top in SANDBOX_PROTECTED:
            path = os.path.join(root, top)
            os.makedirs(path, exist_ok=True)
        if path not in roots and path != root:
            roots.append(path)
    return roots


def _tokens(usage: dict[str, Any]) -> int:
    # Codex's input_tokens already include the cached ones, and its output_tokens the reasoning ones
    # (total_tokens == input_tokens + output_tokens in every session log).
    return int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)


def _usage_cost(usage: dict[str, Any], model: str | None) -> float:
    """USD for a Codex usage record. Cached input is billed at the cache rate and only once: pricing
    input_tokens (which include the cached ones) at the full rate and the cached ones again, and the
    reasoning tokens on top of output_tokens (which include them), overstated a session's input cost
    about six times (a session of 845,010 input tokens, 764,160 of them cached)."""
    if not usage:
        return 0.0
    cached = int(usage.get("cached_input_tokens") or 0)
    return price_usage({"input_tokens": max(int(usage.get("input_tokens") or 0) - cached, 0),
                        "output_tokens": int(usage.get("output_tokens") or 0),
                        "cache_read_input_tokens": cached}, model or "codex:default")


def _completed_command(item, on_command):
    if on_command is None or item.get("type") not in {"command_execution", "commandExecution"}:
        return
    code = item.get("exitCode", item.get("exit_code"))
    if type(code) is int and code == 0 and item.get("command"):
        command = str(item["command"])
        from common.exec import record_command_success
        output = item.get("aggregatedOutput") or item.get("aggregated_output") or ""
        # Codex reports its shell wrapper, while the agent reports the command it submitted.
        try:
            parts = shlex.split(command)
        except ValueError:
            parts = []
        if len(parts) == 3 and os.path.basename(parts[0]) in {"sh", "bash", "zsh"} and parts[1] in {"-c", "-lc"}:
            record_command_success(on_command, parts[2], output)
        else:
            record_command_success(on_command, command, output)


def _trace_outcome(item):
    code = item.get("exitCode", item.get("exit_code"))
    return "failed" if item.get("status") in ("failed", "error") or code not in (0, None) else "completed"


def _item_command(item: dict[str, Any]) -> str | None:
    """Human-readable one-liner for a Codex item (for the turns/commands trace).
    Accepts both the CLI event shapes (snake_case types) and the SDK thread-item
    shapes (camelCase types)."""
    it = item.get("type")
    if it in ("command_execution", "commandExecution") and item.get("command"):
        cmd = str(item["command"])
        return f"$ {cmd[:200]}"
    if it in ("file_change", "fileChange", "patch", "apply_patch"):
        path = item.get("path") or item.get("file") or ""
        if not path and isinstance(item.get("changes"), list):
            paths = [str(c.get("path", "")) for c in item["changes"] if isinstance(c, dict)]
            path = ", ".join(p for p in paths if p)[:200]
        return f"edit {path}".rstrip()
    if it in ("agent_message", "agentMessage"):
        return None  # captured as result text, not a command
    if it and it not in ("reasoning", "user_message", "userMessage"):
        return it  # surface any other item type by name
    return None


# Codex lists the skills it finds itself ($CODEX_HOME/skills, ~/.agents/skills, its plugins) in every
# session's instructions. The harness lists the run's skills for every backend instead (common/skills.py),
# so Codex's own listing is off: the same skills on every backend and every host, none listed twice.
NATIVE_SKILLS_OFF: dict[str, Any] = {"skills": {"include_instructions": False}}

# --------------------------------------------------------------------------- SDK

def _final_report(last_text: str, output_schema, *, ok: bool, over_budget: bool):
    """The session's structured answer: its last message, parsed. A session stopped at its spend cap keeps a
    COMPLETE answer (every field the schema requires): the cap is checked on the usage of the message that
    crossed it, and that is often the session's last, its report. The status still says the cap ran out. QA run
    R051's visual tester found the missing "New chat" link at 320px, wrote its report with the test and the
    cause, and was recorded as "no report"."""
    if not output_schema or not (last_text or "").strip() or not (ok or over_budget):
        return None
    try:
        answer = json.loads(last_text)
    except ValueError:
        return None
    if ok:
        return answer
    required = (output_schema.get("required") or []) if isinstance(output_schema, dict) else []
    return answer if isinstance(answer, dict) and all(key in answer for key in required) else None


async def _run_codex_sdk(
    prompt: str,
    *,
    worktree: str,
    model: str | None,
    write: bool,
    effort: str | None,
    output_schema: dict | None,
    resume_session_id: str | None,
    on_turn,
    extra_env: dict[str, str] | None = None,
    steer=None,
    meter=None,
    granted_roots: list[str] | None = None,
    web: bool = False,
    response_only: bool = False,
    planning: bool = False,
    disable_subagents: bool = False,
    on_command=None,
    endpoint: str | None = None,
    host: str | None = None,
) -> dict[str, Any]:
    """Drive one turn via the openai-codex SDK, consuming the notification stream
    ourselves (mirroring the SDK's own _collect_async_turn_result) so we can fire
    on_turn progress per item AND collect the final result in a single pass."""
    from openai_codex import ApprovalMode, AsyncCodex, Sandbox

    err_base = {"result": "", "structured": None, "session_id": resume_session_id,
                "num_turns": 0, "turns": [], "tokens": 0, "cost_usd": 0.0,
                "denials": [], "turn_log": [], "stderr": ""}

    sandbox = Sandbox.workspace_write if write else Sandbox.read_only
    # Codex's workspace-write sandbox denies network/socket syscalls by default
    # (sandbox_workspace_write.network_access defaults to false), including
    # loopback -- confirmed live: a test binding HTTPServer(("127.0.0.1", 0), ...)
    # failed with PermissionError, a sandbox artifact rather than a project-code
    # failure. This harness already isolates the agent to its own worktree
    # (write_roots, _worktree_guard); there is no additional safety this
    # specific restriction buys here, only false test failures.
    session_config: dict[str, Any] = {**NATIVE_SKILLS_OFF, **({"sandbox_workspace_write": {"network_access": True, **(
        {"writable_roots": roots} if (roots := writable_roots(worktree, granted_roots)) else {})}} if write else {})}
    if response_only or planning:
        session_config.update({"features": {"shell_tool": False, "unified_exec": False, "multi_agent": False},
                               "web_search": "disabled", "mcp_servers": {}})
    elif disable_subagents:
        # R011 started hidden specialists inside the chore lead instead
        # of handing its assignments to the two Conductor tasks.
        session_config["features"] = {"multi_agent": False}
    if web and not response_only:
        # Codex's own search tool (the Responses `web_search`), live: a product team researches the market. It is
        # OpenAI's tool, not a command in the sandbox, so the sandbox's network setting does not govern it.
        session_config["web_search"] = "live"
    local = local_model.is_local(endpoint)
    if local:
        # The thread's requests go to the local model server (asks it for the model's window: off the loop).
        session_config.update(await asyncio.to_thread(local_model.codex_config, model or "", host, effort))
        extra_env = {**(extra_env or {}), **local_model.codex_env()}
    turn_kwargs: dict[str, Any] = {}
    if output_schema:
        turn_kwargs["output_schema"] = _strictify_schema(output_schema)
    if effort:
        turn_kwargs["effort"] = effort

    turns: list[dict[str, Any]] = []
    turn_log: list[str] = []
    command_times: list = []  # [seconds since the session started, command]
    started_at = time.monotonic()
    session_id = resume_session_id
    cur_cmds: list[str] = []
    last_text = ""
    turn_idx = 0
    usage_total: dict[str, Any] = {}
    completed_status: str | None = None
    turn_error: str | None = None
    over_budget = False

    def _snapshot():
        return {"status": "IN_PROGRESS", "turns": _live_turns(), "numTurns": max(turn_idx, 1),
                "tokenUsed": _tokens(usage_total), "sessionId": session_id or ""}

    def _live_turns():
        live = list(turns)
        if cur_cmds:
            live.append({"turn": max(turn_idx, 1), "commands": list(cur_cmds), "tools": [],
                         "text": last_text[:300], "tokens": _tokens(usage_total)})
        return live

    def _fire():
        if on_turn:
            try:
                on_turn(_snapshot())
            except Exception:  # noqa: BLE001
                pass

    # The SDK merges ``env`` onto the process environment; the shared runtime environment is passed
    # whole so the spawned codex sees exactly what every other child process does, with the credential
    # CODEX_AUTH decides (the ChatGPT login, or the key; common/backend_auth).
    if not local:   # a local server takes no OpenAI key
        backend_auth.ensure_codex_key()  # key mode: the CLI's login store must hold the key (run R175)
    try:
        from openai_codex import CodexConfig
    except ImportError:  # an SDK without CodexConfig (or a test double): the process environment as is
        CodexConfig = None
    if CodexConfig is not None:
        client = AsyncCodex(config=CodexConfig(env=check_execution.inherited_environment(
            backend_auth.extra("codex", extra_env))))
    else:
        client = AsyncCodex()
    try:
        async with client as codex:
            if resume_session_id:
                thread = await codex.thread_resume(
                    resume_session_id, cwd=worktree, sandbox=sandbox,
                    approval_mode=ApprovalMode.deny_all, config=session_config,
                    **({"model": model} if model else {}))
            else:
                thread = await codex.thread_start(
                    cwd=worktree, sandbox=sandbox,
                    approval_mode=ApprovalMode.deny_all, config=session_config,
                    **({"model": model} if model else {}))
            session_id = thread.id or session_id
            turn_history.session_started(on_turn, session_id)

            handle = await thread.turn(prompt, **turn_kwargs)

            async def _consume():
                nonlocal turn_idx, last_text, usage_total, completed_status, turn_error, cur_cmds, over_budget
                baseline = None
                async for event in handle.stream():
                    m = event.method
                    payload = event.payload
                    if m == "turn/started":
                        turn_idx += 1
                        turn_history.event(turn_idx)
                        continue
                    if m == "item/completed":
                        item_obj = getattr(payload, "item", None)
                        root = getattr(item_obj, "root", item_obj)
                        d = root.model_dump(by_alias=True) if hasattr(root, "model_dump") else {}
                        if d.get("type") == "agentMessage" and d.get("text"):
                            last_text = d["text"]
                        _completed_command(d, on_command)
                        cmd = _item_command(d)
                        if cmd:
                            turn_history.event(max(turn_idx, 1), d.get("type"), _trace_outcome(d), call_id=d.get("id"))
                        if cmd and cmd not in cur_cmds:
                            cur_cmds.append(cmd)
                            turn_log.append(f"turn={max(turn_idx, 1)} {cmd}")
                            command_times.append([round(time.monotonic() - started_at, 1), cmd[:200]])
                            _fire()
                        continue
                    if getattr(payload, "token_usage", None) is not None:
                        tu = payload.token_usage.total
                        usage_total = tu.model_dump() if hasattr(tu, "model_dump") else {}
                        if resume_session_id:
                            # The SDK totals span the thread. Only the last request in the
                            # first update belongs to this invocation after resume.
                            last = getattr(payload.token_usage, "last", None)
                            if baseline is None and hasattr(last, "model_dump"):
                                counts = last.model_dump()
                                baseline = {k: max(0, v - counts.get(k, 0)) for k, v in usage_total.items()
                                            if isinstance(v, int) and isinstance(counts.get(k), int)}
                            for key, previous in (baseline or {}).items():
                                usage_total[key] = max(0, usage_total.get(key, 0) - previous)
                        _fire()
                        if meter and not over_budget and not await meter.observe(
                                _usage_cost(usage_total, model), _tokens(usage_total)):
                            over_budget = True
                            try:
                                await handle.interrupt()
                            except Exception:  # noqa: BLE001 - the turn may have just ended
                                pass
                        continue
                    if m == "turn/completed":
                        turn = payload.turn
                        completed_status = turn.status.value if turn.status else "unknown"
                        if turn.error is not None and getattr(turn.error, "message", None):
                            turn_error = turn.error.message
                        turns.append({"turn": max(turn_idx, 1), "commands": list(cur_cmds),
                                      "tools": [], "text": last_text[:300],
                                      "tokens": _tokens(usage_total)})
                        cur_cmds = []
                        _fire()

            async def _steer_loop():
                # The live team channel for a driver without tool hooks: every few seconds, hand the
                # running turn whatever arrived on the board (a teammate's lesson, a question, a
                # directive) through Codex's turn/steer; a blocking directive interrupts the turn.
                if steer is None:
                    log.info("codex steer: no watcher for this session")
                    return
                log.info("codex steer: polling the team board every 3 s")
                while True:
                    await asyncio.sleep(3.0)
                    try:
                        text, blocking = await asyncio.to_thread(steer)
                    except Exception as e:  # noqa: BLE001 - a board read failure costs one poll
                        log.warning("codex steer: poll failed: %s", e)
                        continue
                    if text:
                        try:
                            await handle.steer(text)
                            log.info("codex steer: delivered %d chars to the running turn", len(text))
                        except Exception as e:  # noqa: BLE001 - the turn may have just ended
                            log.warning("codex steer: turn/steer failed: %s", e)
                            return
                    if blocking:
                        try:
                            await handle.interrupt()
                        except Exception:  # noqa: BLE001
                            pass
                        return

            consumer = asyncio.ensure_future(_consume())
            steerer = asyncio.ensure_future(_steer_loop())
            try:
                await consumer
            finally:
                steerer.cancel()
                try:
                    await steerer
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
    except FileNotFoundError as ex:
        return {"ok": False, "status": "codex_error",
                "error": f"codex runtime not found: {ex}", **err_base}
    except Exception as ex:  # noqa: BLE001
        return {"ok": False, "status": "codex_error", "error": f"{type(ex).__name__}: {ex}",
                **{**err_base, "turns": _live_turns(), "session_id": session_id,
                   "tokens": _tokens(usage_total), "cost_usd": _usage_cost(usage_total, model), "turn_log": turn_log}}

    ok = completed_status == "completed" and not turn_error and not over_budget
    structured = _final_report(last_text, output_schema, ok=ok, over_budget=over_budget)

    tokens = _tokens(usage_total)
    cost = _usage_cost(usage_total, model)

    return {
        "ok": ok,
        # Only a shared-budget interruption can resume a paid session after a grant.
        "status": ("budget_pause" if over_budget
                   else "success" if ok else (completed_status or "codex_error")),
        "result": last_text.strip(),
        "structured": structured,
        "model": model or "",
        "session_id": session_id,
        "num_turns": max(turn_idx, 1 if turns else 0),
        "turns": turns,
        "tokens": tokens,
        "cost_usd": round(cost, 6),
        "denials": [],
        "turn_log": turn_log,
        "command_times": command_times,
        "error": turn_error if not ok else None,
        "stderr": "",
    }


# --------------------------------------------------------------------------- CLI (fallback)

def _run_codex_cli(
    prompt: str,
    *,
    worktree: str,
    model: str | None = None,
    write: bool = True,
    output_schema: dict | None = None,
    resume_session_id: str | None = None,
    on_turn=None,
    extra_env: dict[str, str] | None = None,
    granted_roots: list[str] | None = None,
    web: bool = False,
    response_only: bool = False,
    planning: bool = False,
    disable_subagents: bool = False,
    on_command=None,
    endpoint: str | None = None,
    effort: str | None = None,
    host: str | None = None,
) -> dict[str, Any]:
    """Legacy driver: run one `codex exec` to completion, streaming its JSONL.

    ``write`` selects the sandbox: False → ``-s read-only``, True →
    ``-s workspace-write``. ``resume_session_id`` uses ``codex exec resume <id>``.
    """
    err_base = {"result": "", "structured": None, "session_id": resume_session_id,
                "num_turns": 0, "turns": [], "tokens": 0, "cost_usd": 0.0,
                "denials": [], "turn_log": [], "stderr": ""}

    sandbox = "workspace-write" if write else "read-only"
    tmp = tempfile.mkdtemp(prefix=".cc-codex-", dir=worktree)
    out_file = ""
    local = local_model.is_local(endpoint)
    if not local:
        backend_auth.ensure_codex_key()
    args = [CODEX_BIN, "exec"]
    if resume_session_id:
        args += ["resume", resume_session_id]
    args += [prompt, "-C", worktree, "--skip-git-repo-check", "--json", "-s", sandbox]
    args += ["-c", "skills.include_instructions=false"]  # NATIVE_SKILLS_OFF
    if response_only or planning or disable_subagents:
        args += ["-c", "features.multi_agent=false"]
    if response_only or planning:
        for config in ("features.shell_tool=false", "features.unified_exec=false",
                       'web_search="disabled"', "mcp_servers={}"):
            args += ["-c", config]
    if web and not response_only:
        args += ["-c", 'web_search="live"']  # see _run_codex_sdk
    # See the matching comment in _run_codex_sdk: workspace-write denies network/
    # socket syscalls (including loopback) by default, which surfaces as a false
    # test failure, not a project-code one.
    if write:
        args += ["-c", "sandbox_workspace_write.network_access=true"]
        if roots := writable_roots(worktree, granted_roots):
            args += ["-c", "sandbox_workspace_write.writable_roots=" + json.dumps(roots)]
    if model:
        args += ["-m", model]
    if local:
        args += local_model.codex_cli_args(model or "", host, effort)   # see _run_codex_sdk
        extra_env = {**(extra_env or {}), **local_model.codex_env()}
    elif effort:
        args += ["-c", "model_reasoning_effort=" + json.dumps(effort)]
    if output_schema:
        schema_file = os.path.join(tmp, "schema.json")
        out_file = os.path.join(tmp, "out.json")
        with open(schema_file, "w", encoding="utf-8") as f:
            json.dump(_strictify_schema(output_schema), f)
        args += ["--output-schema", schema_file, "-o", out_file]

    turns: list[dict[str, Any]] = []
    turn_log: list[str] = []
    command_times: list = []  # [seconds since the session started, command]
    started_at = time.monotonic()
    session_id = resume_session_id
    usage: dict[str, Any] = {}
    last_text = ""
    errors: list[str] = []
    turn_idx = 0
    cur_cmds: list[str] = []
    stderr_tail = ""
    structured = None

    def _snapshot():
        return {"status": "IN_PROGRESS", "turns": list(turns), "numTurns": turn_idx,
                "tokenUsed": _tokens(usage), "sessionId": session_id or ""}

    proc = None
    try:
        proc = subprocess.Popen(
            args, cwd=worktree, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=check_execution.inherited_environment(backend_auth.extra("codex", extra_env)),
        )
        for line in proc.stdout:  # streams as Codex emits JSONL
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            t = e.get("type")
            if t == "thread.started":
                session_id = e.get("thread_id") or session_id
                turn_history.session_started(on_turn, session_id)
            elif t == "turn.started":
                turn_idx += 1
                turn_history.event(turn_idx)
                cur_cmds = []
            elif t in ("item.started", "item.completed"):
                cmd = _item_command(e.get("item") or {})
                item = e.get("item") or {}
                if t == "item.completed":
                    _completed_command(item, on_command)
                    if cmd:
                        turn_history.event(turn_idx, item.get("type"), _trace_outcome(item), call_id=item.get("id"))
                if item.get("type") == "agent_message" and item.get("text"):
                    last_text = item["text"]
                if cmd and cmd not in cur_cmds:
                    cur_cmds.append(cmd)
                    turn_log.append(f"turn={turn_idx} {cmd}")
                    command_times.append([round(time.monotonic() - started_at, 1), cmd[:200]])
                    if on_turn:
                        # reflect the in-progress turn's commands live
                        snap_turns = turns + [{"turn": turn_idx, "commands": cur_cmds,
                                               "tools": [], "text": "", "tokens": 0}]
                        try:
                            on_turn({"status": "IN_PROGRESS", "turns": snap_turns,
                                     "numTurns": turn_idx, "tokenUsed": _tokens(usage),
                                     "sessionId": session_id or ""})
                        except Exception:  # noqa: BLE001
                            pass
            elif t == "turn.completed":
                usage = e.get("usage") or usage
                turns.append({"turn": turn_idx, "commands": cur_cmds, "tools": [],
                              "text": last_text[:300], "tokens": _tokens(e.get("usage") or {})})
                if on_turn:
                    try:
                        on_turn(_snapshot())
                    except Exception:  # noqa: BLE001
                        pass
            elif t in ("error", "turn.failed"):
                msg = e.get("message") or (e.get("error") or {}).get("message") or "codex error"
                errors.append(str(msg)[:500])
        proc.wait()
        stderr_tail = (proc.stderr.read() or "")[-4000:] if proc.stderr else ""
        # Read the structured output file BEFORE the finally cleans up its temp dir.
        if out_file and os.path.exists(out_file):
            try:
                with open(out_file, encoding="utf-8") as f:
                    structured = json.load(f)
            except (OSError, ValueError):
                structured = None
    except FileNotFoundError:
        return {"ok": False, "status": "codex_error",
                "error": f"codex CLI not found (looked for '{CODEX_BIN}')", **err_base}
    except Exception as ex:  # noqa: BLE001
        if proc:
            proc.kill()
        return {"ok": False, "status": "codex_error", "error": f"{type(ex).__name__}: {ex}",
                **{**err_base, "turns": turns, "session_id": session_id}}
    finally:
        try:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass

    # `structured` was read inside the try (before temp-dir cleanup); result text is
    # the last agent_message (or the structured JSON when a schema was used).
    rc = proc.returncode if proc else 1
    ok = rc == 0 and not errors
    tokens = _tokens(usage)
    cost = _usage_cost(usage, model)
    result_text = last_text.strip() or (json.dumps(structured) if structured else "")
    return {
        "ok": ok,
        "status": "success" if ok else "codex_error",
        "result": result_text,
        "structured": structured,
        "model": model or "",
        "session_id": session_id,
        "num_turns": turn_idx,
        "turns": turns,
        "tokens": tokens,
        "cost_usd": round(cost, 6),
        "denials": [],
        "turn_log": turn_log,
        "command_times": command_times,
        "error": "; ".join(errors) if errors else (None if ok else f"codex exited {rc}"),
        "stderr": stderr_tail,
    }


# --------------------------------------------------------------------------- entry

def _sdk_available() -> bool:
    if CODEX_DRIVER == "cli":
        return False
    try:
        import openai_codex  # noqa: F401
        return True
    except ImportError:
        return False


async def run_codex_agent(
    prompt: str,
    *,
    worktree: str,
    model: str | None = None,
    write: bool = True,
    effort: str | None = None,
    output_schema: dict | None = None,
    resume_session_id: str | None = None,
    on_turn=None,
    extra_env: dict[str, str] | None = None,
    steer=None,
    meter=None,
    granted_roots: list[str] | None = None,
    web: bool = False,
    response_only: bool = False,
    planning: bool = False,
    disable_subagents: bool = False,
    on_command=None,
    endpoint: str | None = None,
    host: str | None = None,
) -> dict[str, Any]:
    """Run one Codex session to completion; return the uniform coding_agent dict.

    Uses the openai-codex SDK by default (native async — runs on the caller's event
    loop); falls back to shelling the codex CLI (on a worker thread) when the SDK
    isn't installed or ``CODEX_DRIVER=cli`` is set. ``effort`` is passed to either driver.

    ``endpoint="local"`` sends the session's requests to the local model server (common/local_model.py), the one
    ``host`` names. Its
    structured answer is then asked for in the prompt and read from the last message (``_local_answer``), never sent
    as the request's ``output_schema``.
    """
    started = time.time()
    local = local_model.is_local(endpoint)
    asked = output_schema if local else None   # the schema a local session answers in its last message

    async def session(text: str, resume: str | None) -> dict[str, Any]:
        schema = None if local else output_schema
        if _sdk_available():
            return _restore_optional(await _run_codex_sdk(
                text, worktree=worktree, model=model, write=write, effort=effort,
                output_schema=schema, resume_session_id=resume,
                on_turn=on_turn, extra_env=extra_env, steer=steer, meter=meter,
                granted_roots=granted_roots, web=web, on_command=on_command, response_only=response_only, planning=planning,
                disable_subagents=disable_subagents, endpoint=endpoint, host=host), schema)
        log.info("codex driver: CLI fallback (%s)",
                 "CODEX_DRIVER=cli" if CODEX_DRIVER == "cli" else "openai_codex not installed")
        return _restore_optional(await asyncio.to_thread(
            _run_codex_cli,
            text, worktree=worktree, model=model, write=write,
            output_schema=schema, resume_session_id=resume,
            on_turn=on_turn, extra_env=extra_env, granted_roots=granted_roots, web=web, on_command=on_command,
            response_only=response_only, planning=planning, disable_subagents=disable_subagents,
            endpoint=endpoint, host=host, effort=effort), schema)

    res = await session(prompt + (local_model.schema_text(asked) if asked else ""), resume_session_id)
    if asked:
        res = _local_answer(res, asked)
        if res["structured"] is None and res.get("status") == "success" and res.get("session_id"):
            # The work is done and its report is not an object the schema accepts: the same thread is asked once
            # more for the report alone, as the Antigravity driver asks (its corrective turn).
            again = _local_answer(await session(local_model.hand_in_text(asked), res["session_id"]), asked)
            res = _after_hand_in(res, again)
        if res["structured"] is None and res.get("ok"):
            # Never a success with no answer: a step that asked for one would take the empty report for the work.
            res = {**res, "ok": False, "status": "codex_error",
                   "error": "the session ended without the structured result its schema asks for"}
    res = with_subagents(res, since=started)
    return res


def _local_answer(res: dict[str, Any], schema: dict) -> dict[str, Any]:
    """The result with its structured answer read from the session's last message."""
    answer = local_model.json_answer(res.get("result") or "", schema) if res.get("status") == "success" else None
    if answer is None:
        return {**res, "structured": None}
    return {**res, "structured": answer, "result": json.dumps(answer)}


def _after_hand_in(first: dict[str, Any], again: dict[str, Any]) -> dict[str, Any]:
    """The work session's result with the hand-in turn's answer. Codex reports a thread's token usage as its total
    so far, a resumed thread's included, so the later figures are the session's and are not added to the first's."""
    merged = {**first, "structured": again.get("structured"),
              "num_turns": int(first.get("num_turns") or 0) + int(again.get("num_turns") or 0),
              "turns": (first.get("turns") or []) + (again.get("turns") or []),
              "turn_log": (first.get("turn_log") or []) + ["the report was not a JSON object the schema accepts: "
                                                           "asked once more for it"] + (again.get("turn_log") or []),
              "tokens": max(int(first.get("tokens") or 0), int(again.get("tokens") or 0)),
              "cost_usd": max(float(first.get("cost_usd") or 0), float(again.get("cost_usd") or 0))}
    if again.get("structured") is not None:
        merged["result"] = again.get("result") or ""
    elif not again.get("ok"):
        merged.update({"ok": False, "status": again.get("status") or "codex_error", "error": again.get("error")})
    return merged


def _sessions_home() -> str:
    return os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "sessions")


def _rollout_usage(path: str) -> tuple[str, dict]:
    """``(model, final total_token_usage)`` of one Codex session log."""
    model, usage = "", {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if '"turn_context"' not in line and '"token_count"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            p = e.get("payload") or {}
            if e.get("type") == "turn_context" and p.get("model"):
                model = str(p["model"])
            info = p.get("info") or {} if p.get("type") == "token_count" else {}
            if info.get("total_token_usage"):
                usage = info["total_token_usage"]
    return model, usage


def subagent_sessions(thread_id: str, *, since: float) -> list[dict]:
    """Every Codex session spawned, at any depth, by ``thread_id`` since ``since`` (epoch seconds), read
    from Codex's own session logs: ``[{"thread", "model", "usage", "tokens", "costUsd"}]``. A session's
    usage covers its own turns only; a sub-agent it spawns writes its own log (an architect review
    spawned two in run R223, and their tokens were in no total)."""
    if not thread_id:
        return []
    root = _sessions_home()
    days = {time.strftime("%Y/%m/%d", time.localtime(t)) for t in (since - 3600, since, time.time())}
    parent_of: dict[str, tuple[str, str]] = {}
    for day in days:
        folder = os.path.join(root, day)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                if not name.startswith("rollout-") or os.path.getmtime(path) < since - 60:
                    continue
                with open(path, encoding="utf-8") as fh:
                    meta = (json.loads(fh.readline() or "{}").get("payload") or {})
            except (OSError, ValueError):
                continue
            spawn = ((meta.get("source") or {}).get("subagent") or {}).get("thread_spawn") or {} \
                if isinstance(meta.get("source"), dict) else {}
            if spawn.get("parent_thread_id") and meta.get("id"):
                parent_of[str(meta["id"])] = (str(spawn["parent_thread_id"]), path)
    found, frontier, out = set(), {thread_id}, []
    while frontier:
        children = {t for t, (parent, _) in parent_of.items() if parent in frontier and t not in found}
        found |= children
        frontier = children
    for t in sorted(found):
        model, usage = _rollout_usage(parent_of[t][1])
        out.append({"thread": t, "model": model, "usage": usage, "tokens": _tokens(usage),
                    "costUsd": round(_usage_cost(usage, model), 6)})
    return out


def with_subagents(res: dict[str, Any], *, since: float) -> dict[str, Any]:
    """The session's result with its sub-agents' tokens and cost added (and listed under ``subagents``)."""
    try:
        subs = subagent_sessions(str(res.get("session_id") or ""), since=since)
    except Exception as e:  # noqa: BLE001 - accounting must never fail a session
        log.warning("codex sub-agent usage not read: %s", e)
        return res
    if not subs:
        return res
    return {**res, "subagents": subs, "tokens": int(res.get("tokens") or 0) + sum(s["tokens"] for s in subs),
            "cost_usd": round(float(res.get("cost_usd") or 0) + sum(s["costUsd"] for s in subs), 6)}

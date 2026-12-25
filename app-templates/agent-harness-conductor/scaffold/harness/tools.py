"""Tools: the registry, what the model is offered, and the tasks that run the model's tool calls."""
import json
import re

from harness.paths import REGISTRY

RESULT_LIMIT = 4000


def load_registry(path=REGISTRY) -> dict:
    """The tools of tools/registry.json, by name."""
    with open(path, encoding="utf-8") as fh:
        return {t["name"]: t for t in json.load(fh)["tools"]}


def with_mcp(registry: dict, mcp_tools: list | None) -> dict:
    """The registry plus the MCP server's tools (LIST_MCP_TOOLS), each of kind `mcp`. A registry tool keeps its name."""
    merged = dict(registry)
    for t in mcp_tools or []:
        if isinstance(t, dict) and t.get("name") and t["name"] not in merged:
            merged[t["name"]] = {"name": t["name"], "kind": "mcp", "description": t.get("description") or t["name"],
                                 "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}}}
    return merged


def specs(registry: dict) -> list[dict]:
    """What LLM_CHAT_COMPLETE offers the model: each tool's name, description and input schema."""
    return [{"name": t["name"], "type": "SIMPLE", "description": t["description"], "inputSchema": t["inputSchema"]}
            for t in registry.values()]


def _ref(turn: int, n: int, name: str) -> str:
    return f"tool_{turn}_{n}_" + re.sub(r"[^A-Za-z0-9_]", "_", name)[:40]


def dispatch(tool_calls: list, registry: dict, mcp_server: str, turn: int) -> dict:
    """The FORK_JOIN_DYNAMIC that runs the model's tool calls side by side: a worker tool as its SIMPLE task, an MCP
    tool as CALL_MCP_TOOL, an http tool as an HTTP task. Every tool task is optional: a failure is reported to the
    model. A call to a tool nobody has becomes a NOOP with the error, so the model hears why."""
    tasks, inputs, calls = [], {}, []
    for n, call in enumerate(tool_calls or []):
        name = str((call or {}).get("name") or "")
        # Conductor adds the tool's name as `method` to the arguments it resolved; it is not one of the tool's.
        args = {k: v for k, v in ((call or {}).get("inputParameters") or {}).items() if k != "method"}
        ref = _ref(turn, n, name or "unknown")
        tool = registry.get(name)
        kind = (tool or {}).get("kind")
        if kind == "worker":
            task, inp = {"name": name, "type": "SIMPLE"}, dict(args)
        elif kind == "mcp" and mcp_server:
            # The tool's arguments go under `arguments`: given as loose inputs, Conductor 3.33 sent the MCP server none.
            task, inp = {"name": "call_mcp_tool", "type": "CALL_MCP_TOOL"}, {"mcpServer": mcp_server, "method": name,
                                                                             "arguments": args}
        elif kind == "http":
            req = tool["request"]
            uri = re.sub(r"\{(\w+)\}", lambda m, a=args: str(a.get(m.group(1), "")), req["uri"])
            http = {"uri": uri, "method": req.get("method", "GET"), "headers": dict(req.get("headers") or {})}
            if http["method"] in ("POST", "PUT", "PATCH"):
                http["body"] = args
            task, inp = {"name": "http_tool", "type": "HTTP"}, {"http_request": http}
        else:
            task, inp = {"name": "unknown_tool", "type": "NOOP"}, {"error": f"no tool named {name!r}"}
        tasks.append({**task, "taskReferenceName": ref, "optional": True})
        inputs[ref] = inp
        calls.append({"ref": ref, "name": name, "kind": kind or "unknown", "args": args})
    return {"dynamicTasks": tasks, "dynamicTasksInput": inputs, "calls": calls}


def result_of(call: dict, outputs: dict) -> str:
    """A tool task's output, as the model reads it. The JOIN names each output by its task reference, which a loop
    suffixes with its iteration (`tool_1_0_get_time__2`)."""
    out = next((v for k, v in (outputs or {}).items() if k == call["ref"] or k.startswith(call["ref"] + "__")), None)
    if out is None:
        return "no result (the tool did not run)"
    if call["kind"] == "http" and isinstance(out, dict) and "response" in out:
        r = out["response"]
        # A failed HTTP task's response is the error text, not a response object: the model reads why.
        out = {"status": r.get("statusCode"), "body": r.get("body")} if isinstance(r, dict) else {"error": str(r)}
    text = out if isinstance(out, str) else json.dumps(out, default=str)
    return text[:RESULT_LIMIT]

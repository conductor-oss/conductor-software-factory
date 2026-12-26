"""The template's rules, checked: `python -m harness.validate` exits 1 naming every problem."""
import json
import re
import sys

from harness.paths import REGISTRY, ROOT, WORKFLOWS

PROVIDER_HOSTS = (
    "api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com", "aiplatform.googleapis.com",
    "openai.azure.com", "bedrock-runtime", "api.mistral.ai", "api.cohere", "api.x.ai", "api.perplexity.ai",
    "api-inference.huggingface.co", "localhost:11434",
)


def tasks_of(tasks: list) -> list[dict]:
    """Every task, nested ones included (switch cases, loop bodies, fork branches)."""
    out = []
    for t in tasks or []:
        out.append(t)
        out += tasks_of(t.get("loopOver"))
        for case in (t.get("decisionCases") or {}).values():
            out += tasks_of(case)
        out += tasks_of(t.get("defaultCase"))
        for branch in t.get("forkTasks") or []:
            out += tasks_of(branch)
    return out


def worker_names(root=ROOT) -> set[str]:
    names = set()
    for path in (root / "harness").glob("*.py"):
        # Task names only: the pattern written in this file is not a worker's name.
        names |= set(re.findall(r'task_definition_name="([A-Za-z0-9_-]+)"', path.read_text(encoding="utf-8")))
    return names


def problems(root=ROOT, workflows=WORKFLOWS, registry_path=REGISTRY) -> list[str]:
    out = []
    workers = worker_names(root)
    defs = {p.stem for p in (workflows / "tasks").glob("*.json")}
    for path in sorted(workflows.glob("*.json")):
        wf = json.loads(path.read_text(encoding="utf-8"))
        if wf.get("version") != 1:
            out.append(f"{path.name}: version {wf.get('version')}, not 1")
        for t in tasks_of(wf.get("tasks")):
            kind, name = t.get("type"), t.get("name")
            if kind == "SIMPLE" and name not in defs:
                out.append(f"{path.name}: SIMPLE task {name} has no workflows/tasks/{name}.json")
            if kind == "SIMPLE" and name not in workers:
                out.append(f"{path.name}: SIMPLE task {name} has no worker in harness/")
            uri = str(((t.get("inputParameters") or {}).get("http_request") or {}).get("uri") or "")
            if kind == "HTTP" and any(h in uri for h in PROVIDER_HOSTS):
                ref = t.get("taskReferenceName")
                out.append(f"{path.name}: {ref} calls a model provider over HTTP: use LLM_CHAT_COMPLETE")
            if kind == "DO_WHILE":
                args = t.get("inputParameters") or {}
                if not (args.get("tokenBudget") and args.get("tokensUsed") and
                        "Number($.tokensUsed) < Number($.tokenBudget)" in str(t.get("loopCondition"))):
                    out.append(f"{path.name}: loop {t.get('taskReferenceName')} needs a token budget")
    for tool in json.loads(registry_path.read_text(encoding="utf-8"))["tools"]:
        name = tool.get("name")
        if not tool.get("description") or not isinstance(tool.get("inputSchema"), dict):
            out.append(f"tool {name}: needs a description and an inputSchema")
        if tool.get("kind") == "worker" and (name not in workers or name not in defs):
            out.append(f"tool {name}: a worker tool needs a worker in harness/ and workflows/tasks/{name}.json")
        elif tool.get("kind") == "http" and not (tool.get("request") or {}).get("uri"):
            out.append(f"tool {name}: an http tool needs request.uri")
        elif tool.get("kind") not in ("worker", "http"):
            out.append(f"tool {name}: kind must be worker or http (MCP tools come from the server at run time)")
        if tool.get("kind") == "http" and any(h in str((tool.get("request") or {}).get("uri")) for h in PROVIDER_HOSTS):
            out.append(f"tool {name}: calls a model provider over HTTP: use LLM_CHAT_COMPLETE")
    return out


def main() -> None:
    found = problems()
    for p in found:
        print("PROBLEM:", p)
    print(f"{len(found)} problem(s)")
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()

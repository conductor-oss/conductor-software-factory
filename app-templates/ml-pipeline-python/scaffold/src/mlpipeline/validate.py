"""The template's workflow rules, checked: `uv run python -m mlpipeline.validate` (scripts/check.sh runs it).

* every workflow is version 1 and starts no other workflow at a pinned version;
* every SIMPLE task has its task definition (workflows/tasks/<name>.json) and a worker in workers.py, and every
  worker and definition is used;
* every task definition retries (retryCount >= 1) and has no execution timeout and uses the server response lease by default;
* no JSON_JQ_TRANSFORM, no WAIT and no HUMAN task: the pipeline decides everything itself;
* the evaluation gate is a SWITCH on the evaluate task's decision, with the register task in its `register` case.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = PACKAGE_DIR.parents[1]
FORBIDDEN_TYPES = ("JSON_JQ_TRANSFORM", "WAIT", "HUMAN")
REGISTER_TASK = "ml_register"


def _tasks(tasks: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    for task in tasks:
        yield task
        for branch in (task.get("decisionCases") or {}).values():
            yield from _tasks(branch)
        yield from _tasks(task.get("defaultCase") or [])
        yield from _tasks(task.get("loopOver") or [])
        for fork in task.get("forkTasks") or []:
            yield from _tasks(fork)


def _gated(tasks: list[dict[str, Any]]) -> bool:
    """Every task that registers a model sits in the `register` case of a SWITCH, and at least one does."""
    gated = [
        t
        for switch in _tasks(tasks)
        if switch.get("type") == "SWITCH"
        for t in _tasks((switch.get("decisionCases") or {}).get("register") or [])
        if t.get("name") == REGISTER_TASK
    ]
    every = [t for t in _tasks(tasks) if t.get("name") == REGISTER_TASK]
    return bool(gated) and len(gated) == len(every)


def problems(root: Path = ROOT, package_dir: Path = PACKAGE_DIR) -> list[str]:
    found: list[str] = []
    workers_src = (package_dir / "workers.py").read_text(encoding="utf-8")
    workers = set(re.findall(r'task_definition_name="([^"]+)"', workers_src))
    definitions: dict[str, dict[str, Any]] = {}
    for path in sorted((root / "workflows" / "tasks").glob("*.json")):
        definition = json.loads(path.read_text(encoding="utf-8"))
        definitions[path.stem] = definition
        if definition.get("name") != path.stem:
            found.append(f"{path.name}: its name is {definition.get('name')!r}, not {path.stem!r}")
        if int(definition.get("retryCount") or 0) < 1:
            found.append(f"{path.name}: retryCount must be at least 1 (retries live in the task definition)")
        for key in ("timeoutSeconds", "responseTimeoutSeconds"):
            if int(definition.get(key) or 0) != 0:
                found.append(f"{path.name}: {key} must be 0 (no timeouts)")
    used: set[str] = set()
    workflows = sorted((root / "workflows").glob("*.json"))
    if not workflows:
        found.append("workflows/: no workflow definition")
    for path in workflows:
        workflow = json.loads(path.read_text(encoding="utf-8"))
        if workflow.get("version") != 1:
            found.append(f"{path.name}: version must be 1")
        if int(workflow.get("timeoutSeconds") or 0) != 0:
            found.append(f"{path.name}: timeoutSeconds must be 0 (no timeouts)")
        for task in _tasks(workflow.get("tasks") or []):
            kind = task.get("type") or "SIMPLE"
            ref = task.get("taskReferenceName")
            if kind in FORBIDDEN_TYPES:
                found.append(f"{path.name}: {ref} is a {kind} task, which the template forbids")
            if "version" in (task.get("subWorkflowParam") or {}):
                found.append(f"{path.name}: {ref} pins a sub-workflow version")
            if kind == "SIMPLE":
                name = str(task.get("name"))
                used.add(name)
                if name not in definitions:
                    found.append(f"{path.name}: {ref} runs {name}, which has no workflows/tasks/{name}.json")
                if name not in workers:
                    found.append(f"{path.name}: {ref} runs {name}, which no worker in workers.py serves")
        if not _gated(workflow.get("tasks") or []):
            found.append(
                f"{path.name}: {REGISTER_TASK} must run only in the `register` case of a SWITCH (the evaluation gate)"
            )
    for name in sorted((set(definitions) | workers) - used):
        found.append(f"{name}: a task definition or worker no workflow runs")
    return found


def main() -> int:
    found = problems()
    for problem in found:
        sys.stderr.write(f"- {problem}\n")
    sys.stderr.write("workflows keep the template's rules\n" if not found else f"{len(found)} problem(s)\n")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The workers: thin @worker_task wrappers over the harness's logic. Each name matches workflows/tasks/<name>.json."""
from conductor.client.worker.worker_task import worker_task

from harness import history, integrations, rules, tools


@worker_task(task_definition_name="harness_prepare")
def harness_prepare(goal: str, mcpTools: object = None) -> dict:
    registry = tools.with_mcp(tools.load_registry(), mcpTools if isinstance(mcpTools, list) else [])
    return {"messages": history.first_messages(goal), "tools": tools.specs(registry), "registry": registry}


@worker_task(task_definition_name="harness_step")
def harness_step(finishReason: str = "", toolCalls: object = None, result: object = None, registry: object = None,
                 mcpServer: str = "", turn: int = 0) -> dict:
    calls = toolCalls if isinstance(toolCalls, list) else []
    if not calls:
        answer = result if isinstance(result, str) else str(result or "")
        return {"done": "yes", "answer": answer.strip() or "(no answer)", "dynamicTasks": [], "dynamicTasksInput": {},
                "calls": [], "assistant": ""}
    fork = tools.dispatch(calls, registry or {}, mcpServer or "", int(turn or 0))
    return {"done": "no", "answer": "", **fork, "assistant": history.assistant_text(result, fork["calls"])}


@worker_task(task_definition_name="harness_observe")
def harness_observe(messages: object = None, assistant: str = "", calls: object = None, results: object = None) -> dict:
    return {"messages": history.observe(messages or [], assistant, calls or [], results or {})}


@worker_task(task_definition_name="get_time")
def get_time(timezone: str = "UTC") -> dict:
    return integrations.current_time(timezone)


@worker_task(task_definition_name="evaluate_rules")
def evaluate_rules(table: str = "", facts: object = None) -> dict:
    return {"table": table, "outcome": rules.evaluate(rules.load(table), facts if isinstance(facts, dict) else {})}

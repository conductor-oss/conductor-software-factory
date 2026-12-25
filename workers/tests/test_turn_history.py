import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import claude_agent_sdk as sdk

from common import coding_agent, turn_history


def test_ten_tool_receipts_between_polls_survive_repeated_reads_and_a_failure(monkeypatch, tmp_path):
    from conductor.client.context.task_context import _set_task_context, _clear_task_context
    from conductor.client.http.models import Task, TaskResult
    from common import conductor_config
    root, child = str(uuid4()), str(uuid4())
    def lookup(method, path):
        return {"input": {"a2aTurnHistory": True}} if root in path else {"parentWorkflowId": root}
    monkeypatch.setattr(conductor_config, "api", lookup)
    _set_task_context(Task(workflow_instance_id=child), TaskResult())
    async def stream(prompt, options):
        for i in range(10):
            tool_id = f"call-{i}"
            yield sdk.AssistantMessage(model="model", content=[
                sdk.ToolUseBlock(id=tool_id, name="Read", input={"file_path": "main.go"})])
            yield sdk.UserMessage(content=[sdk.ToolResultBlock(tool_use_id=tool_id,
                content="RECEIPT CONTENT MUST STAY PRIVATE", is_error=i == 4)])
        yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                num_turns=10, session_id="s", total_cost_usd=0, result="done")
    monkeypatch.setattr(coding_agent.sdk, "query", stream)
    try:
        with turn_history.session(turn_history.current_run(), "claude", str(tmp_path)):
            asyncio.run(coding_agent._drive("Read", sdk.ClaudeAgentOptions()))
    finally:
        _clear_task_context()
    rows = turn_history.page(root, 0)["events"]
    assert [r["sequence"] for r in rows] == list(range(1, 31))
    assert len({r["turnId"] for r in rows}) == 10
    assert [r["kind"] for r in rows[:3]] == ["started","tool","tool"]
    assert len([r for r in rows if "Read main.go" in r["text"]]) == 10
    assert sum(r["text"].endswith("completed") for r in rows) == 9
    assert rows[14]["text"].endswith("failed") and "PRIVATE" not in str(rows)
    assert turn_history.page(root, 0, 5)["hasMore"]
    assert turn_history.page(root, 5, 25)["events"] == rows[5:]
    assert turn_history.page(root, limit=2)["events"] == rows[-2:]
    assert turn_history.page(child, 0)["events"] == []


def test_parallel_sessions_commit_in_cursor_order():
    root = str(uuid4())
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda i: turn_history.append(root, str(i)), range(40)))
    events = turn_history.page(root, 0)["events"]
    assert [row["sequence"] for row in events] == list(range(1, 41))
    assert {row["text"] for row in events} == {str(i) for i in range(40)}

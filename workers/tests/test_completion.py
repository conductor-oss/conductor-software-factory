"""A step answered in one completion (common/completion.py): the todo lead of run dafabddf took 479 s and $1.98 in a
nine-request session; the same prompt in one completion took 139 s and $0.50 (2026-12-19)."""
from __future__ import annotations

import json
import os
import types

from common import completion

SCHEMA = {"type": "object", "properties": {"items": {"type": "array"}, "built": {"type": "string"}},
          "required": ["items"]}


class _Client:
    """The Messages API as far as `completion.run` uses it: each call answers the next text."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []
        self.messages = self

    def stream(self, **kw):
        self.calls.append(kw)
        text = self.answers.pop(0)
        response = types.SimpleNamespace(
            model=kw["model"], id=f"msg_{len(self.calls)}", stop_reason="end_turn",
            content=[types.SimpleNamespace(type="text", text=text, model_dump=lambda t=text: {"type": "text", "text": t})],
            usage=types.SimpleNamespace(model_dump=lambda: {"input_tokens": 1000, "output_tokens": 200}))

        class _Stream:
            def __enter__(self):
                return types.SimpleNamespace(get_final_message=lambda: response)

            def __exit__(self, *a):
                return False
        return _Stream()


def test_an_answer_that_matches_the_schema_is_the_steps_answer_and_its_files_are_written(tmp_path):
    answer = {"items": [{"id": "ui"}], "files": [{"path": ".cc/design.md", "content": "# contract\n"},
                                                 {"path": "../outside.txt", "content": "no"}]}
    client = _Client("```json\n" + json.dumps(answer) + "\n```")
    res = completion.run("plan it", worktree=str(tmp_path), model="claude-opus-4-8", schema=SCHEMA, effort="medium",
                         client=client)
    assert res["ok"] and res["structured"] == {"items": [{"id": "ui"}]} and res["num_turns"] == 1
    assert open(tmp_path / ".cc/design.md").read() == "# contract\n" and not os.path.exists(tmp_path.parent / "outside.txt")
    assert res["denials"] == ["completion file outside the tree, not written: ../outside.txt"]
    assert client.calls[0]["output_config"] == {"effort": "medium"} and '"files"' in client.calls[0]["system"]
    assert res["tokens"] == 1200 and res["cost_usd"] > 0


def test_an_answer_that_does_not_match_is_sent_back_with_what_is_wrong(tmp_path):
    client = _Client('{"built": "x"}', '{"items": []}')
    res = completion.run("plan it", worktree=str(tmp_path), model="claude-opus-4-8", schema=SCHEMA, client=client)
    assert res["ok"] and res["structured"] == {"items": []} and res["num_turns"] == 2
    retry = client.calls[1]["messages"][-1]["content"]
    assert "'items' is a required property" in retry and client.calls[0]["output_config"] == {"effort": "high"}


def test_no_matching_answer_in_three_completions_is_not_an_answer(tmp_path):
    res = completion.run("plan it", worktree=str(tmp_path), model="m", schema=SCHEMA,
                         client=_Client("no json", "[1]", '{"built": 1}'))
    assert not res["ok"] and res["num_turns"] == 3 and "no answer matched the schema" in res["error"]


def test_an_error_the_api_raises_is_a_result_the_step_falls_back_from(tmp_path):
    class _Refusing:
        messages = property(lambda self: (_ for _ in ()).throw(RuntimeError("401 invalid x-api-key")))
    res = completion.run_or_report("plan it", worktree=str(tmp_path), model="m", schema=SCHEMA, client=_Refusing())
    assert not res["ok"] and "401" in res["error"]


def test_only_a_cloud_claude_step_that_asks_answers_in_one_completion(tmp_path):
    from coding_agent.tasks import _completion_project
    from common import git
    git.ensure_ready(str(tmp_path))
    asks = {"completion": "auto", "schema": SCHEMA}
    cloud = {"agent": "claude", "model": "claude-opus-4-8"}
    prompt = "plan\n{{context}}"
    assert _completion_project(asks, cloud, [], str(tmp_path), prompt) == ""
    assert _completion_project({**asks, "completion": ""}, cloud, [], str(tmp_path), prompt) is None
    assert _completion_project(asks, {**cloud, "endpoint": "local"}, [], str(tmp_path), prompt) is None
    assert _completion_project(asks, {"agent": "codex", "model": "gpt-5"}, [], str(tmp_path), prompt) is None
    assert _completion_project(asks, cloud, ["tdd"], str(tmp_path), prompt) is None
    assert _completion_project({**asks, "resumeSessionId": "s"}, cloud, [], str(tmp_path), prompt) is None


def test_a_plan_no_kickoff_chose_an_effort_for_is_judged_from_its_request_and_files():
    """Run e67c9685 (a change to an existing game, no kickoff) planned at the backend's default, high: 31 turns in
    219 s. Judged, the game, a todo app and a workflow engine came back medium, medium and xhigh in 2 to 4 s."""
    from common import plan_effort

    class _Answer:
        def __init__(self, text):
            self.messages = self
            self.text = text

        def create(self, **kw):
            self.kw = kw
            return types.SimpleNamespace(model=kw["model"], id="m", content=[types.SimpleNamespace(type="text", text=self.text)],
                                         usage=types.SimpleNamespace(model_dump=lambda: {"input_tokens": 500, "output_tokens": 40}))
    client = _Answer('{"effort": "medium", "team": false, "why": "a theme for an existing game"}')
    got = plan_effort.judge("Add a Christmas theme", ["game/src/main.ts"], model="claude-opus-4-8", client=client)
    assert got["effort"] == "medium" and got["team"] is False and "game/src/main.ts" in client.kw["messages"][0]["content"]
    assert plan_effort.judge("x", [], model="m", client=_Answer('{"effort": "xhigh", "team": true, "why": ""}'))["team"] is True
    assert plan_effort.judge("x", [], model="m", client=_Answer("not json"))["team"] is None   # the kickoff decides
    assert plan_effort.judge("x", [], model="m", client=_Answer('{"effort": "max", "why": ""}'))["effort"] == ""
    assert plan_effort.judge("x", [], model="m", client=_Answer("not json"))["effort"] == ""
    # The same call names the stacks, the spec kind and, of the skills offered, the ones the work uses.
    client = _Answer('{"effort": "medium", "team": false, "stacks": ["go"], "spec": "none", "skills": ["go-tools"], "why": ""}')
    got = plan_effort.judge("console tetris in go", [], model="m", client=client,
                            skills=[("go-tools", "go tooling"), ("frontend-design", "web UI design")])
    assert (got["stacks"], got["spec"], got["skills"]) == (["go"], "none", ["go-tools"])
    assert "frontend-design: web UI design" in client.kw["messages"][0]["content"]
    assert client.kw["output_config"]["format"]["schema"]["properties"]["skills"]["items"]["enum"] == ["go-tools", "frontend-design"]
    failed = plan_effort.judge("x", [], model="m", client=_Answer("not json"))
    assert failed["stacks"] is None and failed["skills"] is None and failed["spec"] == ""   # everything is given



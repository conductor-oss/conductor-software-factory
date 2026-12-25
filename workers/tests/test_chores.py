import asyncio

import pytest

from common import chores


async def no_agent(*args):
    pytest.fail("A selected tool or explicit command must skip routing")


def test_the_two_selectors_use_one_catalog_with_unique_tools():
    catalog = chores.catalog()
    assert len(catalog) >= 60
    assert len({t["id"] for t in catalog}) == len(catalog)
    assert len({t["category"] for t in catalog}) >= 12
    for t in catalog:
        values = {"category": t["category"], "tool": t["id"]}
        if t["id"] == "run-an-exact-command":
            values["command"] = "git status"
        assert asyncio.run(chores.select(values, no_agent))["tool"] == t["id"]


def test_an_exact_command_in_free_text_needs_no_agent():
    plan = asyncio.run(chores.select({"description": "Run `python -m pytest tests/cart.py`"}, no_agent))
    assert plan["command"] == "python -m pytest tests/cart.py" and not plan["routed"]


def test_the_router_can_select_within_a_category_or_define_a_run_specific_chore():
    async def choose(request, candidates):
        assert all(t.category == "Investigate code" for t in candidates)
        return {"tool": "custom", "title": "Explain the event sequence", "instruction": "Trace the events and cite each producer.",
                "changesFiles": False, "command": "unrequested"}

    plan = asyncio.run(chores.select({"category":"Investigate code", "description":"Explain this event sequence"}, choose))
    assert plan["tool"] == "custom" and plan["title"] == "Explain the event sequence" and not plan["command"]
    assert plan["instruction"] == "Explain this event sequence" and not plan["writes"]
    assert "custom" not in chores.TOOLS


def test_a_command_cannot_silently_replace_an_upgrade_and_tool_ids_must_match_the_category():
    with pytest.raises(ValueError):
        chores.validate({"tool":"upgrade-a-dependency","command":"npm test"})
    with pytest.raises(ValueError):
        chores.validate({"category":"Inspect dependencies","tool":"list-tracked-files"})


def test_custom_execution_and_source_edits_are_independent_capabilities():
    async def choose(request, candidates):
        return {"tool": "custom", "changesFiles": False, "requiresExecution": True}

    plan = asyncio.run(chores.select({"description": "Exercise the two documented modes"}, choose))
    assert plan["requiresExecution"] and not plan["writes"] and not plan["command"]
    plan = asyncio.run(chores.select({"tool": "run-the-examples"}, no_agent))
    assert plan["requiresExecution"] and not plan["writes"]


def test_only_witnessed_foreground_execution_can_complete_a_requested_run():
    from swarm.chores import ChoreFeedback, agent_outcome

    watcher = ChoreFeedback("test", ".")
    report = {"complete": True, "report": "Ran a sample", "verificationCommands": ["cargo run"]}
    response = {"structured": report, "commands": watcher.commands}
    for result in (None, {"interrupted": True}, {"backgroundTaskId": "123"}, {"exit_code": 2}):
        watcher.record_command({"command": "cargo run"}, result)
        assert agent_outcome(response, True)["outcome"] == "Chore incomplete"
    watcher.record_command({"command": "ls"}, {"stdout": "samples"})
    assert agent_outcome(response, True)["outcome"] == "Chore incomplete"
    watcher.record_command({"command": "cargo run"}, {"stdout": "done"})
    assert agent_outcome(response, True)["outcome"] == "Chore completed"
    report["complete"] = False
    assert agent_outcome(response, True)["outcome"] == "Chore incomplete"


@pytest.mark.parametrize("role, expected", [("plan", "gpt-5.6-sol"), ("code", "gpt-5.6-terra")])
def test_each_agent_uses_its_profile_role_and_limits(tmp_path, monkeypatch, role, expected):
    import json
    from pathlib import Path
    from swarm import chores as worker

    definition = json.loads((Path(__file__).resolve().parents[1] / "workflows/chore.json").read_text())
    step = definition["tasks"][0 if role == "plan" else 1]
    for key in ("modelProfile", "modelPolicy", "modelPolicySource", "modelPolicySha256", "modelsConfig", "modelOverrides"):
        assert step["inputParameters"][key] == "${workflow.input." + key + "}"
    assert definition["tasks"][1]["inputParameters"]["skills"] == "${workflow.input.skills}"

    async def capture(prompt, **kwargs):
        assert kwargs["skill_role"] == role
        assert kwargs["skills"] == (inputs["skills"] if role == "code" else "none")
        assert (kwargs["backend"], kwargs["model"], kwargs["effort"]) == ("codex", expected, "low")
        assert kwargs["max_turns"] == 2 and kwargs["max_budget_usd"] == 1
        return {"ok": True}
    monkeypatch.setattr(worker, "run_coding_agent", capture)
    tier = {"agent": "codex", "model": expected, "effort": "low", "maxTurns": 2, "maxBudgetUsd": 1}
    config = {"tiers": [tier]} if role == "code" else tier
    inputs = {"modelProfile": "sample", "modelPolicy": {"version": 1, "profiles": {"sample": {"roles": {role: config}}}}}
    inputs["skills"] = {"code": ["style"]}
    asyncio.run(worker.agent("test", str(tmp_path), "test", [], role=role, inputs=inputs, max_turns=3))


def test_codex_receipts_require_a_completed_successful_command():
    from common.codex import _completed_command

    seen = set()
    item = {"type": "commandExecution", "command": "/bin/zsh -lc 'python sample.py'"}
    for fields in ({}, {"exitCode": 1}, {"exitCode": None}):
        _completed_command({**item, **fields}, seen.add)
    assert not seen
    _completed_command({**item, "exitCode": 0}, seen.add)
    assert "python sample.py" in seen


def test_google_chore_receipts_pair_the_sdk_command_with_its_successful_completion():
    from types import SimpleNamespace
    from google.antigravity.connections.local.types import RunCommandResult
    from common.antigravity import command_receipts

    receipts = set()
    before, after = command_receipts(receipts.add)
    async def exercise():
        for key in ("success", "denied", "running"):
            call = SimpleNamespace(name="run_command", id=key, args={"CommandLine": "python " + key + ".py"})
            await before.run(context=None, data=call)
        assert not receipts
        for key, output, error in (("denied", {}, "denied"), ("running", {"command_id": "42", "output": ""}, None),
                                   ("success", RunCommandResult(output="done"), None)):
            result = SimpleNamespace(name="run_command", id=key, result=output, error=error, exception=None)
            await after.run(context=None, data=result)
    asyncio.run(exercise())
    assert receipts == {"python success.py"}


def test_skipping_a_documented_example_cannot_complete_the_all_examples_chore(tmp_path):
    from common import git

    git.ensure_ready(str(tmp_path))
    doc = tmp_path / "README.md"
    doc.write_text("# Demo\n## Examples\n```sh\npython3 first.py\npython3 second.py\n```\n")
    commit = git.commit(str(tmp_path), "Document both examples")["commit"]
    doc.write_text("## Examples\n```sh\npython3 first.py\n```\n")
    expected = chores.documented_examples(str(tmp_path), commit)
    assert expected == ["python3 first.py", "python3 second.py"]
    assert "second.py" in chores.example_gaps(expected, {"python3 first.py", "cat second.py"})
    assert not chores.example_gaps(expected, set(expected))
    assert chores.example_gaps([], {"ls"})
    assert chores.requests_all_examples({"tool": "custom", "description": "run all the sample and give the output"})


def test_the_delegated_commit_returns_to_the_parent_chore_branch_and_retries_cleanly(tmp_path):
    from types import SimpleNamespace
    from common import git
    from swarm.chores import checkout, chore_collect

    repo = str(tmp_path / "repo")
    c = checkout({"repoPath": repo}, "parent")
    git.git(repo, "switch", "-c", "team")
    (tmp_path / "repo" / "answer.txt").write_text("finished")
    head = git.commit(repo, "Finish both assignments")["commit"]
    git.git(repo, "switch", c["mergeBranch"])
    team = {"head": head, "sourceHandoff": {"commit": head}, "delivered": True, "assessment": "checks passed"}
    class Task:
        input_data = {**c, "start": c["base"], "team": team}
        def to_task_result(self, status):
            return SimpleNamespace(log=lambda line: None, status=status)
    for _ in range(2):
        result = chore_collect(Task()).output_data
        assert result["sourceHandoff"]["commit"] == head and result["sourceHandoff"]["branch"] == c["branch"]
        assert git.head(c["workdir"]) == head and git.head(repo) == c["base"]


def test_parent_chore_ownership_comes_only_from_the_engine_relationship(monkeypatch):
    from common import actors, blackboard, conductor_config
    from swarm.link import _inherit_chore_owner

    posted = []
    monkeypatch.setattr(actors, "launch_record", lambda run: {"author":"human:owner@example.com"} if run=="parent" else {})
    monkeypatch.setattr(blackboard, "post_fact", lambda *args: posted.append(args))
    monkeypatch.setattr(conductor_config, "session", lambda: None)
    for kind in ("qa", "chore"):
        monkeypatch.setattr(conductor_config, "api", lambda method,path,**kw:
                            {"parentWorkflowId":"parent"} if "/child?" in path else {"workflowName":kind})
        _inherit_chore_owner("child")
        assert len(posted) == int(kind == "chore")
    assert posted[0][:3] == ("child", "human:owner@example.com", "launched")


def test_a_command_with_a_followup_request_reaches_the_lead_as_one_assignment():
    async def choose(request, candidates):
        assert not candidates and "git status" in request and "fix" in request
        return {"tool": "custom", "changesFiles": True, "instruction": request}
    plan = asyncio.run(chores.select({"command": "git status", "description": "fix stale imports"}, choose))
    assert not plan["command"] and plan["writes"] and plan["requiresExecution"]


def test_status_prints_only_prove_a_documented_example_when_the_reported_exit_was_zero():
    from common.exec import record_command_success
    receipts = set()
    command = 'python3 alpha/check.py; echo "exit=$?"'
    for output in ("", "1\nexit=23", "exit=0\nexit=1"):
        record_command_success(receipts.add, command, output)
        assert not receipts
    record_command_success(receipts.add, command, "1\nexit=0\n")
    assert "python3 alpha/check.py" in receipts


def test_the_original_inventory_includes_project_specific_runners_and_excludes_transcript_output(tmp_path):
    from common import git

    repo = str(tmp_path)
    git.ensure_ready(repo)
    (tmp_path / "README.md").write_text(
        "## Examples\n```sh\nmake demo\n```\n```console\n$ bun sample.ts\nHello\n```\n")
    head = git.commit(repo, "Document example commands")["commit"]
    assert chores.documented_examples(repo, head) == ["bun sample.ts", "make demo"]


def test_the_router_preserves_requested_edits_when_a_catalog_investigation_only_reads():
    async def choose(request, candidates):
        return {"tool": "find-callers", "changesFiles": True}

    plan = asyncio.run(chores.select({"description": "Find stale callers and update them"}, choose))
    assert plan["tool"] == "custom" and plan["writes"] and "update them" in plan["instruction"]


def test_delegation_keeps_the_chore_commit_model_and_budget_and_cannot_recurse():
    import json
    from pathlib import Path

    definition = json.loads((Path(__file__).parents[1] / "workflows/chore.json").read_text())
    routes = next(t for t in definition["tasks"] if t["taskReferenceName"] == "route")["decisionCases"]
    child, collect, _ = routes["swarm"]
    assert child["subWorkflowParam"] == {"name": "swarm"}
    inputs = child["inputParameters"]
    assert (inputs["base"], inputs["ceilingUsd"]) == ("${work.output.head}", "${work.output.remainingUsd}")
    assert inputs["maxWidth"] == 2 and inputs["publish"] == "none"
    assert inputs["modelPolicy"] == "${workflow.input.modelPolicy}" and inputs["skills"] == "${workflow.input.skills}"
    assert collect["name"] == "chore_collect"
    first, second = routes["investigate"][0]["forkTasks"]
    for branch in (first, second):
        assert len(branch) == 1 and branch[0]["name"] == "chore_lead"
        specialist = branch[0]["inputParameters"]
        assert specialist["remainingUsd"] == "${work.output.specialistUsd}"
        assert specialist["assignment"] and not specialist.get("allowDelegation")

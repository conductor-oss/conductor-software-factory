"""The round's time sinks of run b74d3da7: a session kept alive after its result, a boot break found only after
the round, an item chain, a review fixing everything itself."""
from __future__ import annotations

import asyncio

import pytest
import time

from common import coding_agent, git
from swarm import team
from swarm.tasks import swarm_dispatch


def test_a_session_ends_soon_after_its_result_is_accepted(monkeypatch):
    monkeypatch.setattr(coding_agent, "RESULT_GRACE_S", 0.2)

    async def stream():
        yield "result handed in"
        await asyncio.sleep(30)  # the CLI waiting on a command it moved to the background
        yield "never seen"
    done = {"at": None}

    async def drive():
        seen = []
        async for m in coding_agent._until_result(stream(), done):
            seen.append(m)
            done["at"] = time.monotonic()
        return seen
    started = time.monotonic()
    assert asyncio.run(drive()) == ["result handed in"] and time.monotonic() - started < 5


def test_chains_longer_than_two_are_a_plan_problem():
    items = [{"id": "core", "dependsOn": []}, {"id": "eval", "dependsOn": ["core"]}, {"id": "fn", "dependsOn": ["eval"]},
             {"id": "pair", "dependsOn": ["core"]}]
    problems = team.chain_problems(items)
    assert len(problems) == 1 and "core -> eval -> fn" in problems[0]
    assert team.chain_problems(items[:2] + items[3:]) == []


def _it(iid, *deps):
    return {"id": iid, "title": iid, "brief": iid, "kind": "api", "rung": 0, "dependsOn": list(deps)}


def test_a_session_at_its_turn_limit_hands_in_its_result(monkeypatch):
    calls = []

    async def fake_drive(prompt, options, on_turn=None):
        calls.append((prompt, getattr(options, "resume", None), getattr(options, "max_turns", None)))
        return {"status": "success", "structured": {"delivered": False, "items": [{"id": "fix-save"}]},
                "num_turns": 2, "cost_usd": 0.1, "turns": [], "turn_log": [], "session_id": "s1"}
    monkeypatch.setattr(coding_agent, "_drive", fake_drive)
    import claude_agent_sdk as sdk
    first = {"status": "error_max_turns", "structured": None, "session_id": "s1", "num_turns": 26, "cost_usd": 1.5,
             "turns": [], "turn_log": []}
    res = asyncio.run(coding_agent._hand_in_after_turn_limit(first, sdk.ClaudeAgentOptions(max_turns=25)))
    assert res["status"] == "success" and res["structured"]["items"][0]["id"] == "fix-save"
    assert res["num_turns"] == 28 and abs(res["cost_usd"] - 1.6) < 1e-9
    assert calls == [(coding_agent.HAND_IN_PROMPT, "s1", coding_agent.HAND_IN_TURNS)]  # the same session, resumed


def test_no_item_is_dropped_and_a_dependent_waits_only_for_what_it_depends_on(
        tmp_path, monkeypatch, fake_task_input, round_graph):
    """A width never drops items (run 09a229e8 lost 24 of 35), and it no longer cuts the round into batches: a wave
    of 40 cut into batches of the width ran as four forks in a row, each waiting for its slowest item. `uses-base`
    starts when `base` is built, whatever the leaves beside it are doing."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    plan = [_it("leaf-1"), _it("leaf-2"), _it("leaf-3"), _it("base"), _it("uses-base", "base")]
    out = swarm_dispatch(fake_task_input(items=plan, round=1, runId="run-width", workdir=work, maxWidth=2)).output_data
    before, _ = round_graph(out)
    assert before == {"item_leaf-1_r1": set(), "item_leaf-2_r1": set(), "item_leaf-3_r1": set(), "build_base_r1": set(),
                      "item_base_r1": {"build_base_r1"}, "item_uses-base_r1": {"build_base_r1"}}   # nothing dropped
    assert sorted(out["batches"][0]) == sorted(x["id"] for x in plan) and out["count"] == 5   # one stage


def test_ids_sharing_their_first_40_characters_get_different_task_names():
    from swarm import tasks
    a = "primary-dashboard-design-primary-dashboard-filters-check"
    b = "primary-dashboard-design-primary-dashboard-summary-check"
    assert tasks._ref(a) != tasks._ref(b) and len(tasks._ref(a)) <= 40
    assert tasks._ref("short-id") == "short-id"  # short ids keep their names


def test_a_continuation_resumes_from_the_phase_the_earlier_run_stopped_in(tmp_path):
    import json
    from swarm import tasks
    work = tmp_path / "w"
    work.mkdir()
    follow = {"continueFrom": "run-1"}
    assert tasks._resume_phase(str(work), {}) == "new"  # a new request starts at the beginning
    assert tasks._resume_phase(str(work), follow) == "design"  # stopped in design: design continues
    (work / "design").mkdir()
    (work / "design" / "architecture.md").write_text("x")
    assert tasks._resume_phase(str(work), follow) == "plan"  # design done: the lead plans from it
    (work / ".cc").mkdir()
    (work / ".cc" / "checks.json").write_text(json.dumps([{"id": "a", "command": "true"}]))
    assert tasks._resume_phase(str(work), follow) == "build"  # planned: straight to the rounds
    assert tasks._resume_phase(str(work), {"description": "Follow-up to an earlier swarm run (\"x\")."}) == "build"


def test_no_session_command_runs_in_the_background_or_past_its_limit(tmp_path, monkeypatch):
    """Run 2678a14f: the CLI moved a verifier's hung socket script into the background and the session sat 95 minutes."""
    import asyncio
    from common import git
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    seen = {}

    class Stop(Exception):
        pass

    def capture(**opts):
        seen.update(opts)
        raise Stop
    monkeypatch.setattr(coding_agent.sdk, "ClaudeAgentOptions", capture)
    with pytest.raises(Stop):
        asyncio.run(coding_agent.run_coding_agent("hi", worktree=work))
    env = seen["env"]
    assert env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"] == "1"
    assert int(env["BASH_DEFAULT_TIMEOUT_MS"]) == 300000 and int(env["BASH_MAX_TIMEOUT_MS"]) == 600000


def test_build_agents_never_run_the_acceptance_checks_and_nothing_runs_as_an_item_lands():
    """The round's measurement measures what the round did, once: agents were told to run their part's checks
    (`run-check`), and each release ran the smoke checks, all of which the measurement then ran again (run de72e191)."""
    import inspect
    from pathlib import Path
    from common import coding_agent
    prompt = (Path(__file__).resolve().parents[1] / "defaults" / "prompts" / "swarm_work.md").read_text()
    assert "run-check" not in prompt and "DO NOT RUN THE ACCEPTANCE CHECKS" in prompt
    assert "check_runner" not in inspect.getsource(coding_agent)
    from swarm import tasks
    assert "_run_smoke" not in inspect.getsource(tasks) and "smokeChecks" not in inspect.getsource(tasks)

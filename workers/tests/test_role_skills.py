"""Skills for a chosen role, required skills, and the skills of Claude Code plugins (common/skills.py). A build run on
example-project (b184d754) was accepted by its own review; a person's `conductor-dev:team-review` then found what it
had missed. The factory could not have used that review: the search never looked in the plugins, a run's skills went
to every agent alike, and a skill was only ever offered."""
from __future__ import annotations

import asyncio
import json
import os

import pytest

from common import skills


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def plugins(tmp_path, monkeypatch):
    """A Claude Code home with one plugin installed (a skill and two commands) and one switched off."""
    home = tmp_path / "claude"
    root = home / "plugins/cache/example-skills/conductor-dev/0.1.0"
    old = home / "plugins/cache/example-skills/conductor-dev/0.0.9"
    _write(root / "skills/conductor-bug-fix/SKILL.md",
           "---\nname: conductor-bug-fix\ndescription: Fix a Conductor bug\n---\nLoad `references/patterns.md`.\n")
    _write(root / "commands/team-review.md",
           "---\ndescription: Run every team persona over a PR\nargument-hint: [pr]\n---\n\nYou are running a review.\n")
    _write(root / "commands/review-as.md", "# Review as one persona\n\nsteps\n")
    _write(root / "personas/dale.md", "Dale\n")
    _write(root / "references/patterns.md", "patterns\n")
    _write(old / "commands/team-review.md", "---\ndescription: the old version\n---\n")
    off = home / "plugins/cache/m/other/1.0"
    _write(off / "commands/hidden.md", "---\ndescription: hidden\n---\n")
    _write(home / "plugins/installed_plugins.json", json.dumps({"version": 2, "plugins": {
        "conductor-dev@example-skills": [
            {"scope": "user", "installPath": str(old), "version": "0.0.9", "lastUpdated": "2026-09-01T00:00:00Z"},
            {"scope": "user", "installPath": str(root), "version": "0.1.0", "lastUpdated": "2026-10-15T21:08:57Z"}],
        "other@m": [{"scope": "user", "installPath": str(off), "version": "1.0"}]}}))
    _write(home / "settings.json", json.dumps({"enabledPlugins": {"conductor-dev@example-skills": True,
                                                                  "other@m": False}}))
    monkeypatch.setattr(skills, "claude_home", lambda: str(home))
    return root


def test_a_plugins_skills_and_commands_are_found_under_the_plugins_name(plugins):
    found = {s.name: s for s in skills.discover()}
    assert sorted(found) == ["conductor-dev:conductor-bug-fix", "conductor-dev:review-as", "conductor-dev:team-review"]
    team = found["conductor-dev:team-review"]
    # The installed version, not an older copy left in the cache; and a command's description is its front matter's.
    assert team.source == os.path.realpath(plugins) and team.manifest == "commands/team-review.md"
    assert team.description == "Run every team persona over a PR"
    # A command with no front matter is described by its first line of prose.
    assert found["conductor-dev:review-as"].description == "Review as one persona"
    assert found["conductor-dev:conductor-bug-fix"].manifest == "skills/conductor-bug-fix/SKILL.md"


def test_a_plugin_command_is_copied_with_its_plugin_and_listed_with_where_its_references_are(plugins):
    kit = skills.prepare(None, "conductor-dev:team-review")
    copy = os.path.join(kit["dir"], "conductor-dev-team-review")
    assert os.path.isfile(os.path.join(copy, "commands/team-review.md"))
    assert os.path.isfile(os.path.join(copy, "personas/dale.md"))  # what the command reads from its plugin
    assert f"(file: {copy}/commands/team-review.md; it is part of a plugin, whose folder is {copy}" in kit["text"]
    assert not os.path.exists(os.path.join(str(plugins), ".build"))  # nothing written into the plugin


def test_no_plugins_installed_finds_none(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "claude_home", lambda: str(tmp_path / "nothing"))
    assert skills.plugin_skills() == []


def test_a_role_list_reaches_only_that_role():
    value = {"*": "none", "review": ["conductor-dev:team-review"], "code": ["conductor-dev:conductor-bug-fix"]}
    assert skills.for_role(value, "review") == (["conductor-dev:team-review"], [])
    assert skills.for_role(value, "code") == (["conductor-dev:conductor-bug-fix"], [])
    assert skills.for_role(value, "design") == ([], [])
    # The run's own list goes to every role; all stays all.
    assert skills.for_role({"*": ["all"], "review": ["x"]}, "review")[0] == "all"
    assert skills.for_role({"*": "dg", "review": ["x"]}, "review")[0] == ["dg", "x"]
    assert skills.for_role("dg", "review") == (["dg"], [])  # the run-wide form is unchanged
    assert skills.for_role(json.dumps(value), "code")[0] == ["conductor-dev:conductor-bug-fix"]  # as the form sends it


def test_a_role_that_is_not_one_of_the_model_policys_is_refused():
    with pytest.raises(ValueError, match="reviewer"):
        skills.plan({"reviewer": ["x"]})


def test_a_required_skill_is_named_with_how_it_runs():
    value = {"review": [{"name": "conductor-dev:team-review", "required": True, "subagents": True, "maxPasses": 2}]}
    sel, required = skills.for_role(value, "review")
    assert sel == "all" and required == [{"name": "conductor-dev:team-review", "required": True, "subagents": True,
                                          "maxPasses": 2}]
    assert skills.for_role(value, "code")[1] == []
    assert skills.needs_subagents(required) == ["conductor-dev:team-review"]


def test_a_roles_default_comes_from_the_worker_unless_the_run_names_that_role(monkeypatch):
    monkeypatch.setenv("CONDUCTOR_SKILLS_REVIEW", '[{"name": "team", "required": true}]')
    assert skills.for_role("dg", "review") == (["dg", "team"], [{"name": "team", "required": True, "subagents": False}])
    assert skills.for_role("dg", "code") == (["dg"], [])
    assert skills.for_role({"*": "dg", "review": "other"}, "review") == (["dg", "other"], [])


def test_a_skills_list_that_is_not_json_stops_rather_than_naming_a_skill_nobody_has(monkeypatch):
    monkeypatch.setenv("CONDUCTOR_SKILLS_REVIEW", '[{"name": "team"')
    with pytest.raises(ValueError, match="not JSON"):
        skills.for_role("dg", "review")
    with pytest.raises(ValueError, match="not JSON"):
        skills.selection('["dg"')


def test_a_required_skill_is_an_instruction_and_its_findings_are_part_of_the_answer(plugins):
    kit = skills.prepare(None, {"*": "none", "review": [{"name": "conductor-dev:team-review", "required": True}]},
                         role="review")
    assert kit["names"] == ["conductor-dev:team-review"]  # a required skill is offered too
    assert "## Required skills" in kit["requiredText"] and "conductor-dev:team-review (instructions: " in kit["requiredText"]
    assert "`skillFindings`" in kit["requiredText"] and "is\nnot accepted" not in kit["requiredText"]
    schema = skills.with_findings({"type": "object", "properties": {"accepted": {"type": "boolean"}},
                                   "required": ["accepted"]}, kit["required"])
    assert schema["required"] == ["accepted", "skillFindings"] and "skillFindings" in schema["properties"]
    assert skills.with_findings({"type": "object"}, []) == {"type": "object"}
    assert skills.unapplied({"accepted": True}, kit["required"]) == ["conductor-dev:team-review"]
    assert skills.unapplied({"skillFindings": [{"skill": "conductor-dev:team-review", "findings": []}]},
                            kit["required"]) == []
    assert skills.prepare(None, "none", role="review")["requiredText"] == ""


def test_a_plan_is_handed_on_by_role_whatever_it_gives():
    assert skills.compact(skills.plan("dg,x")) == {"*": ["dg", "x"]}
    assert skills.compact(skills.plan("all"), keep=["a", "b"]) == {"*": ["a", "b"]}
    assert skills.compact(skills.plan({"*": "all", "review": [{"name": "a", "required": True}]}), keep=["a", "b"]) == \
        {"*": ["a", "b"], "review": [{"name": "a", "required": True, "subagents": False}]}
    p = skills.plan({"*": "dg", "review": [{"name": "t", "required": True}, "u"]})
    assert skills.compact(p) == {"*": ["dg"], "review": [{"name": "t", "required": True, "subagents": False}, "u"]}
    assert skills.plan_names(p) == ["dg", "t", "u"]


# ───────────────────────── the agent that must apply a skill ─────────────────────────
TEAM = {"name": "conductor-dev:team-review", "required": True}


def _fake_claude(monkeypatch, captured, structured=None):
    import common.coding_agent as ca

    async def fake_drive(prompt, options, on_turn=None):
        captured.update(prompt=prompt, options=options)
        return {"ok": True, "status": "success", "result": "ok", "structured": structured}
    monkeypatch.setattr(ca, "_drive", fake_drive)
    return ca


def test_the_session_is_told_to_apply_the_skill_and_its_answer_must_carry_the_findings(plugins, tmp_path, monkeypatch):
    captured = {}
    ca = _fake_claude(monkeypatch, captured, structured={"accepted": True})
    schema = {"type": "object", "properties": {"accepted": {"type": "boolean"}}, "required": ["accepted"]}
    res = asyncio.run(ca.run_coding_agent("review it", worktree=str(tmp_path / "w"), output_schema=schema,
                                          skills={"*": "none", "review": [TEAM]}, skill_role="review"))
    assert "## Required skills" in captured["prompt"] and "conductor-dev:team-review (instructions:" in captured["prompt"]
    assert "skillFindings" in captured["options"].output_format["schema"]["required"]
    assert res["skillsRequired"] == ["conductor-dev:team-review"] and res["skillsUnapplied"] == ["conductor-dev:team-review"]
    # The same run's implementer is neither told nor asked.
    res = asyncio.run(ca.run_coding_agent("build it", worktree=str(tmp_path / "w"), output_schema=schema,
                                          skills={"*": "none", "review": [TEAM]}, skill_role="code"))
    assert "Required skills" not in captured["prompt"] and "skillFindings" not in captured["options"].output_format["schema"]["properties"]
    assert "skillsRequired" not in res


def test_a_skill_that_starts_sub_agents_gets_the_sub_agent_tool(plugins, tmp_path, monkeypatch):
    captured = {}
    ca = _fake_claude(monkeypatch, captured)
    asyncio.run(ca.run_coding_agent("review it", worktree=str(tmp_path / "w"), skills={"review": [{**TEAM, "subagents": True}]},
                                    skill_role="review", tools=["Read", "Grep", "Glob"],
                                    disallowed_tools=["Agent", "WebFetch"]))
    o = captured["options"]
    assert "Agent" in o.tools and "Agent" in o.allowed_tools and "Agent" not in o.disallowed_tools
    assert "WebFetch" in o.disallowed_tools and "Read" in o.allowed_tools
    asyncio.run(ca.run_coding_agent("review it", worktree=str(tmp_path / "w"), skills={"review": [TEAM]},
                                    skill_role="review"))
    assert "Agent" not in captured["options"].allowed_tools


def _session(structured, seen):
    async def fake_run(prompt, **kw):
        seen.update(kw, prompt=prompt)
        from common import skills as s
        required = s.for_role(kw.get("skills"), kw.get("skill_role"))[1]
        return {"ok": True, "status": "success", "result": "done", "structured": structured, "session_id": "s",
                "num_turns": 1, "turns": [], "tokens": 1, "cost_usd": 0.01, "denials": [], "denied_writes": [],
                "turn_log": [], "error": None, "model": kw.get("model") or "m",
                **({"skillsRequired": [e["name"] for e in required],
                    "skillsUnapplied": s.unapplied(structured, required)} if required else {})}
    return fake_run


def _repo(tmp_path):
    from common import git
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    git.ensure_repo(str(repo))
    return repo


def test_a_review_that_ignores_its_required_skill_is_not_accepted(plugins, tmp_path, monkeypatch, fake_task_input):
    import coding_agent.tasks as worker
    seen = {}
    monkeypatch.setattr(worker, "run_coding_agent", _session({"accepted": True, "notes": "fine", "fixed": []}, seen))
    task = fake_task_input(worktreePath=str(_repo(tmp_path)), prompt="review", modelRole="review",
                           skills={"review": [TEAM]}, schema={"type": "object"})
    task.task_id = "role-skills-unapplied"
    out = worker.coding_agent(task)
    assert out.status == "FAILED" and "required skill(s) conductor-dev:team-review" in out.reason_for_incompletion
    assert out.output_data["skillsUnapplied"] == ["conductor-dev:team-review"] and seen["skill_role"] == "review"
    found = {"accepted": True, "notes": "", "fixed": [], "skillFindings": [{
        "skill": "conductor-dev:team-review", "summary": "1 blocking", "report": "",
        "findings": [{"severity": "blocking", "title": "mask bypassed", "file": "M.java:3", "detail": "x",
                      "persona": "Dale"}]}]}
    monkeypatch.setattr(worker, "run_coding_agent", _session(found, seen))
    task.task_id = "role-skills-applied"
    data = worker.coding_agent(task).output_data
    assert data["skillsUnapplied"] == [] and data["skillFindings"][0]["findings"][0]["title"] == "mask bypassed"
    assert data["skillPersonas"] == [{"skill": "conductor-dev:team-review", "personas": [
        {"persona": "Dale", "findings": [{"severity": "blocking", "title": "mask bypassed", "file": "M.java:3"}]}]}]
    # The lead's round review runs on the review models and is the lead: a step names that (skillRole).
    task = fake_task_input(worktreePath=str(_repo(tmp_path)), prompt="judge", modelRole="review", skillRole="design",
                           skills={"review": [TEAM]}, schema={"type": "object"})
    task.task_id = "role-skills-lead"
    assert worker.coding_agent(task).status == "COMPLETED" and seen["skill_role"] == "design"


def test_a_skill_that_starts_sub_agents_runs_its_role_on_claude_and_says_so(plugins, tmp_path, monkeypatch, fake_task_input):
    import coding_agent.tasks as worker
    seen = {}
    monkeypatch.setattr(worker, "run_coding_agent", _session(None, seen))
    resolution = {"profile": "p", "roles": {"review": {"tiers": [{"agent": "codex", "model": "gpt-5.6-sol"}]},
                                            "code": {"tiers": [{"agent": "claude", "model": "claude-opus-5-5"}]}}}
    monkeypatch.setattr(worker, "select_role_tier", lambda i, role, worktree: (
        {"agent": "codex", "model": "gpt-5.6-sol", "maxTurns": 5}, resolution))
    task = fake_task_input(worktreePath=str(_repo(tmp_path)), prompt="review", modelRole="review",
                           skills={"review": [{**TEAM, "subagents": True}]}, failSoft=True)
    task.task_id = "role-skills-subagents"
    out = worker.coding_agent(task).output_data
    assert seen["backend"] == "claude" and seen["model"] == "claude-opus-5-5"
    assert "instead of the profile's codex gpt-5.6-sol" in out["backendOverride"] and "starts sub-agents" in out["backendOverride"]
    assert worker.claude_tier({"roles": {}}, "review", {"agent": "codex", "model": "x"})["agent"] == "claude"


def test_a_skill_that_only_mentions_sub_agents_does_not_start_them(plugins):
    for i, text in enumerate(["Do not use sub-agents: review the diff yourself.",
                              "This review never dispatches subagents.",
                              "Without sub-agents, read every file once.",
                              "Sub-agents are not needed here; the Task tool is off."]):
        _write(plugins / f"commands/solo{i}.md", f"---\ndescription: solo\n---\n{text}\n")
    _write(plugins / "commands/fan.md", "---\ndescription: fan out\n---\nDo not edit files. Use the Agent tool to read "
                                        "each module in parallel.\n")
    found = {s.name: s for s in skills.discover()}
    assert [n for n in found if n.startswith("conductor-dev:solo") and skills.starts_subagents(found[n])] == []
    assert skills.starts_subagents(found["conductor-dev:fan"])
    # A "no" earlier in the sentence is not the verb's: the skill still starts sub-agents.
    assert skills._directs_subagents("If no PR is given, dispatch one subagent per persona.")


def test_a_required_skill_the_worker_does_not_have_fails_the_step_without_starting_a_session(
        plugins, tmp_path, monkeypatch, fake_task_input):
    """The agent would be told to apply a skill it was not given, and each try refused for not applying it."""
    import coding_agent.tasks as worker
    seen = {}
    monkeypatch.setattr(worker, "run_coding_agent", _session({"accepted": True}, seen))
    task = fake_task_input(worktreePath=str(_repo(tmp_path)), prompt="review", modelRole="review",
                           skills={"review": [{"name": "conductor-dev:absent", "required": True}]})
    task.task_id = "role-skills-absent"
    res = worker.coding_agent(task)
    assert res.status == "FAILED_WITH_TERMINAL_ERROR" and "conductor-dev:absent" in res.reason_for_incompletion
    assert seen == {}


def test_a_malformed_plugin_list_is_logged_with_its_file(plugins, caplog):
    path = os.path.join(skills.claude_home(), "plugins", "installed_plugins.json")
    with open(path, "w") as fh:
        fh.write("{not json")
    with caplog.at_level("WARNING", logger=skills.log.name):
        assert skills.plugin_skills() == []
    assert path in caplog.text and "not valid JSON" in caplog.text


def test_a_required_skill_whose_instructions_start_sub_agents_runs_on_claude_without_being_marked(
        plugins, tmp_path, monkeypatch, fake_task_input):
    # As team-review's command says it: "Dispatch one subagent per persona ... multiple Task tool calls".
    _write(plugins / "commands/panel.md", "---\ndescription: a panel review\n---\nDispatch one subagent per persona, "
                                          "in one message with multiple Task tool calls.\n")
    found = {s.name: s for s in skills.discover()}
    assert skills.starts_subagents(found["conductor-dev:panel"])
    assert not skills.starts_subagents(found["conductor-dev:conductor-bug-fix"])
    panel = {"name": "conductor-dev:panel", "required": True}
    assert skills.needs_subagents([panel, {"name": "conductor-dev:conductor-bug-fix", "required": True}],
                                  list(found.values())) == ["conductor-dev:panel"]
    # The launch form shows it as a note, read from the same place.
    assert {s["name"]: s["subagents"] for s in skills.installed()}["conductor-dev:panel"] is True
    import coding_agent.tasks as worker
    seen = {}
    monkeypatch.setattr(worker, "run_coding_agent", _session(None, seen))
    monkeypatch.setattr(worker, "select_role_tier", lambda i, role, worktree: (
        {"agent": "codex", "model": "gpt-5.6-sol", "maxTurns": 5}, {"profile": "p", "roles": {}}))
    task = fake_task_input(worktreePath=str(_repo(tmp_path)), prompt="review", modelRole="review",
                           skills={"review": [panel]}, failSoft=True)
    task.task_id = "role-skills-detected"
    out = worker.coding_agent(task).output_data
    assert seen["backend"] == "claude" and "conductor-dev:panel starts sub-agents" in out["backendOverride"]
    # A required skill that starts none keeps the profile's backend.
    seen.clear()
    task = fake_task_input(worktreePath=str(_repo(tmp_path)), prompt="review", modelRole="review",
                           skills={"review": [{"name": "conductor-dev:conductor-bug-fix", "required": True}]}, failSoft=True)
    task.task_id = "role-skills-not-detected"
    out = worker.coding_agent(task).output_data
    assert seen["backend"] == "codex" and not out.get("backendOverride")


def test_a_resumed_session_is_not_asked_for_the_skill_again(plugins, tmp_path, monkeypatch):
    captured = {}
    ca = _fake_claude(monkeypatch, captured, structured={"answer": "yes"})
    res = asyncio.run(ca.run_coding_agent("one more question", worktree=str(tmp_path / "w"), resume_session_id="s1",
                                          output_schema={"type": "object"}, skills={"review": [TEAM]}, skill_role="review"))
    assert "Required skills" not in captured["prompt"] and "skillsUnapplied" not in res
    assert captured["options"].output_format["schema"] == {"type": "object"}


def _agents(flow):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    d = json.load(open(os.path.join(here, "workflows", f"{flow}.json")))

    def walk(ts):
        for t in ts:
            yield t
            for k in ("loopOver", "defaultCase"):
                yield from walk(t.get(k) or [])
            for br in t.get("forkTasks") or []:
                yield from walk(br)
            for v in (t.get("decisionCases") or {}).values():
                yield from walk(v)
    return d, [t for t in walk(d["tasks"]) if t.get("name") == "coding_agent"]


def test_a_pull_request_review_passes_its_skills_to_its_review_agent():
    flow, agents = _agents("pr_review")
    assert "skills" in flow["inputParameters"] and flow["inputTemplate"]["skills"] == ""
    review = next(t for t in agents if t["taskReferenceName"] == "review")
    assert review["inputParameters"]["skills"] == "${workflow.input.skills}"
    assert review["inputParameters"]["modelRole"] == "review"


def test_the_leads_round_review_takes_the_leads_skills_not_a_reviewers():
    _, agents = _agents("swarm")
    evaluate = next(t for t in agents if t["taskReferenceName"] == "evaluate")
    assert evaluate["inputParameters"]["modelRole"] == "review" and evaluate["inputParameters"]["skillRole"] == "design"


def test_setup_checks_every_roles_names_and_hands_the_sessions_the_plan(plugins, tmp_git_repo, fake_task_input):
    from swarm.tasks import swarm_setup
    value = {"*": "none", "review": [{"name": "conductor-dev:team-review", "required": True}],
             "code": ["conductor-dev:conductor-bug-fix"]}
    out = swarm_setup(fake_task_input(repoPath=str(tmp_git_repo), description="x", runId="run-role-skills",
                                      skills=value)).output_data
    assert out["skills"] == {"*": [], "review": [{"name": "conductor-dev:team-review", "required": True, "subagents": False}],
                             "code": ["conductor-dev:conductor-bug-fix"]}
    assert skills.for_role(out["skills"], "review")[1][0]["name"] == "conductor-dev:team-review"
    bad = swarm_setup(fake_task_input(repoPath=str(tmp_git_repo), description="x", runId="run-role-skills2",
                                      skills={"*": "all", "review": ["conductor-dev:nope"]}))
    assert "conductor-dev:nope" in bad.reason_for_incompletion


# ───────────────────────── a build run's review loop ─────────────────────────
def _review_out(findings, *, unapplied=False):
    entry = {"skill": "conductor-dev:team-review", "summary": "", "report": "## Dale\n1. BLOCKING x\n",
             "findings": findings}
    structured = {"accepted": True, "notes": "does its part", "fixed": [],
                  **({} if unapplied else {"skillFindings": [entry]})}
    return {"status": "success" if not unapplied else "skill_not_applied", "structured": structured,
            "skillsRequired": ["conductor-dev:team-review"],
            "skillsUnapplied": ["conductor-dev:team-review"] if unapplied else [],
            "skillFindings": [] if unapplied else [entry],
            "skillPersonas": [] if unapplied else [{"skill": "conductor-dev:team-review", "personas": [
                {"persona": "Dale", "findings": [{"severity": "blocking", "title": "x", "file": ""}]}]}],
            "backendOverride": "runs on Claude instead of the profile's codex: its required skill starts sub-agents"}


def _release(fake_task_input, run, rnd, item, review, work):
    from swarm.tasks import swarm_item_release
    return swarm_item_release(fake_task_input(
        runId=run, round=rnd, workdir=work,
        item=item if isinstance(item, dict) else {"id": item, "title": item, "brief": "b", "kind": "feature", "rung": 0},
        work={"status": "success", "structured": {"summary": "fixed", "done": True, "files": ["M.java"]}},
        review=review, reviewing="review", rung=0, maxRung=0)).output_data


def _decide(fake_task_input, run, rnd, work, *, rulings=(), items=(), green=True, max_rounds=8):
    from swarm.tasks import swarm_round
    skills_value = {"review": [{"name": "conductor-dev:team-review", "required": True, "subagents": True}]}
    fold = swarm_round(fake_task_input(runId=run, round=rnd, workdir=work, repoPath=work, skills=skills_value)).output_data
    out = swarm_round(fake_task_input(
        runId=run, round=rnd, workdir=work, repoPath=work, allGreen=green, ceilingUsd=0, verifiers="0",
        maxRounds=max_rounds, skills=skills_value,
        evaluation={"structured": {"delivered": True, "assessment": "", "items": list(items),
                                   "findingRulings": list(rulings)}})).output_data
    return fold, out


def _findings(run):
    from common import blackboard as bb, skill_review
    return [f["data"] for f in bb.read_facts(run, kind=skill_review.PASS_KIND)]


def test_a_review_that_ignored_its_required_skill_accepts_nothing(tmp_path, fake_task_input, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    git.ensure_ready(str(tmp_path / "w"))
    out = _release(fake_task_input, "run-unapplied", 1, "fix-mask", _review_out([], unapplied=True), str(tmp_path / "w"))
    assert out["accepted"] is False and out["again"] is True
    assert "did not apply the required skill(s) conductor-dev:team-review" in out["next"]["brief"]


def test_the_review_skills_findings_reach_the_lead_and_go_round_until_the_lead_settles_them(tmp_path, fake_task_input,
                                                                                             monkeypatch):
    """Round 1: the review finds a blocking and a major finding; the lead reads them with their ids, fixes one and
    leaves the other, which the harness hands out. Round 2: the fixed one is gone, the other comes back unchanged and
    the lead declines it: settled, and the run is delivered. The run page's facts hold each pass and why it stopped."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git, skill_review
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    run = "run-skill-loop"
    blocking = {"severity": "blocking", "title": "Mask is bypassed for nested maps", "file": "M.java:40",
                "detail": "nested values print", "persona": "Dale"}
    major = {"severity": "major", "title": "No test for arrays", "file": "MTest.java", "detail": "", "persona": "Alex"}
    nit = {"severity": "nit", "title": "naming", "file": "M.java", "detail": "", "persona": "Dale"}
    rel = _release(fake_task_input, run, 1, "fix-mask", _review_out([blocking, major, nit]), work)
    assert rel["accepted"] is True
    from common import blackboard as bb
    report = [f["data"] for f in bb.read_facts(run, kind="swarm_report")][-1]
    assert "Mask is bypassed for nested maps" in report["reviewNotes"] and "report" not in report["skillFindings"][0]
    ids = {f["title"]: f["id"] for f in skill_review.pass_of(1, report["skillFindings"])["findings"]}

    fold, out = _decide(fake_task_input, run, 1, work, rulings=[
        {"id": ids["Mask is bypassed for nested maps"], "ruling": "fix", "reason": "real"}],
        items=[{"id": "fix-nested", "title": "t", "brief": "b", "kind": "fix", "rung": 0, "dependsOn": [],
                "fixes": [ids["Mask is bypassed for nested maps"]]}])
    lead_reads = next(r for r in fold["reports"] if r.get("skillReview"))
    assert ids["No test for arrays"] in lead_reads["skillReview"] and "`findingRulings`" in lead_reads["reason"]
    assert out["delivered"] is False
    handed = [x for x in out["items"] if x.get("group") == "finding"]
    assert [x["fixes"] for x in handed] == [[ids["No test for arrays"]]]  # the lead's item has the other one
    assert "No test for arrays" in handed[0]["brief"]
    assert _findings(run)[-1]["decision"]["counts"] == [2] and not _findings(run)[-1]["decision"]["stop"]
    assert _findings(run)[-1]["reviews"][0]["personas"][0]["personas"][0]["persona"] == "Dale"
    assert "starts sub-agents" in _findings(run)[-1]["reviews"][0]["backendOverride"]

    # A reviewer in round 2 is shown what was found before, to name a repeat: read once by the round's dispatch, and
    # handed to every item in the graph's shared input.
    from swarm.tasks import swarm_dispatch
    out2 = swarm_dispatch(fake_task_input(round=2, runId=run, workdir=work, maxWidth=10, items=[
        {"id": "a2", "title": "t", "brief": "b", "kind": "fix", "rung": 0, "dependsOn": []}])).output_data
    shown = next(iter(out2["dynamicTasksInput"].values()))["ctx"]["skillHistory"]
    assert ids["No test for arrays"] in shown and "ruled fix in round 1" in shown
    assert _release(fake_task_input, run, 2, handed[0], _review_out([major, nit]), work)["accepted"]
    _, out = _decide(fake_task_input, run, 2, work, rulings=[
        {"id": ids["No test for arrays"], "ruling": "decline", "reason": "arrays are masked by the caller"}])
    last = _findings(run)[-1]["decision"]
    assert last["stop"] and last["reason"] == "settled" and out["delivered"] is True


def test_a_review_skill_that_does_not_converge_stops_and_tells_the_person(tmp_path, fake_task_input, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git, team_board
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    run = "run-skill-cap"
    for rnd in (1, 2, 3):
        f = {"severity": "major", "title": f"new problem {rnd}", "file": "M.java", "detail": ""}
        _release(fake_task_input, run, rnd, f"item-{rnd}", _review_out([f]), work)
        _, out = _decide(fake_task_input, run, rnd, work)
    last = _findings(run)[-1]["decision"]
    assert last["stop"] and last["reason"] == "not_converging" and out["delivered"] is True
    from common import blackboard as bb
    told = [f["data"] for f in bb.read_facts(run, kind=team_board.EXCEPTION_KIND) if f["data"].get("kind") == "skill_review"]
    assert len(told) == 1 and "not converging" in told[0]["item"] and "new problem 3" in told[0]["detail"]


def test_a_conductor_repository_is_given_the_conductor_skills_by_role_and_any_other_none(tmp_path):
    from common import git
    upstream = tmp_path / "dogfood"
    git.ensure_ready(str(upstream))
    git.git(str(upstream), "remote", "add", "origin", "git@github.com:conductor-oss/conductor.git")
    clone = tmp_path / "clone"
    git.ensure_ready(str(clone))
    git.git(str(clone), "remote", "add", "origin", str(upstream))  # a clone of a clone, as a test copy is
    every = [e if isinstance(e, str) else e["name"] for es in skills.SUGGESTED[0]["skills"].values() for e in es]
    got = skills.suggested(str(clone), "", every)
    assert got["repo"] == "conductor-oss/conductor"
    assert got["skills"]["review"][0] == {"name": "conductor-dev:team-review", "required": True}
    assert "conductor-dev:conductor-code-review" in got["skills"]["review"]  # a role may have several
    assert got["skills"]["code"] == ["conductor-dev:conductor-bug-fix", "conductor-dev:conductor-dev"]
    # From a link alone, issue or pull request links included.
    assert skills.suggested("", "https://github.com/conductor-oss/conductor/issues/12", every)["repo"] == "conductor-oss/conductor"
    # Only what this machine has installed is suggested.
    assert skills.suggested("", "conductor-oss/conductor", ["conductor-dev:conductor-bug-fix"])["skills"] == \
        {"code": ["conductor-dev:conductor-bug-fix"]}
    assert skills.suggested("", "conductor-oss/conductor", []) == {}
    # Any other repository gets nothing extra.
    other = tmp_path / "app"
    git.ensure_ready(str(other))
    git.git(str(other), "remote", "add", "origin", "https://github.com/acme/shop.git")
    assert skills.suggested(str(other), "", every) == {}


def test_an_implementer_disputes_a_finding_and_the_lead_rules_on_it(tmp_path, fake_task_input, monkeypatch):
    """Round 1: a major finding the lead leaves unruled is handed out, and the hand-out says how to dispute it. Round 2:
    the implementer leaves the code unchanged and disputes it with its evidence; the review finds it again. The lead
    reads the dispute beside the finding, declines it, and the loop settles: the lead decides, not the implementer."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, git, skill_review
    from swarm.tasks import swarm_item_release
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    run = "run-skill-dispute"
    major = {"severity": "major", "title": "Null input should become an empty map", "file": "M.java", "detail": ""}
    _release(fake_task_input, run, 1, "fix-mask", _review_out([major]), work)
    fid = skill_review.pass_of(1, [x["skillFindings"][0] for x in [
        [f["data"] for f in bb.read_facts(run, kind="swarm_report")][-1]]])["findings"][0]["id"]
    _, out = _decide(fake_task_input, run, 1, work)
    handed = [x for x in out["items"] if x.get("group") == "finding"]
    assert handed[0]["fixes"] == [fid] and "`disputes`" in handed[0]["brief"]

    reason = "callers read null as 'not given'; an empty map would be persisted as {} (WorkflowModel.toWorkflow)"
    swarm_item_release(fake_task_input(
        runId=run, round=2, workdir=work, item={**handed[0], "rung": 0},
        work={"status": "success", "structured": {"summary": "left it", "done": True, "files": [],
                                                  "disputes": [{"id": fid, "reason": reason}]}},
        review=_review_out([{**major, "sameAs": fid}]), reviewing="review", rung=0, maxRung=0))
    fold, out = _decide(fake_task_input, run, 2, work, rulings=[{"id": fid, "ruling": "decline", "reason": reason}])
    lead_reads = next(r for r in fold["reports"] if r.get("skillDisputes"))
    assert fid in lead_reads["skillDisputes"] and "Null input should become an empty map" in lead_reads["skillDisputes"]
    assert "WorkflowModel.toWorkflow" in lead_reads["skillDisputes"] and "`skillDisputes`" in lead_reads["reason"]
    last = _findings(run)[-1]["decision"]
    assert last["stop"] and last["reason"] == "settled" and out["delivered"] is True

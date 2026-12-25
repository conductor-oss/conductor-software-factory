"""A build's process follows its size (swarm/team.py ``size``): direct, standard or system, read from what the lead's
plan declares. These tests guard the rule and where each step reads it. Whether a hello world now runs three sessions
and a system still runs all of its own is shown by runs and by the recorded builds replayed through this code, never
by them."""
from __future__ import annotations

import json
import os

from swarm import tasks as st, team

DONE = {"structured": {"done": True, "summary": "wrote main.go", "files": ["main.go"]}, "status": "success"}


def _plan(items=1, **over) -> dict:
    return {"items": [{"id": f"i{n}", "kind": "feature", "brief": "b"} for n in range(items)], "checks": [],
            "spec": {"kind": "none", "why": ""}, "design": {"docs": [], "why": ""},
            "verification": {"focuses": [], "why": ""}, **over}


def test_one_item_with_nothing_to_design_is_direct_and_several_are_standard():
    assert team.size(_plan(1))["size"] == team.DIRECT
    assert team.size(_plan(4)) == {"size": team.STANDARD, "why": "4 items, nothing to design, specify or verify", "items": 4}
    assert team.size({})["size"] == team.DIRECT   # a plan that names no item builds nothing: nothing to spread


def test_a_spec_design_documents_verifiers_or_architects_make_a_build_a_system():
    assert team.size(_plan(1, spec={"kind": "openspec", "why": ""}))["size"] == team.SYSTEM
    assert team.size(_plan(3, design={"docs": ["design/store.md"], "why": ""}))["size"] == team.SYSTEM
    assert team.size(_plan(2, verification={"focuses": ["seams"], "why": ""}))["size"] == team.SYSTEM
    designed = _plan(2)
    designed["items"].append({"id": "design-store", "kind": "design"})
    assert team.size(designed) == {"size": team.SYSTEM, "why": "architects design its parts", "items": 2}


def test_what_a_person_set_on_the_run_decides_over_the_plan():
    """`specs` and `verifiers` are how a person asks for more: the run's own spec kind and focuses are what is read."""
    assert team.size(_plan(1), spec_kind="tla")["size"] == team.SYSTEM
    assert team.size(_plan(1), focuses=["fidelity", "seams"])["size"] == team.SYSTEM
    assert team.size(_plan(1, verification={"focuses": ["seams"], "why": ""}), focuses=[])["size"] == team.DIRECT


def test_a_core_item_says_nothing_of_size():
    """Both Go hello worlds marked their only item `core` (runs 2bdcadb4, 9928d456): a compiled language's first file."""
    plan = _plan(1)
    plan["items"][0]["core"] = True
    assert team.size(plan)["size"] == team.DIRECT


def test_a_builds_first_attempt_is_the_leads_to_review_and_a_rework_or_a_required_review_skill_is_not():
    """In 205 item runs the item's own review accepted all 110 attempts it judged (2026-12-19)."""
    item = {"id": "a"}
    assert team.lead_reviews(item) and team.lead_reviews({**item, "kind": "design"})
    assert not team.lead_reviews({**item, "attempt": 2})           # it exists because the first was not accepted
    assert not team.lead_reviews(item, [{"name": "conductor-dev:team-review", "required": True}])
    for flow in ("qa", "product"):
        assert not team.lead_reviews({**item, "flow": flow})


def test_a_first_attempt_is_not_reviewed_in_its_loop_and_the_step_says_why(tmp_path, fake_task_input):
    item = {"id": "hello"}
    out = st.swarm_item_reviewing(fake_task_input(runId="", itemId="hello", round=1, work=DONE, item=item,
                                                  workdir=str(tmp_path), ownChecks={})).output_data
    assert out["review"] == "skip" and out["why"].startswith("NOT REVIEWED in its own loop: the lead architect's round review")
    design = st.swarm_item_reviewing(fake_task_input(runId="", itemId="design-x", round=0, work=DONE,
                                                     item={"id": "design-x", "kind": "design", "owns": ["main.go"]},
                                                     workdir=str(tmp_path), ownChecks={})).output_data
    assert design["review"] == "skip" and "design review" in design["why"]
    # A second attempt, and a run whose review role must apply a skill, keep their reviewer.
    for it, skills in (({**item, "attempt": 2}, None), (item, {"review": [{"name": "team-review", "required": True}]})):
        plain = st.swarm_item_reviewing(fake_task_input(runId="", itemId="hello", round=1, work=DONE, item=it,
                                                        workdir=str(tmp_path), ownChecks={}, skills=skills)).output_data
        assert plain["review"] == "run" and plain["why"] == ""


def test_a_marked_item_the_harness_rejects_is_still_rejected_for_the_harnesss_reason(tmp_path, fake_task_input):
    item = {"id": "hello"}
    unfinished = {"structured": {"done": False, "summary": "ran out", "files": []}, "status": "success"}
    why = st._harness_rejection(item, unfinished["structured"], unfinished, str(tmp_path), [])
    assert why
    out = st.swarm_item_reviewing(fake_task_input(runId="", itemId="hello", round=1, work=unfinished, item=item,
                                                  workdir=str(tmp_path), ownChecks={})).output_data
    assert out["review"] == "skip" and out["why"] == why[:600] and "NOT REVIEWED" not in out["why"]


def _release(fake_task_input, work, item, run, *, done=True):
    return st.swarm_item_release(fake_task_input(
        item=item, round=1, runId=run, workdir=work, rung=0, maxRung=2, reviewRung=0, reviewing="skip", review=None,
        work={"status": "success", "structured": {"summary": "built", "done": done, "files": ["main.go"]}})).output_data


def test_a_marked_item_is_released_on_its_agents_report_and_the_lead_is_told_it_was_not_reviewed(tmp_git_repo, fake_task_input):
    from common import blackboard as bb, team_board
    work, run = str(tmp_git_repo), "run-direct"
    item = {"id": "hello", "kind": "cli", "brief": "print it"}
    out = _release(fake_task_input, work, item, run)
    assert out["accepted"] is True
    report = [f["data"] for f in bb.read_facts(run, kind=st.REPORT_KIND)][-1]
    assert report["reviewBy"] == "lead" and report["reviewAccepted"] is None and report["accepted"] is True
    assert report["reviewNotes"].startswith("NOT REVIEWED in its own loop")
    state = team_board.fold_board(run)["items"]["hello"]
    assert state["state"] == team_board.DONE and state["reason"].startswith("its agent reports it done. NOT REVIEWED")


def test_a_marked_item_whose_agent_did_not_finish_is_not_accepted(tmp_git_repo, fake_task_input):
    item = {"id": "hello", "kind": "cli", "brief": "print it"}
    out = _release(fake_task_input, str(tmp_git_repo), item, "run-direct-2", done=False)
    assert out["accepted"] is False


def _dispatched(fake_task_input, run, work, rnd, items):
    from common import blackboard as bb
    st.swarm_dispatch(fake_task_input(round=rnd, runId=run, workdir=work, maxWidth=10, items=items))
    return [f["data"] for f in bb.read_facts(run, kind=st.ROUND_KIND)][-1]["items"]


def _items(n, **extra):
    return [{"id": f"i{k}", "title": "t", "brief": "b", "kind": "feature", "rung": 0, "dependsOn": [], **extra}
            for k in range(n)]


def _checks():
    return [{"id": "hello-smoke", "file": ".cc/checks/hello.sh", "command": "sh .cc/checks/hello.sh", "scenario": "prints it",
             "covers": [], "level": "smoke", "written": True},
            {"id": "claimed", "file": ".cc/checks/claimed.sh", "command": "sh .cc/checks/claimed.sh", "scenario": "s",
             "covers": [], "level": "unit", "written": True},
            {"id": "lists", "file": ".cc/checks/lists.mjs", "command": "node .cc/checks/lists.mjs", "scenario": "s",
             "covers": [], "level": "unit"}]


def test_a_check_the_lead_wrote_gets_no_author_and_one_it_only_claimed_still_does(tmp_path, fake_task_input):
    work = tmp_path / "clone"
    (work / ".cc" / "checks").mkdir(parents=True)
    (work / ".cc" / "checks" / "hello.sh").write_text("test \"$(go run .)\" = 'Hello, World!'\n")
    plan = {"structured": {**_plan(1), "checks": _checks()}}
    out = st.swarm_authoring(fake_task_input(workdir=str(work), plan=plan, runId="run-written", ceilingUsd=40)).output_data
    assert out["authorRefs"] == ["author_check_claimed", "author_check_lists"]
    assert out["writtenByLead"] == ["hello-smoke"] and out["authors"] == 2
    # A wrapper whose scenario the lead never wrote is not written: run 12256530's ten wrappers ran missing
    # `.cc/scenarios/*.ts`, nine checks were red with "Cannot find module", and a second round wrote them.
    (work / ".cc" / "checks" / "claimed.sh").write_text('cd "$(dirname "$0")/../../game"\nexec vite-node .cc/scenarios/claimed.ts\n')
    out = st.swarm_authoring(fake_task_input(workdir=str(work), plan=plan, runId="run-wrapper", ceilingUsd=40)).output_data
    assert out["writtenByLead"] == ["hello-smoke"] and "author_check_claimed" in out["authorRefs"]
    (work / "game" / ".cc" / "scenarios").mkdir(parents=True)
    (work / "game" / ".cc" / "scenarios" / "claimed.ts").write_text("// the scenario\n")
    out = st.swarm_authoring(fake_task_input(workdir=str(work), plan=plan, runId="run-whole", ceilingUsd=40)).output_data
    assert out["writtenByLead"] == ["hello-smoke", "claimed"]
    assert [c["id"] for c in json.loads((work / ".cc" / "checks.json").read_text())] == ["hello-smoke", "claimed", "lists"]


def test_authoring_records_the_runs_size_once_for_the_round_to_read(tmp_path, fake_task_input):
    work = tmp_path / "clone"
    work.mkdir()
    out = st.swarm_authoring(fake_task_input(workdir=str(work), plan={"structured": _plan(1)}, runId="run-sized")).output_data
    assert out["size"] == team.DIRECT and out["sizeWhy"] == "one item, nothing to design, specify or verify"
    assert team.recorded_size("run-sized")["size"] == team.DIRECT
    # A person who asked for verifiers gets them, and the full rules with them.
    asked = st.swarm_authoring(fake_task_input(workdir=str(work), plan={"structured": _plan(1)}, runId="run-asked",
                                               verifiers="2")).output_data
    assert asked["size"] == team.SYSTEM and team.recorded_size("run-asked")["why"] == "verifiers look at it"
    assert team.recorded_size("run-that-planned-nothing") == {}
    # A kickoff that formed a design team dispatched its designers before the plan (round 0's graph): a system.
    from common import blackboard as bb
    bb.post_fact("run-team", "harness", st.ROUND_KIND, {"round": 0, "items": [{"id": "design-store", "kind": "design"}]})
    team_run = st.swarm_authoring(fake_task_input(workdir=str(work), plan={"structured": _plan(2)}, runId="run-team")).output_data
    assert team_run["size"] == team.SYSTEM and team_run["sizeWhy"] == "architects design its parts"


def test_the_item_workflow_reads_why_a_review_was_skipped_from_the_step_that_decided_it():
    import os
    wf = json.load(open(os.path.join(os.path.dirname(__file__), "..", "workflows", "swarm_item.json")))
    found = []

    def walk(tasks):
        for t in tasks:
            if t.get("taskReferenceName") == "review_skipped":
                found.append(t["inputParameters"])
            for key in ("loopOver", "defaultCase"):
                walk(t.get(key) or [])
            for branch in (t.get("decisionCases") or {}).values():
                walk(branch)
    walk(wf["tasks"])
    assert found == [{"reviewSkipped": "${reviewing.output.why}"}]
    build = json.load(open(os.path.join(os.path.dirname(__file__), "..", "workflows", "swarm.json")))
    assert build["outputParameters"]["size"] == "${authoring.output.size}"


def test_a_one_item_plan_of_a_compiled_project_is_not_sent_back_for_a_core_item():
    """The gate asked every new compiled project for one `core` item that the others wait for. With one item there
    are no others: two hello worlds each paid a second planning session for the mark (runs d096072f, 5b0bb07c)."""
    one = [{"id": "hello", "kind": "cli"}]
    assert team.core_problems(one, ["go"]) == []
    several = [{"id": "lib", "kind": "lib"}, {"id": "cli", "kind": "cli"}]
    assert "no item is marked `core: true`" in team.core_problems(several, ["go"])[0]
    assert team.core_problems([{**several[0], "core": True}, several[1]], ["go"]) == []
    assert team.core_problems(several, []) == []


BUILT = "main.go prints Hello, World! with fmt.Println"


def test_a_direct_request_the_lead_built_while_planning_has_no_items_and_says_what_it_built():
    """A cloud Go hello world spent 25 s of 76 in the implementer's session and the lead's review after the plan (run
    45126f77): a lead that builds it while planning is one session."""
    assert team.size(_plan(0, built=BUILT)) == {"size": team.DIRECT, "items": 0, "built": BUILT,
                                                "why": "the lead built it while planning; nothing to design, specify or verify"}
    assert "built" not in team.size(_plan(1, built=BUILT))                                # it planned an item as well
    assert "built" not in team.size(_plan(0, built=BUILT, spec={"kind": "tla", "why": ""}))  # a system is not built so
    assert "built" not in team.size(_plan(0, built=BUILT), designed=True)
    assert "built" not in team.size(_plan(0, built="  "))


def _hello(tmp_git_repo):
    work = tmp_git_repo
    (work / ".cc" / "checks").mkdir(parents=True, exist_ok=True)
    (work / ".cc" / "checks" / "hello.sh").write_text("test \"$(go run .)\" = 'Hello, World!'\n")
    (work / ".cc" / "design.md").write_text("main.go prints Hello, World!\n")
    (work / "main.go").write_text('package main\n\nimport "fmt"\n\nfunc main() { fmt.Println("Hello, World!") }\n')
    return work


def test_the_code_a_lead_built_for_a_direct_request_is_kept_and_any_other_plans_code_is_put_back(tmp_git_repo, fake_task_input):
    work = _hello(tmp_git_repo)
    plan = {**_plan(0, built=BUILT), "checks": _checks()[:1], "retireChecks": [], "stacks": ["go"],
            "projectTests": {"wanted": False, "where": "", "command": "", "why": ""}}
    # A run whose kickoff formed no design team (cloud run 4d64a8c6: `team` says a kickoff ran, `designed` "solo").
    out = st.swarm_formal(fake_task_input(workdir=str(work), plan={"structured": plan}, team="team",
                                          designed="solo")).output_data
    assert (work / "main.go").exists() and "putBack" not in out and "Planning is not coding" not in out["feedback"]
    assert out["ok"] is True
    # A plan that says it built the request but also plans items is no direct request: its code goes, and it is told why.
    planned = {**plan, "items": _plan(1)["items"]}
    out = st.swarm_formal(fake_task_input(workdir=str(work), plan={"structured": planned})).output_data
    assert not (work / "main.go").exists() and out["putBack"] == ["main.go"]
    assert out["ok"] is False and "`built` is for a direct request you built yourself" in out["feedback"]


def _round(fake_task_input, run, work, **extra):
    return st.swarm_round(fake_task_input(runId=run, round=extra.pop("round", 1), workdir=work, **extra)).output_data


def test_round_one_of_a_direct_request_the_lead_built_skips_the_leads_review_and_delivers_on_green(tmp_git_repo, fake_task_input):
    from common import blackboard as bb
    work, run = str(tmp_git_repo), "run-built"
    bb.post_fact(run, "harness", team.SIZE_KIND, team.size(_plan(0, built=BUILT)))
    assert _dispatched(fake_task_input, run, work, 1, []) == []
    assert _round(fake_task_input, run, work)["review"] == st.NO_REVIEW
    decided = _round(fake_task_input, run, work, review=st.NO_REVIEW, allGreen=True, evaluation=None)
    assert decided["delivered"] is True and decided["items"] == []
    assert decided["assessment"] == f"The lead built it while planning: {BUILT}"


def test_every_other_round_is_reviewed_by_the_lead(tmp_git_repo, fake_task_input):
    from common import blackboard as bb
    work = str(tmp_git_repo)
    bb.post_fact("run-built-2", "harness", team.SIZE_KIND, team.size(_plan(0, built=BUILT)))
    assert _round(fake_task_input, "run-built-2", work, round=2)["review"] == "lead"            # a red sent work to round 2
    bb.post_fact("run-direct", "harness", team.SIZE_KIND, team.size(_plan(1)))
    _dispatched(fake_task_input, "run-direct", work, 1, _items(1))
    assert _round(fake_task_input, "run-direct", work)["review"] == "lead"                       # an implementer built it
    assert _round(fake_task_input, "run-resumed-at-build", work)["review"] == "lead"             # no size on record


def test_the_build_skips_only_the_leads_review_on_the_rounds_answer():
    import os
    wf = json.load(open(os.path.join(os.path.dirname(__file__), "..", "workflows", "swarm.json")))
    loop = next(t for t in wf["tasks"] if t["taskReferenceName"] == "rounds")["loopOver"]
    gate = next(t for t in loop if t["taskReferenceName"] == "lead_review")
    assert gate["inputParameters"] == {"review": "${fold.output.review}"} and gate["defaultCase"] == []
    assert {k: [t["taskReferenceName"] for t in v] for k, v in gate["decisionCases"].items()} == {"lead": ["evaluate"]}
    decide = next(t for t in loop if t["taskReferenceName"] == "decide")
    assert decide["inputParameters"]["review"] == "${fold.output.review}"


def test_an_item_that_declares_it_is_no_work_is_not_handed_out(tmp_git_repo, fake_task_input):
    """Run d268593a's lead said delivered and returned an item of kind `none`; a second round built it."""
    work = str(tmp_git_repo)
    none = {"id": "none", "title": "No further items", "brief": "nothing to hand out", "kind": "none", "rung": 0,
            "dependsOn": []}
    decided = _round(fake_task_input, "run-none", work, allGreen=True,
                     evaluation={"structured": {"delivered": True, "assessment": "done", "items": [none]}})
    assert decided["delivered"] is True and decided["items"] == []


def test_the_lead_plans_at_the_effort_its_kickoff_chose_and_in_one_completion_when_the_project_fits():
    """Run dafabddf's lead planned at Claude Code's default, high, in a session: 479 s. Its kickoff now chooses."""
    import json
    import os
    from swarm.tasks import KICKOFF_SCHEMA, PLAN_EFFORTS
    w = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "workflows", "swarm.json")))

    def walk(tasks):
        for t in tasks:
            yield t
            for branch in [*(t.get("decisionCases") or {}).values(), t.get("defaultCase") or [], t.get("loopOver") or [],
                           *(t.get("forkTasks") or [])]:
                yield from walk(branch)
    plan = next(t for t in walk(w["tasks"]) if t["taskReferenceName"] == "plan")["inputParameters"]
    assert plan["completion"] == "auto" and plan["effort"] == "${kickoff.output.structured.planEffort}"
    assert "planEffort" in KICKOFF_SCHEMA["required"] and PLAN_EFFORTS == ("medium", "high", "xhigh")


def test_every_prompt_that_writes_a_plan_carries_the_rules_its_gate_sends_a_plan_back_for():
    """Run 12723ae4's design-team plan was sent back twice, for the core item and an end-to-end check: the prompt that
    wrote it (swarm_review_design.md) had neither rule; swarm_plan.md had both."""
    import os
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "defaults", "prompts")
    for name in ("swarm_plan.md", "swarm_review_design.md"):
        text = open(os.path.join(root, name)).read()
        assert "`core: true`" in text and "QA" in text and "smoke" in text, name


def test_the_lead_and_each_architect_write_their_checks_and_an_architects_check_is_its_own():
    """Run e67c9685 waited 612 s for six check authors who read again what its lead had read."""
    import os
    from swarm import team
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "defaults", "prompts")
    assert "WRITE EVERY CHECK'S SCRIPT YOURSELF" in open(os.path.join(root, "swarm_plan.md")).read()
    assert "WRITE EACH CHECK YOU PROPOSE" in open(os.path.join(root, "swarm_design.md")).read()
    item = {"id": "design-queue", "owns": ["design/queue.md"]}
    assert team.outside_owns(item, ["design/queue.md", ".cc/checks/queue_lease.mjs", "src/x.go"]) == ["src/x.go"]


def test_round_one_runs_the_check_authors_beside_its_items_and_keeps_their_scripts(tmp_git_repo, fake_task_input):
    """Round 1 waited 9.3 min for its authors in run 12723ae4 and 10.2 min in e67c9685; now they are branches of its
    first stage, and the round's end keeps the scripts they wrote (they are the lead's files, created in the round)."""
    import json as _json
    from common import blackboard as bb
    from swarm import team as team_mod
    work, run = str(tmp_git_repo), "run-authors"
    check = {"id": "smoke", "file": ".cc/checks/smoke.mjs", "command": "node .cc/checks/smoke.mjs"}
    author = {"name": "coding_agent", "taskReferenceName": "author_check_smoke", "type": "SIMPLE", "optional": True}
    bb.post_fact(run, "harness", st.AUTHORS_KIND, {"tasks": [author], "inputs": {"author_check_smoke": {
        "worktreePath": work, "templateKey": "swarm_author_check", "promptContext": {"check": _json.dumps(check)},
        "skills": "all"}}})
    out = st.swarm_dispatch(fake_task_input(round=1, runId=run, workdir=work, maxWidth=10, items=_items(2))).output_data
    (task,) = out["dynamicTasks"]
    first = task["subWorkflowParam"]["workflowDefinition"]["tasks"][0]
    assert first["type"] == "FORK_JOIN"
    branches = [br[0]["taskReferenceName"] for br in first["forkTasks"]]
    assert "author_check_smoke" in branches and len(branches) == 3
    graph_input = out["dynamicTasksInput"][task["taskReferenceName"]]
    assert any(e.get("templateKey") == "swarm_author_check" for k, e in graph_input.items() if k != "ctx")
    # Round 2's graph has no authors.
    again = st.swarm_dispatch(fake_task_input(round=2, runId=run, workdir=work, maxWidth=10, items=_items(1))).output_data
    assert "author_check" not in _json.dumps(again["dynamicTasks"])
    # The fold keeps a script an author created in the round; one an item created is removed as before.
    assert st.author_files(run, work) == [".cc/checks/smoke.mjs"]
    os.makedirs(os.path.join(work, ".cc", "checks"), exist_ok=True)
    for name in ("smoke.mjs", "stray.mjs"):
        with open(os.path.join(work, ".cc", "checks", name), "w") as fh:
            fh.write("// x\n")
    gone = team_mod.restore(work, 1, st.author_files(run, work))
    assert [x["path"] for x in gone] == [".cc/checks/stray.mjs"]
    assert os.path.isfile(os.path.join(work, ".cc", "checks", "smoke.mjs"))


def test_setup_skips_the_kickoff_when_the_judgement_says_no_team_and_never_overrides_the_person(tmp_path, monkeypatch, fake_task_input):
    """17 kickoffs on this host decided no team most of the time, and then only its effort and stacks were read."""
    from common import plan_effort
    from common import git
    work = tmp_path / "repo"
    git.ensure_ready(str(work))
    for answer, given, route in (({"effort": "medium", "team": False}, {}, "solo"),
                                 ({"effort": "xhigh", "team": True}, {}, "team"),
                                 ({}, {}, "team"),                                    # not judged: the kickoff decides
                                 ({"effort": "medium", "team": False}, {"architects": 3}, "team")):
        monkeypatch.setattr(plan_effort, "before_planning", lambda *a, _x=answer, **k: _x)
        out = st.swarm_setup(fake_task_input(repoPath=str(work), runId=f"run-{route}-{len(given)}",
                                             description="a workflow engine", **given)).output_data
        assert out["team"] == route and out["planEffort"] == answer.get("effort", "")


def test_the_plan_is_given_the_rules_of_the_judged_stacks_and_spec_and_the_skills_it_uses_and_never_trims_a_choice(
        tmp_path, monkeypatch, fake_task_input):
    """Run 42596559 (a console Tetris in Go) was planned reading every stack's rules, the iOS rule, the TLA+ and
    OpenSpec formats, and offered six skills for no reason."""
    from common import plan_effort, git, skills as skills_mod
    work = tmp_path / "repo"
    git.ensure_ready(str(work))
    found = [skills_mod.Skill("frontend-design", "web UI design", str(tmp_path), "t"),
             skills_mod.Skill("go-tools", "go tooling", str(tmp_path), "t")]
    monkeypatch.setattr(skills_mod, "discover", lambda work: found)
    seen = {}

    def judged(*a, skills=None, **k):
        seen["offered"] = [n for n, _ in skills or []]
        return {"effort": "medium", "team": False, "stacks": ["go"], "spec": "none", "skills": ["go-tools"], "why": "a game"}
    monkeypatch.setattr(plan_effort, "before_planning", judged)
    out = st.swarm_setup(fake_task_input(repoPath=str(work), runId="run-tetris", description="console tetris in go")).output_data
    assert seen["offered"] == ["frontend-design", "go-tools"]
    assert "- `go`" in out["stacksGuide"] and "- `web`" not in out["stacksGuide"] and "MOBILE" not in out["stacksGuide"]
    assert "Judged from the request before planning: \"none\"" in out["specGuide"] and "TLA+ SPEC" not in out["specGuide"]
    assert 'spec.kind "none"' in out["specChoice"]          # the kickoff, which chooses a team run's spec, is told too
    assert out["skills"]["*"] == ["go-tools"]
    # What was left out is one file away.
    rules = os.path.join(out["workdir"], ".cc-cache")
    assert "- `web`" in open(os.path.join(rules, "stacks.md")).read()
    assert "TLA+ SPEC" in open(os.path.join(rules, "spec-guide.md")).read()
    # A spec kind or a skill the person chose is theirs: never trimmed.
    out = st.swarm_setup(fake_task_input(repoPath=str(work), runId="run-chosen", description="x", specs="tla",
                                         skills=["frontend-design"])).output_data
    assert "TLA+ SPEC" in out["specGuide"] and out["skills"]["*"] == ["frontend-design"]
    # Not judged: everything is given, as before.
    monkeypatch.setattr(plan_effort, "before_planning", lambda *a, **k: {})
    out = st.swarm_setup(fake_task_input(repoPath=str(work), runId="run-unjudged", description="x")).output_data
    assert "- `web`" in out["stacksGuide"] and sorted(out["skills"]["*"]) == ["frontend-design", "go-tools"]


def test_a_plan_the_ceiling_will_not_cover_is_told_to_the_people_watching_and_nothing_waits(tmp_path, fake_task_input):
    """Run 12723ae4 asked for money at minute 50 and waited 263 minutes; the estimate now shows at the start."""
    from common import blackboard as bb, team_board
    work = tmp_path / "clone"
    (work / ".cc").mkdir(parents=True)
    out = st.swarm_authoring(fake_task_input(workdir=str(work), plan={"structured": _plan(6)}, runId="run-short",
                                             ceilingUsd=2)).output_data
    assert out["estimateUsd"] > 2
    notes = [f["data"] for f in bb.read_facts("run-short", kind=team_board.EXCEPTION_KIND)]
    assert notes and "Raise the ceiling now" in notes[-1]["detail"]
    roomy = st.swarm_authoring(fake_task_input(workdir=str(work), plan={"structured": _plan(1)}, runId="run-roomy",
                                               ceilingUsd=500)).output_data
    assert roomy["estimateUsd"] > 0 and not bb.read_facts("run-roomy", kind=team_board.EXCEPTION_KIND)


def test_a_first_attempt_reserves_its_agents_session_only_and_a_rework_its_reviewers_too():
    """Reserving a review for every item asked run 12723ae4's person for money at $0.28 of $15."""
    one = st._session_need("", {"id": "a"})
    assert st._session_need("", {"id": "a", "attempt": 2}) > one
    assert st._session_need("", {"id": "a", "flow": "qa"}) > 0

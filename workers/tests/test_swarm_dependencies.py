"""Swarm items with dependencies: a round is one compiled workflow of its dependency graph, nested forks of swarm_item
sub-workflows in which an item starts when what it depends on is done, never later; nothing is held."""
from __future__ import annotations

import pytest

from swarm.tasks import CLAIM_KIND, _graph, swarm_dispatch, swarm_item_release


def _waits(before, rnd=1):
    """``round_graph``'s ``before`` by item id: what must be done before each item starts. ``x:built`` is item x's
    first build (``build_x_r<n>``), run on its own when something waits on x; ``x`` is x's own loop (``item_x_r<n>``)."""
    def iid(ref):
        kind, _, rest = ref.partition("_")
        return rest[:-len(f"_r{rnd}")] + (":built" if kind == "build" else "")
    return {iid(r): {iid(d) for d in ds} for r, ds in before.items()}


def _it(iid, *deps):
    return {"id": iid, "title": iid, "brief": iid, "kind": "module", "rung": 0, "dependsOn": list(deps)}


def test_the_graph_finds_roots_chains_joins_and_never_blocks_on_what_nothing_will_finish():
    """Run 717aa225: a round-3 item depended on a reopened round-2 item nobody was working on, and sat blocked all
    round. A dependency nothing in the round will satisfy is dropped; a cycle starts side by side."""
    items = [_it("db"), _it("api", "db"), _it("ui", "api"), _it("e2e", "api", "ui"),
             _it("a", "b"), _it("b", "a"), _it("c", "a"), _it("ghost", "nope"), _it("old", "prev")]
    deps, loosened = _graph(items, {"prev": {"state": "done"}})
    assert deps["e2e"] == ["api", "ui"] and deps["db"] == [] and deps["old"] == []          # chains keep their order
    assert deps["a"] == [] and deps["b"] == [] and "cycle" in loosened["a"][0] and "cycle" in loosened["b"][0]
    assert deps["c"] == ["a"] and "c" not in loosened                                       # waits for a, which starts
    assert deps["ghost"] == [] and "not an item" in loosened["ghost"][0]
    deps, later = _graph([_it("x", "prev")], {"prev": {"state": "reopened"}})
    assert deps["x"] == [] and "not being worked this round" in later["x"][0]


def _dispatch(fake_task_input, run, items, workdir, **extra):
    return swarm_dispatch(fake_task_input(items=items, round=1, runId=run, workdir=workdir, maxWidth=10,
                                          **extra)).output_data


def _release(fake_task_input, run, item, workdir, accepted, done=True):
    return swarm_item_release(fake_task_input(
        item=item, round=1, runId=run, workdir=workdir, rung=0, reviewRung=0, maxRung=3,
        work={"status": "success", "structured": {"summary": "built", "done": done, "files": [f"{item['id']}.js"]}},
        review={"status": "success", "structured": {"accepted": accepted, "notes": "checked", "fixed": []}})).output_data


def test_a_round_is_one_graph_whose_items_start_when_their_dependencies_are_built_and_a_rejection_holds_nothing(
        tmp_path, monkeypatch, fake_task_input, round_graph):
    """Run 9ba7a2cf's round 5 ran 2 items in a width of 10: each finished item started what waited on it from inside its
    own run, and an item behind a rejected one was held until the round ended (2026-12-03). A round is now one
    compiled workflow. What waits on an item starts when the item's first build is done, while it is reviewed (the
    person's rule, 2026-12-03); when that build did not finish, it waits for the item's own loop. A rejected item is
    reworked in its own loop, and nothing behind it is held."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb
    from common import git
    from common import team_board as tb
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-deps"
    items = [_it("db"), _it("auth"), _it("api", "db", "auth"), _it("ui", "api"), _it("docs", "api")]
    out = _dispatch(fake_task_input, run, items, work)
    (graph,) = out["dynamicTasks"]
    assert graph["taskReferenceName"] == "graph_r1" and graph["type"] == "SUB_WORKFLOW"
    assert graph["subWorkflowParam"]["workflowDefinition"]["name"] == "swarm_round_graph"
    before, inputs = round_graph(out)
    # api needs two branches: it is the next stage; its build runs first, then its review beside ui and docs.
    assert _waits(before) == {"db": set(), "auth": set(), "api:built": {"db", "auth"}, "api": {"db", "auth", "api:built"},
                              "ui": {"db", "auth", "api:built"}, "docs": {"db", "auth", "api:built"}}
    # A build that did not finish is not built on: ui and docs then wait for api's own loop.
    unbuilt, _ = round_graph(out, built=False)
    assert _waits(unbuilt)["ui"] == _waits(unbuilt)["docs"] == {"db", "auth", "api:built", "api"}
    assert [sorted(b) for b in out["batches"]] == [["auth", "db"], ["api", "docs", "ui"]] and out["count"] == 5
    assert inputs["item_api_r1"]["item"]["id"] == "api" and inputs["item_api_r1"]["runId"] == run
    # api's loop starts at its review with the build it is given; the build is swarm_item's own first steps.
    assert inputs["item_api_r1"]["given"] == "${build_api_r1.output.prep.prepared}"
    assert inputs["item_api_r1"]["givenWork"] == "${build_api_r1.output.work}"
    assert inputs["build_api_r1"]["item"]["id"] == "api" and inputs["build_api_r1"]["runId"] == run
    # What every item shares is in the graph's input once (`ctx`); each item adds only itself.
    env = out["dynamicTasksInput"]["graph_r1"]
    assert env["ctx"]["runId"] == run and all(set(env[f"e{n}"]) == {"item"} for n in range(5))
    board = tb.fold_board(run)["items"]
    assert board["api"]["state"] == tb.BACKLOG and board["api"]["reason"] == "in round 1's graph: starts when db, auth are done"
    assert board["ui"]["reason"] == "in round 1's graph: starts when api is done"
    # Every item of the graph is claimed once, at dispatch: no release claims or starts anything.
    assert sorted(f["data"]["item"] for f in bb.read_facts(run, kind=CLAIM_KIND)) == ["api", "auth", "db", "docs", "ui"]
    first = _release(fake_task_input, run, items[0], work, True)
    assert first["accepted"] is True and first["again"] is False and "dynamicTasks" not in first
    assert tb.fold_board(run)["items"]["db"]["state"] == tb.DONE  # accepted is done, not "in review"
    # api rejected by its review: its own loop runs again, a rung up, with what its review said; ui is not held.
    again = _release(fake_task_input, run, items[2], work, False)
    assert again["again"] is True and again["next"]["attempt"] == 2 and again["next"]["rung"] == 1
    assert "YOUR LAST ATTEMPT WAS NOT ACCEPTED" in again["next"]["brief"] and "checked" in again["next"]["brief"]
    assert tb.fold_board(run)["items"]["ui"]["state"] == tb.BACKLOG
    # Its rework used up, the loop ends; api is reopened for the round's review, and what waits on it is still not held.
    last = _release(fake_task_input, run, again["next"], work, False)
    assert last["again"] is False and last["next"]["id"] == "api"
    board = tb.fold_board(run)["items"]
    assert board["api"]["state"] == tb.REOPENED
    assert board["ui"]["state"] == tb.BACKLOG and board["docs"]["state"] == tb.BACKLOG
    assert len(bb.read_facts(run, kind=CLAIM_KIND)) == 5


def test_a_core_item_goes_first_and_is_not_a_chain(tmp_path, monkeypatch, fake_task_input, round_graph):
    """Run 8b40c25c: 9 of 42 items started with no go.mod or internal/core, could not compile, and were reported
    unfinished. On a new project the core item goes first and every other build item waits for it."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    from swarm import team
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    items = [{**_it("core"), "core": True}, _it("pubsub"), _it("lists"), _it("lua", "lists")]
    before, _ = round_graph(_dispatch(fake_task_input, "run-core", items, work))
    assert _waits(before) == {"core:built": set(), "core": {"core:built"}, "pubsub": {"core:built"},
                              "lists:built": {"core:built"}, "lists": {"core:built", "lists:built"},
                              "lua": {"core:built", "lists:built"}}   # lua never waits for pubsub
    assert team.chain_problems(items) == []  # core -> lists -> lua is two items deep, not three


def test_a_core_item_does_not_gate_a_round_on_a_tree_that_already_has_its_project_files(
        tmp_path, monkeypatch, fake_task_input, round_graph):
    """Run 9ba7a2cf's round 5 waited half an hour behind two `core` items on a tree that already built, eight slots
    idle (2026-12-03): with a go.mod in the run's shared tree, a core item is only a first item."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    repo = tmp_path / "repo"
    tree = repo / ".cc-worktrees" / "swarm-run-built"
    tree.mkdir(parents=True)
    (tree / "go.mod").write_text("module example.com/x\n\ngo 1.22\n")
    git.ensure_ready(str(tree))
    items = [{**_it("core"), "core": True}, _it("pubsub"), _it("lists"), _it("lua", "lists")]
    before, _ = round_graph(_dispatch(fake_task_input, "run-built", items, str(tree), repoPath=str(repo)))
    assert _waits(before) == {"core": set(), "pubsub": set(), "lists:built": set(), "lists": {"lists:built"},
                              "lua": {"lists:built"}}
    # The same round with no project files in the tree is gated on its core item.
    (tree / "go.mod").unlink()
    before, _ = round_graph(_dispatch(fake_task_input, "run-built-empty", items, str(tree), repoPath=str(repo)))
    assert _waits(before)["pubsub"] == {"core:built"}


def test_a_product_lens_its_skeptic_did_not_accept_is_done_and_holds_nothing_behind_it(
        tmp_path, monkeypatch, fake_task_input, round_graph):
    """Product run 6658551b: three research lenses reported, their skeptics (cut off by their cap) answered "not
    accepted", and the five lenses that waited for the research (the bar, the sketch, the persona walk) were held:
    the lead had no journeys. A lens is a report: once it is in it is done, and what waits for it starts."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git, product
    from common import team_board as tb
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-lenses"
    items = product.charters({"charters": [
        {"id": "users", "title": "u", "lens": "research", "brief": "b", "dependsOn": []},
        {"id": "market", "title": "m", "lens": "market", "brief": "b", "dependsOn": []},
        {"id": "bar", "title": "b", "lens": "analyst", "brief": "b", "dependsOn": ["users", "market"]}]},
        origin="plan")
    before, _ = round_graph(_dispatch(fake_task_input, run, items, work, flow="product"))
    assert _waits(before) == {"users": set(), "market": set(), "bar": {"users", "market"}}

    def release(item):
        return swarm_item_release(fake_task_input(
            item=item, round=1, runId=run, workdir=work, rung=0, reviewRung=0,
            work={"status": "success", "structured": {"summary": "s", "done": True, "files": [], "journeys": [],
                                                      "sources": ["https://example.com"], "findings": [
                {"id": "f1", "type": "insight", "title": "t", "detail": "d", "evidence": ["https://example.com"],
                 "value": "high", "cost": "small", "journey": ""}]}},
            review={"status": "error_max_budget_usd", "structured": {"accepted": False, "notes": "cut off", "fixed": [],
                                                                      "verdicts": []}})).output_data

    assert release(items[0])["again"] is False and release(items[1])["again"] is False
    board = tb.fold_board(run)["items"]
    assert board["users"]["state"] == tb.DONE and board["market"]["state"] == tb.DONE
    assert board["bar"]["state"] == tb.BACKLOG and "starts when users, market are done" in board["bar"]["reason"]


def test_a_product_lens_whose_session_ran_out_of_its_cap_carries_on_in_its_own_loop_before_what_waits_for_it(
        tmp_path, monkeypatch, fake_task_input, round_graph):
    """Product run a2928fe4: `character-bible` and `scene-frames` stopped at their $4 cap with `done: false`, were
    marked done and their dependents started on half the work; the person reopened both. The lens's loop carries on,
    and when its first build did not finish, its dependent starts only when that loop has ended."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git, product
    from common import team_board as tb
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-capped"
    items = product.charters({"charters": [
        {"id": "cast", "title": "c", "lens": "design", "brief": "b", "dependsOn": []},
        {"id": "walk", "title": "w", "lens": "persona", "brief": "b", "dependsOn": ["cast"]}]}, origin="plan")
    out = _dispatch(fake_task_input, run, items, work, flow="product")
    unbuilt, _ = round_graph(out, built=False)
    assert _waits(unbuilt) == {"cast:built": set(), "cast": {"cast:built"}, "walk": {"cast:built", "cast"}}
    built, _ = round_graph(out)                                     # a finished build: the walk starts on it at once
    assert _waits(built)["walk"] == {"cast:built"}
    (switch,) = [t for br in out["dynamicTasks"][0]["subWorkflowParam"]["workflowDefinition"]["tasks"][1]["forkTasks"]
                 for t in br if t["type"] == "SWITCH"]
    assert switch["inputParameters"]["built"] == "${build_cast_r1.output.work.structured.done}"
    assert set(switch["decisionCases"]) == {"true"} and switch["defaultCase"][0]["joinOn"] == ["item_cast_r1"]

    def release(item, status, done):
        return swarm_item_release(fake_task_input(
            item=item, round=1, runId=run, workdir=work, rung=2, reviewRung=2,
            work={"status": status, "structured": {"summary": "half the boards", "done": done, "files": [],
                                                   "journeys": [], "sources": [], "findings": []}},
            review={"status": "success", "structured": {"accepted": False, "notes": "incomplete", "fixed": [],
                                                        "verdicts": []}})).output_data

    more = release(items[0], "error_max_budget_usd", False)
    assert more["again"] is True and more["next"]["id"] == "cast" and more["next"]["attempt"] == 2
    assert "YOUR LAST SESSION DID NOT FINISH" in more["next"]["brief"] and "half the boards" in more["next"]["brief"]
    assert tb.fold_board(run)["items"]["cast"]["state"] == tb.IN_PROGRESS
    finished = release(more["next"], "success", True)                                          # it finishes
    assert finished["again"] is False
    assert tb.fold_board(run)["items"]["cast"]["state"] == tb.DONE


def test_an_item_whose_session_was_lost_is_reopened_and_one_at_work_never_is():
    # Run 173a9a0f was stopped while web-today-actions worked, then resumed: nothing dispatched it again, and it stayed
    # "in progress" on a delivered run's board.
    from swarm import tasks as swarm_tasks
    board = {"web-today-actions": {"state": "in_progress"}, "web-shell-core": {"state": "in_progress"},
             "fixture-repair": {"state": "done"}, "fixture-reconcile-regen": {"state": "reopened"}}
    assert swarm_tasks.lost_items(board, {"web-shell-core"}) == ["web-today-actions"]
    assert swarm_tasks.lost_items(board, {"web-shell-core", "web-today-actions"}) == []
    # Conductor could not be asked: an item that may be at work is never taken for lost.
    assert swarm_tasks.lost_items(board, None) == []


def test_a_follow_up_with_new_work_on_a_delivered_run_plans_and_an_unfinished_one_resumes_the_build(monkeypatch, tmp_path):
    """Repair run b7c0895a resumed the build of a delivered run and dispatched 0 items: its new request was never planned."""
    from swarm import tasks as T
    from swarm import spec as spec_mod
    monkeypatch.setattr(spec_mod, "read_checks", lambda work: [{"id": "c"}])
    monkeypatch.setattr(T, "_delivered", lambda run: run == "delivered-run")
    follow = "Follow-up to an earlier swarm run (\"x\"). Its delivered work is already here.\n\nDelete line A and restyle."
    assert T._resume_phase(str(tmp_path), {"continueFrom": "delivered-run", "description": follow}) == "plan"
    assert T._resume_phase(str(tmp_path), {"continueFrom": "stopped-run", "description": follow}) == "build"
    bare = "Follow-up to an earlier swarm run (\"x\"). Its delivered work is already here."
    assert T._resume_phase(str(tmp_path), {"continueFrom": "delivered-run", "description": bare}) == "build"
    assert T._resume_phase(str(tmp_path), {"description": "a new request"}) == "new"


def _deps(plan):
    from swarm.tasks import _graph
    return _graph([{"id": k, "dependsOn": v} for k, v in plan.items()], {})


def test_a_plan_never_runs_one_agent_at_a_time_past_three_waves():
    """Product run aacf4f17 chained research, the bar's data, the mocks and the persona walk: four agents for 5
    minutes, then one at a time for 30. The mocks now run beside the bar's data; the persona walk still waits for the
    mocks."""
    research = ["users-jobs", "best-products", "switch-reasons", "metrics"]
    deps, loosened = _deps({**{r: [] for r in research}, "bar-data": research, "mocks": ["bar-data"],
                            "persona-walk": ["mocks"]})
    assert deps["mocks"] == research and deps["persona-walk"] == ["mocks"]
    assert "runs beside bar-data" in loosened["mocks"][0]


def test_a_long_chain_becomes_a_first_wave_a_wide_middle_and_its_last_consumer():
    deps, _ = _deps({"a": [], "b": ["a"], "c": ["b"], "d": ["c"], "e": ["d"]})
    assert deps == {"a": [], "b": ["a"], "c": ["a"], "d": ["a"], "e": ["d"]}


def test_a_plan_within_three_waves_is_left_as_planned():
    plan = {"core": [], "api": ["core"], "ui": ["core"], "e2e": ["api", "ui"]}
    deps, loosened = _deps(plan)
    assert deps == plan and not loosened


def test_an_item_runs_right_after_the_deepest_of_its_dependencies_in_one_branch_and_only_one_needing_several_waits_for_a_stage():
    """In waves, an item waited for every item of the wave before it, not only for what it depends on (2026-12-03). An
    item whose dependencies all lie on one branch's path runs right after the deepest of them; only one needing several
    branches goes to the next stage."""
    from swarm.tasks import stages

    def t(x, *then):
        return {"id": x, "then": list(then)}
    five = ["tree", "j6", "j7", "load", "j5"]
    deps = {"tree": [], "j6": [], "j7": [], "load": [], "j5": ["tree"], "theme": five}
    assert stages(deps, five + ["theme"]) == [[t("tree", t("j5")), t("j6"), t("j7"), t("load")], [t("theme")]]
    deps = {"a": [], "b": ["a"], "c": ["a", "b"], "d": [], "e": ["d"], "f": ["d"], "g": ["c", "e"]}
    assert stages(deps, list("abcdefg")) == [[t("a", t("b", t("c"))), t("d", t("e"), t("f"))], [t("g")]]
    assert stages({}, []) == []


def test_an_independent_item_never_waits_for_an_unrelated_one():
    """However slow `slow` and its chain are, `quick` and `docs` start at once and `api` starts when `core` is done."""
    from swarm.tasks import stages
    deps = {"slow": [], "slow-2": ["slow"], "core": [], "api": ["core"], "quick": [], "docs": []}
    plan = stages(deps, ["slow", "slow-2", "core", "api", "quick", "docs"])
    assert len(plan) == 1 and [x["id"] for x in plan[0]] == ["slow", "core", "quick", "docs"]
    assert [x["id"] for x in plan[0][1]["then"]] == ["api"] and plan[0][2]["then"] == [] and plan[0][3]["then"] == []


def test_the_rounds_workflow_is_its_stages_and_what_waits_on_an_item_starts_beside_its_review_once_it_is_built():
    """Each stage is a fork and a join (a stage of one tree is its bare branch). An item something waits on is built
    first as a workflow of its own (swarm_item_build); then one fork holds the item's own loop, starting at its review
    with that build, beside each dependent, which goes at once when the build finished and otherwise waits for the
    item's loop. The definition holds no item text: what every item shares is read from ``ctx``, the rest from the
    item's own ``e<n>``."""
    from swarm.tasks import item_build_workflow, round_workflow

    def t(x, *then):
        return {"id": x, "then": list(then)}
    plan = [[t("d", t("e"), t("f")), t("a", t("b"))], [t("g")]]
    ids = ["d", "e", "f", "a", "b", "g"]
    flows = {x: {"name": "swarm_item", "taskReferenceName": f"item_{x}_r2", "type": "SUB_WORKFLOW",
                 "subWorkflowParam": {"name": "swarm_item"}} for x in ids}
    inputs = {x: {"round": 2, "item": {"id": x}} for x in ids}
    wf = round_workflow(2, flows, inputs, plan, shared=("round",))
    assert wf["name"] == "swarm_round_graph" and wf["version"] == 1
    assert [(x["type"], x["taskReferenceName"]) for x in wf["tasks"]] == [
        ("FORK_JOIN", "stage1"), ("JOIN", "stage1_join"), ("SUB_WORKFLOW", "item_g_r2")]
    d_branch, a_branch = wf["tasks"][0]["forkTasks"]
    assert [x["taskReferenceName"] for x in d_branch] == ["build_d_r2", "after_d", "after_d_join"]
    build = d_branch[0]
    assert build["subWorkflowParam"] == {"name": "swarm_item_build", "workflowDefinition": item_build_workflow()}
    assert build["inputParameters"] == {"round": "${workflow.input.ctx.round}", "item": "${workflow.input.e0.item}"}
    own, to_e, to_f = d_branch[1]["forkTasks"]
    assert [x["taskReferenceName"] for x in own] == ["item_d_r2"]
    assert own[0]["inputParameters"] == {"round": "${workflow.input.ctx.round}", "item": "${workflow.input.e0.item}",
                                         "given": "${build_d_r2.output.prep.prepared}",
                                         "givenPrep": "${build_d_r2.output.prep}", "givenWork": "${build_d_r2.output.work}"}
    assert [x["taskReferenceName"] for x in to_e] == ["when_e_r2", "item_e_r2"]
    when = to_e[0]
    assert when["type"] == "SWITCH" and when["inputParameters"] == {"built": "${build_d_r2.output.work.structured.done}"}
    assert [(x["type"], x["taskReferenceName"]) for x in when["decisionCases"]["true"]] == [("SET_VARIABLE", "go_e_r2")]
    assert [(x["type"], x["taskReferenceName"], x["joinOn"]) for x in when["defaultCase"]] == [
        ("JOIN", "wait_e_r2", ["item_d_r2"])]
    assert d_branch[2]["joinOn"] == ["item_d_r2", "item_e_r2", "item_f_r2"]
    assert [x["taskReferenceName"] for x in a_branch] == ["build_a_r2", "after_a", "after_a_join"]   # one child too
    assert [[y["taskReferenceName"] for y in br] for br in a_branch[1]["forkTasks"]] == [
        ["item_a_r2"], ["when_b_r2", "item_b_r2"]]
    assert wf["tasks"][1]["joinOn"] == ["after_d_join", "after_a_join"]
    assert wf["tasks"][2]["inputParameters"] == {"round": "${workflow.input.ctx.round}", "item": "${workflow.input.e5.item}"}
    assert "version" not in wf["tasks"][2]["subWorkflowParam"]   # one registered version of swarm_item, never pinned
    # Without shared keys every input is the item's own.
    alone = round_workflow(2, {"g": flows["g"]}, {"g": inputs["g"]}, [[t("g")]])
    assert alone["tasks"][0]["inputParameters"] == {"round": "${workflow.input.e0.round}", "item": "${workflow.input.e0.item}"}


def test_an_items_first_build_is_swarm_items_own_model_policy_prep_and_build_steps():
    """The build that lets dependents start early is the item's loop's first prep and build, as swarm_item.json has
    them, so the two can never drift apart; its output starts the item's loop at the review."""
    import json
    import os
    from swarm.tasks import item_build_workflow
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    item = json.load(open(os.path.join(here, "workflows", "swarm_item.json")))
    start = next(t for t in item["tasks"][2]["loopOver"] if t["taskReferenceName"] == "start_switch")
    steps = {t["taskReferenceName"]: t for t in start["defaultCase"]}
    wf = item_build_workflow()
    assert wf["name"] == "swarm_item_build" and wf["version"] == 1
    assert [t["taskReferenceName"] for t in wf["tasks"]] == ["model_policy", "prep", "work"]
    assert wf["tasks"][0] == item["tasks"][0] and wf["tasks"][2] == steps["work"]
    assert wf["tasks"][1]["inputParameters"] == {**steps["prep"]["inputParameters"], "item": "${workflow.input.item}"}
    assert wf["outputParameters"] == {"prep": "${prep.output}", "work": "${work.output}"}


@pytest.mark.parametrize("flow", ["", "qa"])
def test_every_item_joins_the_graph_whatever_the_money_left_and_none_waits_unasked(
        tmp_path, monkeypatch, fake_task_input, round_graph, flow):
    """The person's rule (2026-12-04): nobody is ever stuck because of funding. Run 0dbf51c8's round chose what the
    money paid for when it began, left 13 items out until it ended, and the $75 its person added meanwhile sat unused;
    QA and product rounds left a charter out "for a later round or the report". Now every item is in its round's graph,
    with its dependencies, whatever the money left: an attempt the money does not pay for waits at its first step
    (swarm_item_prep, _budget_gate) and asks then. Compiling a round asks nobody."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git, permissions
    from swarm import tasks as st
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = f"run-all-in{flow}"
    monkeypatch.setattr(st, "_room", lambda run, rnd, ceiling: 0.0)               # not a dollar left
    items = [_it("store"), _it("cli"), _it("api", "store"), _it("ui", "api")]
    out = _dispatch(fake_task_input, run, items, work, **({"flow": flow} if flow else {}), ceilingUsd=30)
    before, _ = round_graph(out)
    # All four, in their order: store's dependents start after its first build, ui after api's; cli waits for nothing.
    assert {r for r in before if r.startswith("item_")} == {"item_store_r1", "item_api_r1", "item_ui_r1", "item_cli_r1"}
    assert before["item_cli_r1"] == set() and "build_api_r1" in before["item_ui_r1"] and out["count"] == 4
    fact = st._round_facts(run, 1, st.ROUND_KIND)[-1]
    assert sorted(x["id"] for x in fact["items"]) == ["api", "cli", "store", "ui"] and fact["waitingForBudget"] == []
    assert fact["deps"]["ui"] == ["api"] and fact["deps"]["api"] == ["store"]
    assert [r for r in permissions.requests(run).values() if r["kind"] == "budget"] == []


def test_a_release_never_sets_an_item_blocked(tmp_path, monkeypatch, fake_task_input):
    """Holds and waits made items BLOCKED until the round ended: run 9ba7a2cf's round 5 ran 2 items in a width of 10
    (2026-12-03). Whatever an attempt's outcome, the release records it and decides the item's own loop; it never
    blocks the item or anything behind it."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, git
    from common import team_board as tb
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-never-blocked"
    items = [_it("core-server"), _it("pubsub", "core-server"), _it("store"), _it("ui", "store"), _it("net")]
    _dispatch(fake_task_input, run, items, work)
    outcomes = [
        (items[0], {"status": "success", "structured": {"summary": "s", "done": True, "files": ["a"]}}, True),
        (items[1], {"status": "success", "structured": {"summary": "s", "done": False, "files": [],
                                                        "blockers": ["needs store's schema first"]}}, True),
        (items[2], {"status": "success", "structured": {"summary": "s", "done": True, "files": ["b"]}}, False),
        (items[2], {"status": "success", "structured": {"summary": "s", "done": True, "files": ["b"]}}, False),
        (items[4], {"status": "success", "structured": {"summary": "s", "done": False, "files": [], "permissions": [
            {"kind": "network", "target": "proxy.golang.org", "why": "modules"}]}}, False),
        (items[4], {"status": "error_max_budget_usd", "structured": None}, False),
        (items[4], {"status": "interrupted"}, False)]
    for item, work_out, accepted in outcomes:
        swarm_item_release(fake_task_input(
            item=item, round=1, runId=run, workdir=work, rung=0, reviewRung=0, maxRung=3, work=work_out,
            review={"status": "success", "structured": {"accepted": accepted, "notes": "n", "fixed": []}}))
    states = [f["data"]["state"] for f in bb.read_facts(run, kind="state")]
    assert tb.BLOCKED not in states
    assert all(x["state"] != tb.BLOCKED for x in tb.fold_board(run)["items"].values())


def test_a_review_skipped_this_attempt_is_not_read_as_the_last_attempts_review(tmp_path, monkeypatch, fake_task_input):
    """In the item's loop, ``${review.output}`` is still the last attempt's review when this attempt's review was
    skipped (the harness rejected the item): its verdict must not decide this attempt, reach its notes, or count on
    the reviewer's ladder."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, git
    from swarm.tasks import REPORT_KIND
    work = str(tmp_path / "clone")
    git.ensure_ready(work)

    def release(run, **extra):
        swarm_item_release(fake_task_input(
            item={**_it("api"), "attempt": 2}, round=1, runId=run, workdir=work, rung=1, reviewRung=0, maxRung=3,
            work={"status": "success", "structured": {"summary": "built", "done": True, "files": ["api.js"]}},
            review={"status": "success", "structured": {"accepted": False, "notes": "attempt 1 had no handler",
                                                        "fixed": []}}, **extra))
        return [f["data"] for f in bb.read_facts(run, kind=REPORT_KIND)][-1]

    stale = release("run-read")
    assert stale["reviewAccepted"] is False and "attempt 1 had no handler" in stale["reviewNotes"]
    skipped = release("run-skip", reviewing="skip")
    assert skipped["reviewAccepted"] is None and "attempt 1 had no handler" not in skipped["reviewNotes"]


def test_the_item_workflow_loops_build_and_review_while_its_release_says_again():
    """A rework or a continuation ran as a new nested swarm_item started from the release; run 100c919e nested 89 runs
    ten deep (2026-12-03). Now it is the item's own loop, and nothing else starts from inside an item."""
    import json
    import os
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    wf = json.load(open(os.path.join(here, "workflows", "swarm_item.json")))
    assert [t["taskReferenceName"] for t in wf["tasks"]] == ["model_policy", "init_item", "attempts"]
    assert wf["tasks"][1]["inputParameters"] == {"item": "${workflow.input.item}", "given": "${workflow.input.given}",
                                                "reviewRepair": {"sessionId": ""}}
    loop = wf["tasks"][2]
    assert loop["type"] == "DO_WHILE" and "$.release['again'] === true" in loop["loopCondition"]
    assert [t["taskReferenceName"] for t in loop["loopOver"]] == [
        "start_switch", "attempt", "own_checks", "own_checks_join", "reviewing", "review_switch", "release", "next_attempt"]
    release = next(t for t in loop["loopOver"] if t["taskReferenceName"] == "release")
    assert release["inputParameters"]["item"] == "${workflow.variables.item}"
    assert release["inputParameters"]["reviewing"] == "${reviewing.output.review}"
    assert release["inputParameters"]["work"] == "${attempt.output.result.work}"
    assert loop["loopOver"][-1]["inputParameters"] == {
        "item": "${release.output.next}", "given": "no", "reviewRepair": "${release.output.reviewRepair}"}
    prep, work = loop["loopOver"][0]["defaultCase"]
    assert prep["inputParameters"]["reviewRepair"] == "${workflow.variables.reviewRepair}"
    assert work["inputParameters"]["resumeSessionId"] == "${workflow.variables.reviewRepair.sessionId}"
    # The one fork in the loop runs the checks a fix names (check_run tasks, test_review_measurement.py): no item starts
    # another item.
    assert [t["taskReferenceName"] for t in loop["loopOver"] if t["type"] in ("FORK_JOIN_DYNAMIC", "FORK_JOIN")] == ["own_checks"]
    assert wf["outputParameters"] == {"item": "${attempt.output.result.prep.itemId}",
                                      "accepted": "${release.output.accepted}"}


def test_an_item_given_its_first_build_starts_its_loop_at_the_review_and_nothing_keeps_the_build_in_its_variables():
    """The round graph builds an item first when something waits on it; the item's loop then starts at the review with
    that build (``given``), and its later attempts prep and build again. The build is chosen per iteration by the
    ``attempt`` step, never stored in the workflow's variables: the server fails a workflow whose variables pass
    256 KB, and a prep and a build output together can."""
    import json
    import os
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    wf = json.load(open(os.path.join(here, "workflows", "swarm_item.json")))
    assert wf["inputTemplate"]["given"] == "no" and {"given", "givenPrep", "givenWork"} <= set(wf["inputParameters"])
    loop = {t["taskReferenceName"]: t for t in wf["tasks"][2]["loopOver"]}
    start = loop["start_switch"]
    assert start["type"] == "SWITCH" and start["inputParameters"] == {"given": "${workflow.variables.given}"}
    assert [t["taskReferenceName"] for t in start["decisionCases"]["yes"]] == ["use_given"]
    assert [t["taskReferenceName"] for t in start["defaultCase"]] == ["prep", "work"]
    attempt = loop["attempt"]
    assert attempt["type"] == "INLINE" and attempt["inputParameters"]["evaluatorType"] == "graaljs"
    assert {k: attempt["inputParameters"][k] for k in ("given", "givenPrep", "givenWork", "prep", "work")} == {
        "given": "${workflow.variables.given}", "givenPrep": "${workflow.input.givenPrep}",
        "givenWork": "${workflow.input.givenWork}", "prep": "${prep.output}", "work": "${work.output}"}
    # Everything after the build reads it from `attempt`, never from prep or work directly.
    later = json.dumps([loop[k] for k in ("reviewing", "review_switch", "release")])
    assert "${prep.output" not in later and "${work.output" not in later and "${attempt.output.result.prep." in later
    # No variable ever holds a prep or a build output.
    def walk(tasks):
        for t in tasks:
            yield t
            for k in ("loopOver", "defaultCase"):
                yield from walk(t.get(k) or [])
            for case in (t.get("decisionCases") or {}).values():
                yield from walk(case)
    for t in walk(wf["tasks"]):
        if t["type"] == "SET_VARIABLE":
            assert not any(str(v).startswith(("${prep.output", "${work.output", "${attempt.output", "${workflow.input.given"))
                           and k != "given" for k, v in t["inputParameters"].items()), t["taskReferenceName"]


def test_an_items_prep_says_it_prepared_so_a_build_that_got_that_far_is_given_to_the_items_loop(
        tmp_path, monkeypatch, fake_task_input):
    """``given`` is the build's ``prep.prepared``: "yes" only from a prep that ran. After a build that failed outright
    the value is missing, and the item runs its whole loop itself."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    from swarm.tasks import swarm_item_prep
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    out = swarm_item_prep(fake_task_input(item=_it("api"), round=1, runId="run-prep", workdir=work,
                                          repoPath=work)).output_data
    assert out["prepared"] == "yes" and out["itemId"] == "api"


def test_a_sessions_share_of_the_room_leaves_out_the_items_that_wait_for_budget(tmp_path, monkeypatch, fake_task_input):
    """The round's record now names the items left out for budget too (``waitingForBudget``). They start no session in
    this round, so they take no share: counted, they would halve what each started session may spend."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, git
    from swarm import tasks as st
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-share"
    bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 1, "items": [_it(x) for x in "abcd"],
                                                  "waitingForBudget": ["c", "d"]})
    monkeypatch.setattr(st, "_room", lambda run, rnd, ceiling: 40.0)
    out = st.swarm_item_prep(fake_task_input(item=_it("a"), round=1, runId=run, workdir=work, repoPath=work,
                                             ceilingUsd=40)).output_data
    assert out["capUsd"] == 10.0   # $40 over a and b, two sessions each; not over all four


def test_every_join_of_a_rounds_graph_is_synchronous(tmp_path, monkeypatch, fake_task_input):
    """An asynchronous JOIN that has waited long is looked at every 30 s (test_check_argv_and_joins.py holds the rule
    for the workflow files). The round's graph is generated, and its joins were not synchronous: run 818d5085's round
    1 ended 29 s after its last item (2026-12-03)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    out = _dispatch(fake_task_input, "run-joins", [_it("store"), _it("cli"), _it("api", "store"), _it("ui", "api")], work)
    (task,) = out["dynamicTasks"]
    joins = []

    def walk(tasks):
        for t in tasks:
            if t["type"] == "JOIN":
                joins.append(t)
            for branch in [*(t.get("forkTasks") or []), *(t.get("decisionCases") or {}).values(), t.get("defaultCase") or []]:
                walk(branch)
    walk(task["subWorkflowParam"]["workflowDefinition"]["tasks"])
    assert len(joins) >= 3 and all(j.get("joinMode") == "SYNC" for j in joins), [j["taskReferenceName"] for j in joins]


def test_a_product_rounds_item_is_never_dropped_as_qa_work_when_the_step_is_not_told_its_flow(tmp_path, monkeypatch, fake_task_input, round_graph):
    """No workflow passes `flow` to swarm_dispatch. Product run bf20759d's round 2 was taken for a build's round, and its
    `screens-contract` item was dropped as QA's work for the word "screens": rounds 2 and 3 started nothing and the run
    ended INCOMPLETE (2026-12-04). The round's kind is read from its items."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import git
    from swarm import tasks as st
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    item = {"id": "screens-contract", "title": "Make the screens and the bar a contract", "brief": "journey G has no screen",
            "lens": "design", "flow": "product", "kind": "product-design", "dependsOn": [], "rung": 0}
    assert st.round_flow({}, [item]) == "product" and st.round_flow({"flow": "qa"}, [item]) == "qa"
    assert st.round_flow({}, [_it("store")]) == ""
    out = _dispatch(fake_task_input, "run-product", [item], work, ceilingUsd=100)
    before, _ = round_graph(out)
    assert set(before) == {"item_screens-contract_r1"} and out["count"] == 1
    # A build round still leaves QA's work out: an item that only fixes QA's checks. One named for a journey or screens
    # that fixes nothing of QA's is build work, and built.
    out = _dispatch(fake_task_input, "run-build", [{**_it("repair-j1"), "fixes": ["journey-j1-sign-in"]},
                                                   _it("android-screens-home"), _it("store")], work)
    assert set(round_graph(out)[0]) == {"item_android-screens-home_r1", "item_store_r1"}


def test_a_reviewer_who_rejects_an_item_gets_its_own_session_back_to_repair_it(tmp_path, fake_task_input, monkeypatch):
    from swarm.tasks import swarm_item_prep, _miss_cause
    from common import permissions
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    assert "harness" not in permissions.AGENT_KINDS
    assert _miss_cause({"status": "success", "structured": {"permissions": [{"kind": "harness"}]}}) == "not_accepted"
    args = dict(runId="review-repair", workdir=str(tmp_path), round=1)
    release = swarm_item_release(fake_task_input(
        **args, item=_it("api"), rung=0, reviewRung=2, maxRung=3,
        work={"status": "success", "structured": {"done": True}},
        review={"status": "success", "sessionId": "review-session",
                "structured": {"accepted": False, "notes": "Fix the route"}})).output_data
    assert release["again"] and release["reviewRepair"] == {"sessionId": "review-session", "rung": 2}
    prep = swarm_item_prep(fake_task_input(**args, item=release["next"], reviewRepair=release["reviewRepair"])).output_data
    assert prep["modelRole"] == "review" and prep["rung"] == 2
    assert "Fix the route" in prep["promptContext"]["item"]

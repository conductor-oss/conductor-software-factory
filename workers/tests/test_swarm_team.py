"""The design team's guards: one lead owns the seams, designers only where they pay, nobody else edits
the lead's files (swarm/team.py)."""
from __future__ import annotations

import json
import os

import pytest

from common import git
from swarm import team
from swarm.tasks import swarm_dispatch, swarm_formal, swarm_item_prep, swarm_item_release, swarm_round


def _it(iid, *deps, kind="api", owns=None):
    out = {"id": iid, "title": iid, "brief": iid, "kind": kind, "rung": 0, "dependsOn": list(deps)}
    if owns is not None:
        out["owns"] = owns
    return out


def _plan(items):
    return {"items": items, "checks": [], "retireChecks": [], "spec": {"kind": "none", "why": "small"},
            "design": {"docs": [], "why": "none"}, "verification": {"focuses": [], "why": "small"}}


GOOD = [_it("storage-design", kind="design", owns=["design/storage.md"]), _it("heap", "storage-design"),
        _it("index", "storage-design"), _it("api")]


def test_architects_setting():
    assert team.architects_mode("") == "auto" and team.architects_mode("auto") == "auto"
    assert team.architects_mode("1") == 1 and team.architects_mode(0) == 1  # the lead is always there
    assert team.designer_cap("auto") == team.MAX_DESIGNERS and team.designer_cap(1) == 0 and team.designer_cap(3) == 2
    assert team.designer_cap(50) == team.MAX_DESIGNERS
    with pytest.raises(ValueError):
        team.architects_mode("many")


def test_only_an_established_auto_build_bypasses_the_design_kickoff():
    assert team.planning_route("auto", "auto", "new", established=True) == "solo"
    for architects, design, established in [("auto", "auto", False), (3, "auto", True), ("auto", "always", True)]:
        assert team.planning_route(architects, design, "new", established=established) == "team"


def test_a_valid_design_team_passes():
    assert team.design_problems(_plan(GOOD), "auto") == []
    assert team.design_problems(_plan([_it("api")]), 1) == []  # no design items: nothing to check


def test_the_design_team_rules_go_back_to_the_lead():
    assert "one architect" in team.design_problems(_plan(GOOD), 1)[0]
    two = GOOD + [_it("sql-design", kind="design", owns=["design/sql.md"]), _it("p", "sql-design"), _it("q", "sql-design")]
    assert any("at most 1" in p for p in team.design_problems(_plan(two), 2))
    lonely = [_it("ui-design", kind="design", owns=["design/ui.md"]), _it("page", "ui-design")]
    assert any("1 build item(s) depending" in p for p in team.design_problems(_plan(lonely), "auto"))
    greedy = [_it("d", kind="design", owns=["design/d.md", ".cc/design.md"]), _it("a", "d"), _it("b", "d")]
    assert any("your own files" in p for p in team.design_problems(_plan(greedy), "auto"))
    nodoc = [_it("d", kind="design", owns=["src/stub.ts"]), _it("a", "d"), _it("b", "d")]
    assert any("design/<part>.md" in p for p in team.design_problems(_plan(nodoc), "auto"))
    chained = [_it("d1", kind="design", owns=["design/a.md"]), _it("d2", "d1", kind="design", owns=["design/b.md"]),
               _it("x", "d1"), _it("y", "d2"), _it("z", "d2")]
    assert any("never on each other" in p for p in team.design_problems(_plan(chained), "auto"))


def test_the_plan_gate_sends_a_bad_design_team_back_like_a_bad_spec(tmp_path, fake_task_input):
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    out = swarm_formal(fake_task_input(workdir=work, plan={"structured": _plan(GOOD)}, specs="none", design="auto",
                                       existingSpec="", architects="1")).output_data
    assert out["ok"] is False and "one architect" in out["feedback"] and "THE HARNESS REJECTED" in out["feedback"]
    fine = swarm_formal(fake_task_input(workdir=work, plan={"structured": _plan(GOOD)}, specs="none", design="auto",
                                        existingSpec="", architects="auto")).output_data
    assert fine["ok"] is True and fine["feedback"] == ""


def test_what_planning_changed_outside_design_and_cc_is_put_back_and_the_plan_stands(tmp_path, fake_task_input):
    """16 of 30 rejected first plans were sent back only because the lead's commands had rewritten a lockfile."""
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    with open(os.path.join(work, "package-lock.json"), "w") as fh:
        fh.write("{}\n")
    git.git(work, "add", "-A")
    git.git(work, "commit", "-q", "-m", "lock")
    with open(os.path.join(work, "package-lock.json"), "w") as fh:
        fh.write('{"rewritten": true}\n')
    os.makedirs(os.path.join(work, "android", ".gradle"))
    open(os.path.join(work, "android", ".gradle", "checksums.lock"), "w").close()
    out = swarm_formal(fake_task_input(workdir=work, plan={"structured": _plan(GOOD)}, specs="none", design="auto",
                                       existingSpec="", architects="auto")).output_data
    assert out["ok"] is True and out["feedback"] == ""
    assert set(out["putBack"]) == {"package-lock.json", "android/.gradle/checksums.lock"}
    assert open(os.path.join(work, "package-lock.json")).read() == "{}\n"
    assert not os.path.exists(os.path.join(work, "android", ".gradle", "checksums.lock"))


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def test_the_lead_files_are_put_back_unless_handed_over(tmp_path):
    work = str(tmp_path / "w")
    for rel in (".cc/design.md", ".cc/checks/a.mjs", "design/architecture.md", ".cc/checks.json", "src/app.js"):
        _write(work, rel, rel)
    team.snapshot(work, 1)
    _write(work, ".cc/design.md", "an item rewrote the seams")
    _write(work, ".cc/checks/new.mjs", "an item added a check")
    os.remove(os.path.join(work, ".cc/checks/a.mjs"))
    _write(work, "design/architecture.md", "handed to an item")
    _write(work, "src/app.js", "item code")
    out = {x["path"]: x["action"] for x in team.restore(work, 1, ["design/architecture.md"])}
    assert out == {".cc/design.md": "restored", ".cc/checks/new.mjs": "removed", ".cc/checks/a.mjs": "restored"}
    assert open(os.path.join(work, ".cc/design.md")).read() == ".cc/design.md"
    assert open(os.path.join(work, "design/architecture.md")).read() == "handed to an item"  # granted
    assert open(os.path.join(work, "src/app.js")).read() == "item code"  # not the lead's
    assert team.restore(work, 7, []) == []  # no snapshot of that round: nothing touched


def test_dispatch_puts_design_items_first_and_keeps_the_lead_files(tmp_path, monkeypatch, fake_task_input, round_graph):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    _write(work, ".cc/design.md", "seams")
    many = [_it(f"a{n}") for n in range(4)] + GOOD
    out = swarm_dispatch(fake_task_input(items=many, round=1, runId="run-team", workdir=work, maxWidth=3)).output_data
    before, _ = round_graph(out)
    assert before["build_storage-design_r1"] == set()   # the width never drops a design item, and it runs first
    assert before["item_heap_r1"] == before["item_index_r1"] == {"build_storage-design_r1"}
    assert before["item_api_r1"] == set()
    assert os.path.isfile(os.path.join(team._snapshots(work), "r1", "manifest.json"))
    assert not os.path.exists(os.path.join(work, ".cc-cache", "protected"))  # nothing a test runner could collect


def test_a_rounds_copy_of_the_lead_files_is_kept_outside_the_tree_and_one_written_inside_it_still_restores(tmp_path):
    """Run 6941769e: `vitest run .cc/checks/x.test.tsx` also ran the round's copy at .cc-cache/protected/r1/files/..., whose
    imports cannot resolve from there. The copy is in the git directory now; a run in flight across the move wrote its
    round in the tree, and that round is still put back."""
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    _write(work, ".cc/checks/a.mjs", "the lead's check")
    team.snapshot(work, 1)
    assert team._snapshots(work).startswith(git.git(work, "rev-parse", "--absolute-git-dir").stdout.strip())
    assert [p for p in os.listdir(work) if p != ".git"] == [".cc"]
    _write(work, ".cc/checks/a.mjs", "changed by an item")
    assert team.restore(work, 1, []) == [{"path": ".cc/checks/a.mjs", "action": "restored"}]
    # A round written where the copies were kept before.
    old = os.path.join(work, ".cc-cache", "protected", "r2")
    os.makedirs(os.path.join(old, "files", ".cc", "checks"))
    with open(os.path.join(old, "files", ".cc", "checks", "a.mjs"), "w") as fh:
        fh.write("the lead's check")
    import hashlib
    with open(os.path.join(old, "manifest.json"), "w") as fh:
        json.dump({".cc/checks/a.mjs": hashlib.sha256(b"the lead's check").hexdigest()}, fh)
    _write(work, ".cc/checks/a.mjs", "changed again")
    assert team.restore(work, 2, []) == [{"path": ".cc/checks/a.mjs", "action": "restored"}]
    assert open(os.path.join(work, ".cc/checks/a.mjs")).read() == "the lead's check"


def test_designers_run_on_the_design_role_inside_what_they_own(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-roles"
    swarm_dispatch(fake_task_input(items=GOOD, round=1, runId=run, workdir=work, maxWidth=10))
    d = swarm_item_prep(fake_task_input(item=GOOD[0], round=1, runId=run, workdir=work)).output_data
    assert d["modelRole"] == "code" and d["writeRoots"] == ["design/storage.md", ".cc/checks"]   # and the checks it proposes
    assert d["templateKey"] == "swarm_design" and "heap" in d["promptContext"]["itemGuide"]
    assert "THIS IS A DESIGN ITEM" in d["reviewContext"]["reviewFocus"]
    assert "WHEN SOURCES DISAGREE" in d["promptContext"]["precedence"]
    b = swarm_item_prep(fake_task_input(item=GOOD[1], round=1, runId=run, workdir=work)).output_data
    assert b["modelRole"] == "code" and b["writeRoots"] == []
    assert "`design/storage.md`" in b["promptContext"]["itemGuide"] and b["reviewContext"]["reviewFocus"] == ""


def test_a_designer_reporting_files_it_does_not_own_is_not_accepted(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-strays"
    swarm_dispatch(fake_task_input(items=GOOD, round=1, runId=run, workdir=work, maxWidth=10))
    out = swarm_item_release(fake_task_input(
        item=GOOD[0], round=1, runId=run, workdir=work, rung=0, reviewRung=0,
        work={"status": "success", "structured": {"summary": "designed", "done": True,
                                                  "files": ["design/storage.md", ".cc/design.md"]}},
        review={"status": "success", "structured": {"accepted": True, "notes": "fine", "fixed": []}})).output_data
    assert out["accepted"] is False and out["again"] is False
    # Nothing is held behind it: heap and index stay in the round's graph (run 9ba7a2cf, 2026-12-03).
    from common import team_board
    board = team_board.fold_board(run)["items"]
    assert board["heap"]["state"] == team_board.BACKLOG and board["index"]["state"] == team_board.BACKLOG
    assert team.outside_owns(GOOD[0], ["design/storage.md", ".cc/design.md"]) == [".cc/design.md"]
    ok = swarm_item_release(fake_task_input(
        item={**GOOD[0], "id": "storage-design"}, round=1, runId=run, workdir=work, rung=0, reviewRung=0,
        work={"status": "success", "structured": {"summary": "designed", "done": True, "files": ["./design/storage.md"]}},
        review={"status": "success", "structured": {"accepted": True, "notes": "fine", "fixed": []}})).output_data
    assert ok["accepted"] is True


def test_fold_puts_back_what_items_changed_and_tells_the_team(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import team_board
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    _write(work, ".cc/checks.json", "[]")
    run = "run-fold"
    swarm_dispatch(fake_task_input(items=[_it("api")], round=1, runId=run, workdir=work, maxWidth=10))
    _write(work, ".cc/checks.json", '[{"id": "weakened"}]')
    out = swarm_round(fake_task_input(runId=run, round=1, workdir=work, repoPath=work)).output_data
    assert json.load(open(os.path.join(work, ".cc/checks.json"))) == []
    assert any(r.get("restoredLeadFiles") for r in out["reports"])
    lessons = team_board.fold_board(run).get("lessons") or []
    assert any("Put back the lead architect's files" in str(x) for x in lessons)


def test_a_rejected_design_goes_back_to_its_architect_at_most_twice(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import team_board
    from swarm.tasks import swarm_design_dispatch, swarm_design_fold
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-rework"
    kick = {"structured": {"team": True, "why": "parts", "parts": [{"id": "core", "title": "Core", "brief": "b"},
                                                                    {"id": "data", "title": "Data", "brief": "b"}]}}
    out = swarm_design_dispatch(fake_task_input(kickoff=kick, round=0, runId=run, workdir=work, maxWidth=10,
                                                architects="auto")).output_data
    assert out["designers"] == ["design-core", "design-data"]
    item = {"id": "design-data", "title": "Design: Data", "brief": "b", "kind": "design", "rung": 0, "dependsOn": [],
            "owns": ["design/data.md"]}

    def release(it):
        return swarm_item_release(fake_task_input(
            item=it, round=0, runId=run, workdir=work, rung=0, reviewRung=0,
            work={"status": "success", "structured": {"summary": "designed", "done": True, "files": ["design/data.md"]}},
            review={"status": "success", "structured": {"accepted": False, "notes": "uses Copy(); keyspace has Clone()",
                                                        "fixed": []}})).output_data

    first = release(item)   # the design's own loop (swarm_item.json `attempts`) runs again with `next`
    assert first["again"] is True and first["next"]["rung"] == 1 and first["next"]["attempt"] == 2
    assert "Clone()" in first["next"]["brief"]
    assert team_board.fold_board(run)["items"]["design-data"]["state"] == team_board.IN_PROGRESS
    second = release(first["next"])
    assert second["again"] is True and second["next"]["rung"] == 2
    assert second["next"]["brief"].count("YOUR REVIEW DID NOT ACCEPT") == 1
    third = release(second["next"])
    assert third["again"] is False  # its reworks are used up: the lead settles it
    fold = swarm_design_fold(fake_task_input(runId=run)).output_data
    assert "STILL NOT ACCEPTED" in fold["text"] and "after 3 attempt(s)" in fold["text"]


def test_each_architect_is_told_who_designs_beside_it(tmp_path, monkeypatch, fake_task_input, round_graph):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import swarm_design_dispatch
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    run = "run-roster"
    kick = {"structured": {"team": True, "why": "x", "parts": [{"id": "core", "title": "Core", "brief": "protocol"},
                                                               {"id": "data", "title": "Data", "brief": "types"}]}}
    out = swarm_design_dispatch(fake_task_input(kickoff=kick, round=0, runId=run, workdir=work, maxWidth=10,
                                                architects="auto")).output_data
    assert out["dynamicTasks"][0]["taskReferenceName"] == "design_graph_r0"   # its own graph, beside round 0's
    before, inputs = round_graph(out)
    assert before == {"item_design-core_r0": set(), "item_design-data_r0": set()}   # the architects design together
    me = inputs["item_design-data_r0"]["item"]
    prep = swarm_item_prep(fake_task_input(item=me, round=0, runId=run, workdir=work)).output_data
    roster = prep["promptContext"]["team"]
    assert "design-core" in roster and "NOT YOURS" in roster and "only subsystem" not in roster
    assert me["rung"] == 1  # architects start on the designer rung (Sonnet high), not the cheapest


def test_the_plan_is_assembled_from_the_teams_proposals_and_the_leads_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb
    from swarm.tasks import REPORT_KIND, _team_reports, assemble_plan
    run = "run-assemble"
    chk = lambda cid, f: {"id": cid, "file": f".cc/checks/{f}.mjs", "command": f"node .cc/checks/{f}.mjs", "scenario": "s", "covers": []}
    bb.post_fact(run, "harness", REPORT_KIND, {"round": 0, "item": "design-core", "accepted": True,
                 "proposedItems": [{"id": "resp", "title": "RESP", "brief": "b", "kind": "api", "rung": 0, "dependsOn": []},
                                   {"id": "server", "title": "Server", "brief": "b", "kind": "api", "rung": 0, "dependsOn": ["resp"]}],
                 "proposedChecks": [chk("ping", "ping")]})
    bb.post_fact(run, "harness", REPORT_KIND, {"round": 0, "item": "design-data", "accepted": True,
                 "proposedItems": [{"id": "server", "title": "Data server", "brief": "b", "kind": "api", "rung": 0, "dependsOn": []}],
                 "proposedChecks": [chk("ping", "ping"), chk("strings", "strings")]})
    reports = _team_reports(run)
    ids = sorted(x["id"] for r in reports for x in r["proposedItems"])
    assert ids == ["core-resp", "core-server", "data-server"]  # two parts' `server` no longer collide
    plan = assemble_plan(reports, {"dropItems": ["data-server"], "dropChecks": [], "decisions": "d",
                                   "items": [{"id": "core-server", "title": "Server", "brief": "bigger", "kind": "api",
                                              "rung": 1, "dependsOn": ["core-resp"]}],
                                   "checks": [], "retireChecks": [], "spec": {"kind": "none", "why": "x"},
                                   "design": {"docs": [], "why": "x"}, "verification": {"focuses": [], "why": "x"}})
    by = {x["id"]: x for x in plan["items"]}
    assert set(by) == {"core-resp", "core-server"} and by["core-server"]["brief"] == "bigger"
    assert by["core-server"]["dependsOn"] == ["core-resp"]
    assert [c["file"] for c in plan["checks"]] == [".cc/checks/ping.mjs", ".cc/checks/strings.mjs"]  # one script, one check


def _cap(work, part, scenarios):
    body = "## Purpose\nP.\n\n## Requirements\n### Requirement: R\nThe system SHALL work.\n\n" + "".join(
        f"#### Scenario: {s}\n- **WHEN** x\n- **THEN** y\n\n" for s in scenarios)
    _write(work, f".cc/openspec/specs/{part}/spec.md", body)


def test_an_architects_spec_is_checked_when_it_finishes_and_sent_back_to_it(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    item = team.design_items({"team": True, "parts": [{"id": "keyspace", "title": "K", "brief": "b", "owns": "keys"}]},
                             "auto", spec_kind="openspec")[0]
    good = {"proposedChecks": [{"id": "keyspace-dump", "covers": ["keyspace: DUMP and RESTORE round trip"]}]}
    _cap(work, "keyspace", ["keyspace: DUMP and RESTORE round trip"])
    assert team.lint_part(work, item, good) == []
    _cap(work, "keyspace", ["DUMP and RESTORE round trip", "keyspace: TTL", "keyspace: TTL"])
    problems = " | ".join(team.lint_part(work, item, good))
    assert "does not start with `keyspace: `" in problems and "appears more than once" in problems
    assert "no check of yours proves scenario 'keyspace: TTL'" in problems
    assert "covers 'keyspace: DUMP and RESTORE round trip', which is not one of your scenarios" in problems
    run = "run-lint"
    swarm_dispatch(fake_task_input(items=[item], round=0, runId=run, workdir=work, maxWidth=10))
    out = swarm_item_release(fake_task_input(
        item=item, round=0, runId=run, workdir=work, rung=1, reviewRung=0,
        work={"status": "success", "structured": {"summary": "s", "done": True, "files": ["design/keyspace.md"], **good}},
        review={"status": "success", "structured": {"accepted": True, "notes": "fine", "fixed": []}})).output_data
    assert out["accepted"] is False  # the review accepted it; the harness did not
    assert out["again"] is True and "your spec is not ready" in out["next"]["brief"]


def test_a_tla_team_gets_its_own_model_architect_and_no_split_part_writes_it():
    items = team.design_items({"team": True, "parts": [{"id": "core", "title": "C", "brief": "b", "owns": "x"},
                                                       {"id": "spec", "title": "S", "brief": "b", "owns": "y"}]},
                              "auto", spec_kind="tla")
    ids = [x["id"] for x in items]
    assert ids == ["design-core", "design-spec"] and team.is_spec_item(items[-1])
    assert items[-1]["owns"] == [".cc/spec"] and items[-1]["rung"] == team.DESIGNER_RUNG + 1
    assert "IS YOUR SUBSYSTEM" in team.spec_task(items[-1]) and "own architect" in team.spec_task(items[0])


def test_a_design_item_reporting_its_own_file_by_full_path_is_not_a_stray(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    assert team.outside_owns(GOOD[0], [str(work / "design" / "storage.md")], str(work)) == []
    assert team.outside_owns(GOOD[0], [str(work / ".cc" / "design.md")], str(work)) == [".cc/design.md"]


def test_a_new_compiled_project_needs_exactly_one_core_item(tmp_path):
    from common import stacks
    work = str(tmp_path / "clone")
    os.makedirs(work)
    assert stacks.needs_core(work, ["go", "web"]) == ["go"]
    items = [_it("server"), _it("lists")]
    assert "no item is marked `core: true`" in team.core_problems(items, ["go"])[0]
    assert team.core_problems([{**items[0], "core": True}, items[1]], ["go"]) == []
    assert "mark exactly one" in team.core_problems([{**x, "core": True} for x in items], ["go"])[0]
    _write(work, "go.mod", "module x\n")  # a continuation: the module is there already
    assert stacks.needs_core(work, ["go"]) == [] and team.core_problems(items, []) == []
    assert stacks.needs_core(work, ["python"]) == []


def test_tests_the_person_asked_for_are_an_item_and_a_check():
    """Run 569c30f2 was asked to "include tests" and delivered none of the project's own: the swarm's checks live
    in .cc/ and stay out of a pull request. A plan that says the person wants tests must have an item of kind
    `tests` and a check marked `projectTests` that runs them; a plan that does not want them is unchanged."""
    code = {"id": "cli", "title": "CLI", "brief": "b", "kind": "cli", "rung": 0, "dependsOn": []}
    tests = {"id": "tests", "title": "Tests", "brief": "b", "kind": "tests", "rung": 0, "dependsOn": []}
    check = {"id": "unit", "file": ".cc/checks/unit.sh", "command": "sh .cc/checks/unit.sh", "scenario": "s",
             "covers": [], "projectTests": True}
    want = {"wanted": True, "where": "tests/", "command": "python3 -m unittest discover tests", "why": "asked"}
    assert team.tests_problems({"projectTests": {"wanted": False}, "items": [code], "checks": []}) == []
    assert team.tests_problems({"items": [code], "checks": []}) == []
    assert team.tests_problems({"projectTests": want, "items": [code, tests], "checks": [check]}) == []
    missing = team.tests_problems({"projectTests": want, "items": [code], "checks": []})
    assert len(missing) == 2 and "kind `tests`" in missing[0] and "projectTests: true" in missing[1]
    vague = team.tests_problems({"projectTests": {"wanted": True, "where": "", "command": "", "why": ""},
                                 "items": [code, tests], "checks": [check]})
    assert len(vague) == 1 and "`where`" in vague[0]


def test_the_design_teams_plan_carries_the_tests_the_person_asked_for():
    from swarm.tasks import assemble_plan
    want = {"wanted": True, "where": "tests/", "command": "pytest", "why": "asked"}
    plan = assemble_plan([], {"items": [], "checks": [], "projectTests": want})
    assert plan["projectTests"] == want


def test_a_new_mobile_app_is_flutter_unless_the_preference_says_native_and_an_existing_app_keeps_its_stack(monkeypatch):
    """Smart-alarm's product team handed over separate Kotlin and Swift apps (run 17091962): everything twice."""
    from common import stacks
    monkeypatch.delenv("MOBILE_FRAMEWORK", raising=False)
    assert stacks.mobile_framework() == "flutter"
    new = stacks.guide([])
    assert "ONE Flutter app" in new and "MOBILE_FRAMEWORK=flutter" in new
    assert "keep it native" in stacks.guide(["android", "ios"])  # an existing native app is not rewritten
    monkeypatch.setenv("MOBILE_FRAMEWORK", "Native")
    native = stacks.guide([])
    assert "Kotlin with Jetpack Compose" in native and "MOBILE_FRAMEWORK=native" in native
    assert "keep it Flutter" in stacks.guide(["flutter"])
    monkeypatch.setenv("MOBILE_FRAMEWORK", "react")  # not a choice: the default
    assert stacks.mobile_framework() == "flutter"


def test_a_mobile_app_targets_one_platform_unless_both_are_chosen(monkeypatch):
    """Not both by default: every platform doubles the builds and the device checks."""
    from common import stacks
    monkeypatch.delenv("MOBILE_PLATFORM", raising=False)
    assert stacks.mobile_platform() == "ios" and "PLATFORM: iOS only" in stacks.guide([])
    assert "PLATFORM: Android only" in stacks.guide([], "android")      # the run's choice
    assert "both iOS and Android" in stacks.guide([], "Both")
    monkeypatch.setenv("MOBILE_PLATFORM", "android")
    assert stacks.mobile_platform() == "android" and stacks.mobile_platform("") == "android"  # the setting
    assert stacks.mobile_platform("ios") == "ios"                                              # the run wins
    monkeypatch.setenv("MOBILE_PLATFORM", "windows")
    assert stacks.mobile_platform() == "ios"


def test_planning_keeps_check_scenarios_the_lead_wrote_in_a_subprojects_cc_folder(tmp_path):
    """Run 12256530's planning gate put back nine scenarios its lead wrote in `blockweald-game/.cc/scenarios/`, and a
    second round wrote them again. A lockfile the lead's commands rewrote is still put back."""
    from common import git
    from swarm import team
    work = str(tmp_path)
    git.ensure_ready(work)
    for rel in ("game/.cc/scenarios/blocks.ts", ".cc/checks/blocks.sh", "design/architecture.md", "game/yarn.lock",
                "game/src/main.ts", ".cc-cache/x"):
        os.makedirs(os.path.dirname(os.path.join(work, rel)), exist_ok=True)
        open(os.path.join(work, rel), "w").write("x\n")
    assert team.non_planning_changes(work) == ["game/src/main.ts", "game/yarn.lock"]


def test_an_authorized_manifest_repair_keeps_its_new_launcher_but_cannot_rewrite_existing_assertions(tmp_path):
    work = str(tmp_path)
    _write(work, ".cc/checks/a.mjs", "assertion")
    _write(work, ".cc/checks.json", "[]")
    team.snapshot(work, 6)
    _write(work, ".cc/checks/a.mjs", "weakened")
    _write(work, ".cc/checks/start.sh", "start")
    _write(work, ".cc/checks/other.sh", "unrelated")
    _write(work, ".cc/checks.json", json.dumps([{"id": "a", "command": "sh .cc/checks/start.sh node .cc/checks/a.mjs"}]))
    team.restore(work, 6, [".cc/checks.json"])
    assert (tmp_path / ".cc/checks/a.mjs").read_text() == "assertion"
    assert (tmp_path / ".cc/checks/start.sh").read_text() == "start"
    assert not (tmp_path / ".cc/checks/other.sh").exists()

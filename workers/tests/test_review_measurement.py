"""What is tested again after a round of fixes and after the lead's review, and which of the lead's items are built.

Run 818d5085 (2026-12-03): its rounds 2 and 3 were fixes whose items had other kinds (`stdlib`, `tooling`, `defect`),
so both were measured as if they had built something, and the measurement after each lead review ran everything again:
174 check runs in four measurements where 47 had failed, were new or had changed. Its round 2 decision also dropped
the lead's item for two failing unit tests no check ran, because the two checks the item named were green.
"""
import json
import os

from common import measure_plan
from swarm import measure as m
from swarm import tasks as st


def _row(cid, code=0, on="t1", **more):
    return {"id": cid, "command": f".cc/checks/{cid}.sh", "exitCode": code, "ranOn": on, **more}


def _plan(rows, *, moved, incremental=False, after_review=True):
    checks = [{"id": r["id"], "command": r["command"]} for r in rows]
    measured = {"tree": "t1", "results": rows}
    decided = measure_plan.plan(checks, tree="t2", incremental=incremental, previous=measured, last=measured,
                                moved=moved, after_review=after_review)["decisions"]
    return {cid: d["action"] for cid, d in decided.items()}, decided


def test_the_measurement_after_the_leads_review_carries_what_the_round_ran_to_a_pass():
    rows = [_row("passed"), _row("failed", 1)]
    actions, _ = _plan(rows, moved=["internal/doc/doc.go"])
    assert actions == {"passed": measure_plan.CARRY, "failed": measure_plan.RUN}
    # Without the review it is a whole measurement: the pass on the earlier tree runs again (after what is in doubt).
    whole, decided = _plan(rows, moved=["internal/doc/doc.go"], after_review=False)
    assert whole == {"passed": measure_plan.RUN, "failed": measure_plan.RUN} and decided["passed"].get("later")


def test_after_the_review_a_check_the_round_carried_without_running_still_runs_once_the_reds_pass():
    """Rule 6 left it carried in the round's measurement because a check in doubt failed: it has not run since the
    round built, so the review's measurement does not carry it again."""
    rows = [_row("ran"), _row("unrun", on="t0", carried=True), _row("failed", 1)]
    actions, decided = _plan(rows, moved=["internal/doc/doc.go"])
    assert actions == {"ran": measure_plan.CARRY, "unrun": measure_plan.RUN, "failed": measure_plan.RUN}
    assert decided["unrun"].get("later") and not decided["failed"].get("later")


def test_after_the_review_a_check_whose_own_script_the_lead_changed_runs():
    rows = [_row("passed"), _row("edited")]
    actions, _ = _plan(rows, moved=[".cc/checks/edited.sh", "examples/control_flow.ql"])
    assert actions == {"passed": measure_plan.CARRY, "edited": measure_plan.RUN}


def _round(monkeypatch, items, reports):
    facts = {st.ROUND_KIND: [{"round": 2, "items": items}], st.REPORT_KIND: reports}
    monkeypatch.setattr(st, "_round_facts", lambda run, rnd, kind: facts.get(kind, []) if rnd == 2 else [])


def test_a_round_whose_items_name_the_checks_they_fix_is_a_round_of_fixes_whatever_their_kind(monkeypatch):
    _round(monkeypatch,
           [{"id": "stdlib-testdata-fix", "kind": "stdlib", "fixes": ["stdlib-unit"]},
            {"id": "fix-unit-tests-green", "kind": "defect", "fixes": ["v1"]}],
           [{"item": "stdlib-testdata-fix", "kind": "stdlib"}, {"item": "fix-unit-tests-green", "kind": "defect"}])
    assert m.round_built("run", 2) is False


def test_a_round_with_one_item_that_names_no_check_built_something(monkeypatch):
    _round(monkeypatch,
           [{"id": "stdlib-testdata-fix", "kind": "stdlib", "fixes": ["stdlib-unit"]},
            {"id": "stats-command", "kind": "tooling", "fixes": []}],
           [{"item": "stdlib-testdata-fix", "kind": "stdlib"}, {"item": "stats-command", "kind": "tooling"}])
    assert m.round_built("run", 2) is True


def test_the_gates_defect_item_is_a_fix_even_when_the_round_fact_is_gone(monkeypatch):
    _round(monkeypatch, [], [{"item": "fix-unit-tests-green", "kind": "defect"}])
    assert m.round_built("run", 2) is False


def _measured(tmp_path, rows):
    work = str(tmp_path)
    os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
    with open(os.path.join(work, measure_plan.LAST_MEASUREMENT), "w", encoding="utf-8") as fh:
        json.dump({"tree": "t2", "results": rows}, fh)
    return work


def test_an_item_whose_checks_were_green_when_the_lead_reviewed_is_kept(tmp_path):
    """The lead found two failing unit tests no check ran and named the two nearest checks, both green before and
    after its review: the item is work, not a red the review settled."""
    work = _measured(tmp_path, [_row("compiler-unit", on="t2"), _row("vm-unit", on="t2"), _row("stdlib-json", on="t2")])
    items = [{"id": "compiler-unit-fix", "fixes": ["compiler-unit", "vm-unit"]}]
    kept = st._after_remeasure("", work, items, [], ["stdlib-json"])
    assert [i["id"] for i in kept] == ["compiler-unit-fix"]


def test_an_item_for_a_check_the_leads_own_fix_turned_green_is_not_built(tmp_path):
    work = _measured(tmp_path, [_row("stdlib-json", on="t2"), _row("vm-unit", on="t2")])
    items = [{"id": "fix-json", "fixes": ["stdlib-json"]}, {"id": "fix-both", "fixes": ["stdlib-json", "vm-unit"]}]
    assert st._after_remeasure("", work, items, [], ["stdlib-json"]) == []


def test_with_no_record_of_what_was_red_at_the_review_every_item_is_kept(tmp_path):
    """A run started before the round's decision was given the reviewed reds: nothing is known to have turned green."""
    work = _measured(tmp_path, [_row("stdlib-json", on="t2")])
    items = [{"id": "fix-json", "fixes": ["stdlib-json"]}]
    assert [i["id"] for i in st._after_remeasure("", work, items, [], None)] == ["fix-json"]


def test_the_measurement_reports_its_red_ids_and_the_rounds_decision_is_given_them():
    """Producer to consumer: `measure_finish` returns `reds`, the `measure` workflow outputs it, and `swarm`'s decide
    step reads the first measurement's. A field a step returns but its workflow does not output reaches nobody."""
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "workflows")
    with open(os.path.join(root, "measure.json"), encoding="utf-8") as fh:
        assert json.load(fh)["outputParameters"]["reds"] == "${finish.output.reds}"
    with open(os.path.join(root, "swarm.json"), encoding="utf-8") as fh:
        text = fh.read()
    assert '"reviewedReds": "${measure.output.reds}"' in text


# ─────────────────────────────── a fix's own checks, before its review ───────────────────────────────
# Run 9ba7a2cf handed out repairs for the same three checks for nine rounds and $276: each was accepted by a review
# that could not run the check, and found red a round later (the person's decision, 2026-12-03).
def _fix_repo(tmp_path):
    """A clone with two counting checks (each run appends a letter to a file outside the tree), one that fails, one
    QA-named check, and the check adopted for verification finding v1."""
    from common import git
    repo = str(tmp_path / "clone")
    git.ensure_ready(repo)
    os.makedirs(os.path.join(repo, ".cc", "checks"), exist_ok=True)
    runs = tmp_path / "runs.txt"
    for name, letter, code in (("store", "s", 0), ("api", "a", 0), ("broken", "b", 3), ("verify-v1-extern-fn", "v", 0)):
        with open(os.path.join(repo, ".cc", "checks", f"{name}.cjs"), "w", encoding="utf-8") as fh:
            fh.write(f"require('node:fs').appendFileSync({str(runs)!r}, {letter!r}); "
                     f"console.log('{name}: expected 4 functions, got 2'); process.exit({code})\n")
    with open(os.path.join(repo, ".cc", "checks.json"), "w", encoding="utf-8") as fh:
        json.dump([{"id": "store", "command": "node --test .cc/checks/store.cjs", "level": "unit"},
                   {"id": "api", "command": "node --test .cc/checks/api.cjs", "level": "unit"},
                   {"id": "broken", "command": "node --test .cc/checks/broken.cjs", "level": "unit"},
                   {"id": "journey-j1-sign-in", "command": "node --test .cc/checks/store.cjs", "level": "integration"},
                   {"id": "verify-v1-extern-fn", "command": "node --test .cc/checks/verify-v1-extern-fn.cjs", "level": "unit"}], fh)
    return repo, runs


def _run_own(repo, item, rnd=2):
    from conftest import measure_fork
    own = m.own_check_tasks(repo, item, rnd)
    return own, measure_fork(m, repo, f"item-{item['id']}-r{rnd}", own["tasks"], own["inputs"])


def test_a_fixs_own_checks_are_the_checks_it_names_that_a_build_runs(tmp_path):
    repo, _runs = _fix_repo(tmp_path)
    own = m.own_check_tasks(repo, {"id": "fix-store", "kind": "stdlib", "fixes": ["store", "journey-j1-sign-in"]}, 2)
    assert own["ids"] == ["store"]   # a journey is QA's
    assert [(t["name"], t["type"], t["optional"]) for t in own["tasks"]] == [("check_run", "SIMPLE", True)]
    (given,) = own["inputs"].values()
    assert given["group"]["own"] is True and given["workdir"] == repo
    # A verification finding names the check adopted for it.
    assert m.own_check_tasks(repo, {"id": "fix-v1", "kind": "defect", "fixes": ["v1"]}, 3)["ids"] == ["verify-v1-extern-fn"]
    # An item that names no check, and a design round's item, fork nothing.
    assert m.own_check_tasks(repo, {"id": "page", "kind": "ui"}, 2) == m.OWN_NONE
    assert st._own_check_tasks(repo, {"id": "fix-store", "fixes": ["store"]}, 0) == m.OWN_NONE


def test_a_fix_whose_check_is_still_red_goes_back_with_its_output_and_is_not_reviewed(tmp_path, fake_task_input, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    repo, runs = _fix_repo(tmp_path)
    item = {"id": "fix-broken", "kind": "fix", "fixes": ["broken", "store"], "brief": "make it pass"}
    _own, joined = _run_own(repo, item)
    assert sorted(runs.read_text()) == ["b", "s"]
    done = {"structured": {"done": True, "summary": "fixed it", "files": []}, "status": "success"}
    why = st._harness_rejection(item, done["structured"], done, repo, m.own_results(joined))
    assert why.startswith("not accepted by the harness: the check this item fixes is still red")
    assert "broken (`node --test .cc/checks/broken.cjs`) exit 1" in why and "expected 4 functions, got 2" in why
    out = st.swarm_item_reviewing(fake_task_input(runId="", itemId="fix-broken", round=2, work=done, item=item,
                                                  workdir=repo, ownChecks=joined)).output_data
    assert out["review"] == "skip"
    assert sorted((x["id"], x["exitCode"]) for x in out["ownChecks"]) == [("broken", 1), ("store", 0)]


def test_a_fix_whose_checks_pass_is_the_leads_to_review_and_its_rework_reviewer_is_told(tmp_path, fake_task_input):
    repo, _runs = _fix_repo(tmp_path)
    item = {"id": "fix-store", "kind": "fix", "fixes": ["store"]}
    _own, joined = _run_own(repo, item)
    done = {"structured": {"done": True, "summary": "fixed it", "files": []}, "status": "success"}
    out = st.swarm_item_reviewing(fake_task_input(runId="", itemId="fix-store", round=2, work=done, item=item,
                                                  workdir=repo, ownChecks=joined)).output_data
    assert out["review"] == "skip" and "`store` passed" in out["checksRan"]
    # Its second attempt has a reviewer, told what the harness ran; one with no check of its own is told nothing.
    again = st.swarm_item_reviewing(fake_task_input(runId="", itemId="fix-store", round=2, work=done,
                                                    item={**item, "attempt": 2}, workdir=repo, ownChecks=joined)).output_data
    assert again["review"] == "run" and "`store` passed" in again["checksRan"]
    plain = st.swarm_item_reviewing(fake_task_input(runId="", itemId="page", round=2, work=done,
                                                    item={"id": "page", "attempt": 2}, workdir=repo, ownChecks={})).output_data
    assert plain["review"] == "run" and plain["checksRan"] == ""


def test_a_check_the_harness_could_not_run_or_stopped_rejects_no_fix():
    stalled = {"id": "a", "command": "x", "exitCode": -9, "stalled": True}
    unrunnable = {"id": "b", "command": "y", "exitCode": None}
    assert not m.own_red(stalled) and not m.own_red(unrunnable) and m.own_red({"id": "c", "command": "z", "exitCode": 1})
    assert st._own_reds([stalled, unrunnable]) == ""


def test_a_fixs_own_check_runs_once_and_the_rounds_measurement_keeps_its_pass(run_measure, tmp_path):
    """The pass is recorded for the tree the check ran on, named without a commit; the round's measurement commits
    that same tree and keeps it, so the check runs at the item and not again at the round's end."""
    from common import git
    repo, runs = _fix_repo(tmp_path)
    with open(os.path.join(repo, ".cc", "checks.json"), "w", encoding="utf-8") as fh:   # a round with one check
        json.dump([{"id": "store", "command": "node --test .cc/checks/store.cjs", "level": "unit"}], fh)
    first = run_measure(workdir=repo, label="swarm round 1")
    assert first["allGreen"] and runs.read_text() == "s"
    with open(os.path.join(repo, "app.txt"), "w", encoding="utf-8") as fh:   # round 2: the fix's change
        fh.write("fixed\n")
    before = git.git(repo, "rev-parse", "HEAD").stdout
    _own, joined = _run_own(repo, {"id": "fix-store", "kind": "fix", "fixes": ["store"]})
    assert runs.read_text() == "ss" and [r["exitCode"] for r in m.own_results(joined)] == [0]
    assert git.git(repo, "rev-parse", "HEAD").stdout == before          # nothing was committed for it
    assert git.git(repo, "diff", "--cached", "--name-only").stdout.strip() == ""   # nor staged
    second = run_measure(workdir=repo, label="swarm round 2", previous=first)
    assert second["allGreen"] and runs.read_text() == "ss"              # kept: it ran on this very tree
    (row,) = [r for r in second["results"] if r["id"] == "store"]
    assert row["ranOn"] == second["tree"] and str(row.get("note") or "").startswith("passed on this same tree")


def test_the_time_of_the_last_measurement_is_kept_when_an_items_check_records_a_pass(tmp_path, monkeypatch):
    """A permission granted after the last measurement makes its failures run again (rule 3b). The grant was compared
    with the file's own time, which a pass recorded between two measurements moves."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb
    work = str(tmp_path)
    st._remember_measurement(work, "t1", [_row("a", 1)])
    at = measure_plan.last_measurement(work)["at"]
    bb.post_fact("run-g", "human:approver", "permission_decision", {"id": "p1", "kind": "network", "decision": "grant"})
    measure_plan.checkpoint(work, "t1", _row("b"))                       # an item's own check passes, after the grant
    assert measure_plan.last_measurement(work)["at"] == at
    assert st._granted_since("run-g", work) is True


def test_the_items_loop_runs_its_own_checks_between_the_build_and_the_review():
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "workflows")
    with open(os.path.join(root, "swarm_item.json"), encoding="utf-8") as fh:
        loop = next(t for t in json.load(fh)["tasks"] if t["taskReferenceName"] == "attempts")
    order = [t["taskReferenceName"] for t in loop["loopOver"]]
    assert order[order.index("attempt"):order.index("review_switch")] == ["attempt", "own_checks", "own_checks_join", "reviewing"]
    by = {t["taskReferenceName"]: t for t in loop["loopOver"]}
    assert by["own_checks"]["type"] == "FORK_JOIN_DYNAMIC" and by["own_checks_join"]["joinMode"] == "SYNC"
    assert by["own_checks"]["inputParameters"] == {"dynamicTasks": "${attempt.output.result.ownChecks.tasks}",
                                                   "dynamicTasksInput": "${attempt.output.result.ownChecks.inputs}"}
    # An attempt whose prep names no check of its own (a build that ran before this step existed) forks nothing.
    assert "{tasks: [], inputs: {}}" in by["attempt"]["inputParameters"]["expression"]
    assert by["reviewing"]["inputParameters"]["ownChecks"] == by["release"]["inputParameters"]["ownChecks"] == "${own_checks_join.output}"
    review = next(t for t in by["review_switch"]["defaultCase"] if t["taskReferenceName"] == "review")
    assert review["inputParameters"]["promptContext"]["checksRan"] == "${reviewing.output.checksRan}"
    with open(os.path.join(root, "..", "defaults", "prompts", "swarm_review_item.md"), encoding="utf-8") as fh:
        assert "{{checksRan}}" in fh.read()


# ─────────────────────────────── what a round's budget reserves ───────────────────────────────
def test_a_reviewer_is_reserved_a_reviews_floor_not_its_implementers(tmp_path, monkeypatch):
    """Run 7661327d's round 1 reserved each reviewer its implementer's floor: about $47 for 15 items that spent
    $18.66, and console-migrate and console-gitlab were left out for budget with $28 of its $60 unspent (2026-12-04)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, budget_gate
    assert st._review_floor("run-r") == st.REVIEW_FLOOR_USD == 1.0          # no review has run yet
    for n, usd in enumerate((0.4, 0.5, 0.9)):
        bb.post_fact("run-r", f"review:item-{n}", budget_gate.SPEND_KIND, {"usd": usd})
    bb.post_fact("run-r", "agent:item-0", budget_gate.SPEND_KIND, {"usd": 9.0})   # an implementer's cost is not a review's
    assert st._review_floor("run-r") == 1.0                                 # 2 x the median $0.50
    bb.post_fact("run-r", "review:item-3", budget_gate.SPEND_KIND, {"usd": 1.2})
    bb.post_fact("run-r", "review:item-4", budget_gate.SPEND_KIND, {"usd": 1.4})
    assert st._review_floor("run-r") == 1.8                                 # 2 x the median $0.90
    # The round: $10.40 of room, items on rung 1 ($1.60 an implementer, $1.00 a review): four start, at $2.60 each.
    # Reserving each reviewer the implementer's $1.60 started three.
    monkeypatch.setattr(st, "_room", lambda run, rnd, ceiling: 10.4)
    monkeypatch.setattr(st, "_session_floor", lambda run, it: 1.6)
    monkeypatch.setattr(st, "_review_floor", lambda run: 1.0)
    start, wait, room = st._affordable("run-r", 1, 60, [{"id": f"i{n}"} for n in range(5)])
    assert [x["id"] for x in start] == ["i0", "i1", "i2", "i3"] and [x["id"] for x in wait] == ["i4"] and abs(room) < 1e-9


def test_an_item_left_out_for_budget_says_so_on_the_rounds_graph():
    from common import round_graph
    facts = [{"kind": "swarm_round", "ts": 1, "data": {"round": 1, "compiled": True, "startedAt": 1,
              "items": [{"id": "foundation"}, {"id": "migrate"}], "deps": {"migrate": ["foundation"]},
              "waitingForBudget": ["migrate"]}}]
    (r,) = round_graph.rounds(facts, {"foundation": {"state": "done"}, "migrate": {"state": "backlog"}}, now=10)
    assert {i["id"]: i["waitsForBudget"] for i in r["items"]} == {"foundation": False, "migrate": True}


def test_the_check_runs_the_command_repaired_after_prep_and_never_the_old_one(tmp_path):
    repo, runs = _fix_repo(tmp_path)
    item = {"id": "repair", "fixes": ["broken"], "kind": "fix"}
    given, = m.own_check_tasks(repo, item, 6)["inputs"].values()
    path = tmp_path / "clone/.cc/checks.json"
    check = {"id": "broken", "level": "unit", "command": "node .cc/checks/store.cjs"}
    path.write_text(json.dumps([check]))
    result, = m.run_group(**{k: given[k] for k in ("group", "measurement")}, work=repo)
    assert result["command"] == check["command"] and runs.read_text() == "s"
    assert not st._harness_rejection(item, {"done": True}, {}, repo, [result])
    path.write_text("[]")
    missing, = m.run_group(repo, given["measurement"], given["group"])
    assert missing["exitCode"] != 0 and runs.read_text() == "s"

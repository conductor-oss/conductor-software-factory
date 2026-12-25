import os
import json

import os
import pytest

from common import blackboard, git
from swarm import fix_targets, measure, spec, tasks


@pytest.mark.parametrize("command", [
    "./gradlew :example-project-archive-persistence:test --tests org.example.AzureBlobTokenFetchTest.parallelReads",
    "python3 -m pytest tests/test_prices.py::TestPrice::test_discount",
    "go test ./prices -run ^TestDiscount$",
    "./mvnw -pl api -Dtest=PriceTest#discount test",
    "vitest run tests/price.test.ts",
    "node --test test/price.test.mjs",
    ".cc-cache/bin/qa-run --tree -- node .cc/qa/tests/prices/discount.mjs",
])
def test_repairs_accept_a_concrete_test_selector(command):
    assert fix_targets.valid(command)


@pytest.mark.parametrize("command", [
    "bash .cc/checks/ci_unit_tests.sh", "./gradlew build", "./gradlew test --tests *",
    "./gradlew :api:test --tests foo.Bar.test build", "go test ./...", "python3 -m pytest",
    "pytest tests", "node --test", "npm test", "node --test -r.evil.js", "node --test ../outside.cjs",
    ".cc-cache/bin/qa-run --tree -- node .cc/qa/tests/prices/../all.mjs",
    "node --test ok.test.cjs && npm test", "go test ./... -run ^TestDiscount$",
])
def test_repairs_refuse_unscoped_commands_and_extra_tasks(command):
    assert not fix_targets.valid(command)


def test_a_lead_may_declare_one_of_its_own_check_scripts_as_a_fix_command_and_a_bare_script_stays_refused():
    """Run 52283ea1 (2026-12-08): the lead's check `review-report-present` was a script, red once for a real reason;
    every round after reported "Test target unresolved" without running it, though the lead set fixCommand to the
    script, so `red-review` was handed out each round. A script the lead declares in fixCommand is its target now."""
    script = "bash .cc/checks/review_report_present.sh"
    declared = fix_targets.selected({"id": "review-report-present", "command": script, "fixCommand": script})
    assert declared["command"] == script and declared["fixTarget"] is True
    assert fix_targets.selected({"id": "ci", "command": script})["command"] == fix_targets.UNRESOLVED
    for fix in ("bash .cc/checks/a.sh && npm test", "bash scripts/ci.sh", "bash .cc/checks/sub/a.sh",
                "bash .cc/checks/a.sh --all", "./gradlew build", "node .cc/checks/a.js", "python .cc/checks/a.mjs",
                "bash .cc/checks/a.py", "node .cc/checks/a.sh"):
        assert fix_targets.selected({"id": "x", "command": script, "fixCommand": fix})["command"] == fix_targets.UNRESOLVED, fix
    for fix in ("sh .cc/checks/a.sh", "python3 .cc/checks/a.py", "node .cc/checks/a.mjs", "node .cc/checks/a.cjs"):
        assert fix_targets.target({"id": "x", "fixCommand": fix}) == fix


@pytest.mark.parametrize("fix", [["bash", ".cc/checks/a.sh"], {"command": "bash .cc/checks/a.sh"}, 7, ""])
def test_a_fix_command_that_is_not_a_command_leaves_a_bare_script_unresolved(fix):
    script = "bash .cc/checks/a.sh"
    assert fix_targets.target({"id": "a", "command": script, "fixCommand": fix}) is None
    assert fix_targets.selected({"id": "a", "command": script, "fixCommand": fix})["command"] == fix_targets.UNRESOLVED


def test_a_measurement_runs_a_script_only_when_the_check_it_carries_declares_it(tmp_path, monkeypatch):
    """The measurement asks fix_targets.runnable of the check it is about to run, the same rule the plan gate asked:
    the check's own fixCommand is the declaration, and a check without one does not run its script."""
    from common import check_execution
    ran = []
    result = check_execution.CommandResult(["bash"], 0, "PASS", "", 0.1)
    monkeypatch.setattr(check_execution, "execute", lambda cmd, *a, **k: ran.append(cmd) or result)
    script = "bash .cc/checks/review_report_present.sh"
    record = measure.run_one(str(tmp_path), "", {}, fix_targets.selected(
        {"id": "review-report-present", "command": script, "fixCommand": script}), alone=True)
    assert record["exitCode"] == 0 and len(ran) == 1
    for undeclared in ({"id": "ci", "command": script, "fixTarget": True},
                       {"id": "ci", "command": script, "fixTarget": True, "fixCommand": "./gradlew build"},
                       {"id": "ci", "command": "./gradlew build", "fixTarget": True, "fixCommand": script}):
        assert measure.run_one(str(tmp_path), "", {}, undeclared, alone=True)["exitCode"] == 2, undeclared
    assert len(ran) == 1


def test_the_plan_gate_accepts_a_repair_whose_check_declares_its_own_script_and_refuses_a_bare_one(
        tmp_path, fake_task_input):
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    script = "bash .cc/checks/review_report_present.sh"

    def gate(check):
        plan = {"items": [{"id": "red-review", "title": "t", "brief": "b", "kind": "fix", "rung": 0, "dependsOn": [],
                           "fixes": ["review-report-present"]}],
                "checks": [check], "retireChecks": [], "spec": {"kind": "none", "why": "small"},
                "design": {"docs": [], "why": "none"}, "verification": {"focuses": [], "why": "small"}}
        return tasks.swarm_formal(fake_task_input(workdir=work, plan={"structured": plan}, specs="none",
                                                  design="none", existingSpec="", architects="auto")).output_data

    check = {"id": "review-report-present", "level": "unit", "file": ".cc/checks/review_report_present.sh",
             "command": script, "scenario": "the review report exists"}
    # A build's fix runs its check as itself: nothing to declare (run 71bc8a9e, 2026-12-21).
    assert "Test target unresolved" not in gate(check)["feedback"]
    marker = os.path.join(work, fix_targets.REPAIR_MARKER)
    os.makedirs(os.path.dirname(marker), exist_ok=True)
    open(marker, "w").close()
    refused = gate(check)
    assert "Test target unresolved for review-report-present" in refused["feedback"]
    accepted = gate({**check, "fixCommand": script})
    assert "Test target unresolved" not in accepted["feedback"], accepted["feedback"]


def test_fix_target_survives_planning_and_old_broad_checks_never_spawn(tmp_path, monkeypatch):
    """A repair run (12b244ea): a check that is a whole CI job never runs as a repair's proof."""
    repo = str(tmp_path)
    cfg = tmp_path / ".cc/checks.json"
    cfg.parent.mkdir()
    (tmp_path / fix_targets.REPAIR_MARKER).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / fix_targets.REPAIR_MARKER).write_text("Targeted local verification\n")
    check = {"id": "ci", "level": "unit", "command": "bash .cc/checks/ci_unit_tests.sh"}
    targeted = {**check, "fixCommand": "./gradlew :api:test --tests pkg.ArchiveTest.parallelReads"}
    assert spec.merge_checks([check], {"checks": [targeted]})[0]["fixCommand"] == targeted["fixCommand"]
    cfg.write_text(json.dumps([check]))
    monkeypatch.setattr(git, "working_tree", lambda _: "tree")
    from common import check_execution
    monkeypatch.setattr(check_execution, "execute", lambda *a, **k: pytest.fail("spawned an unresolved repair"))
    group = {"own": True, "checks": [{"n": 1, **check}]}
    result, = measure.run_group(repo, "item-prior", group)
    assert "Test target unresolved" in result["output"]
    assert tasks._own_reds([result])
    assert fix_targets.for_items(repo, [{"kind": "fix", "fixes": ["missing"]}])[0]["command"] == fix_targets.UNRESOLVED


def test_targeted_scope_follows_dispatched_items_and_preserves_whole_feature_rounds(tmp_path):
    cfg = tmp_path / ".cc/checks.json"
    cfg.parent.mkdir()
    cmd = "node --test tests/price.test.cjs"
    cfg.write_text(json.dumps([{"id": "ci", "command": "npm test", "fixCommand": cmd}]))
    item = {"id": "repair-price", "kind": "pricing", "fixes": ["ci"]}
    blackboard.post_fact("scope", "harness", tasks.ROUND_KIND, {"compiled": True, "round": 1, "items": [item]})
    assert [c["command"] for c in fix_targets.round_targets("scope", str(tmp_path))] == [cmd]
    blackboard.post_fact("scope", "harness", tasks.ROUND_KIND, {"compiled": True, "round": 2, "items": [item, {"id": "feature"}]})
    assert fix_targets.round_targets("scope", str(tmp_path)) is None


def test_explicit_repair_with_no_board_or_selector_is_unresolved(tmp_path):
    marker = tmp_path / fix_targets.REPAIR_MARKER
    marker.parent.mkdir()
    marker.touch()
    assert fix_targets.round_targets("", str(tmp_path))[0]["command"] == fix_targets.UNRESOLVED
    item = {"id": "item", "kind": "repair", "fixes": ["ci"]}
    assert "no passing result" in tasks._harness_rejection(item, {"done": True}, {}, str(tmp_path), [])


def test_a_go_selector_matching_zero_tests_cannot_certify_the_fix(tmp_path, monkeypatch):
    from common import check_execution
    cmd = "go test ./prices -run ^TestRenamed$"
    result = check_execution.CommandResult(cmd.split(), 0, "ok prices [no tests to run]", "", 0.1)
    monkeypatch.setattr(check_execution, "execute", lambda *args, **kwargs: result)
    record = measure.run_one(str(tmp_path), "", {}, fix_targets.selected({"id": "go", "command": cmd}), alone=True)
    assert record["exitCode"] == 2 and fix_targets.UNRESOLVED in record["output"]


def test_previously_queued_repair_cannot_start_the_shared_build_or_a_formal_suite(tmp_path, monkeypatch):
    work = str(tmp_path)
    run = "queued-fix"
    (tmp_path / fix_targets.REPAIR_MARKER).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / fix_targets.REPAIR_MARKER).write_text("Targeted local verification\n")
    blackboard.post_fact(run, "harness", tasks.ROUND_KIND,
                         {"compiled": True, "items": [{"kind": "repair", "id": "price"}]})
    measure.write_state(work, "old-plan", {"run": run, "first": [{"id": "ci"}]})
    monkeypatch.setattr(tasks, "_shared_build", lambda *a: pytest.fail("started the shared build"))
    monkeypatch.setattr(tasks, "_run_formal", lambda *a: pytest.fail("started the formal suite"))
    assert measure.build(work, "old-plan") == {"built": False}
    result, = measure.run_group(work, "old-plan", {"spec": True})
    assert (result["command"], result["exitCode"]) == (fix_targets.UNRESOLVED, 2)


def test_repair_planning_does_not_launch_the_repositorys_model_checker(tmp_path, monkeypatch):
    monkeypatch.setattr(spec.formal, "prove", lambda *a: pytest.fail("launched a full model check"))
    output = spec.gate(str(tmp_path), {"spec": {"kind": "tla"}}, "auto", "none", "tla", repair=True)
    assert output["ok"] and "skipped" in output["summary"]


def test_verifier_cannot_launch_an_opaque_reproduction_or_mutate_a_whole_suite(tmp_path, monkeypatch):
    from swarm import verify
    marker = tmp_path / fix_targets.REPAIR_MARKER
    marker.parent.mkdir()
    marker.touch()
    monkeypatch.setattr(verify, "reproduce", lambda *a: pytest.fail("unresolved verifier spawned"))
    for command in ("bash .cc/checks/verify-all.sh", "node --test .cc/checks/verify-test.cjs"):
        candidate = {"focus": "checks", "command": command, "check": "whole-suite", "mutation": "diff"}
        filename = command.split()[-1]
        path = tmp_path / "verifier" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("exit 1")
        candidate.update(file=filename, copy=str(tmp_path / "verifier"))
        result = tasks.gate_reproduce(str(tmp_path), "", {"id": "v1", "key": "requirement", "candidates": [candidate]})
        assert result["kind"] == "unresolved"
        assert ("single-test" if command.startswith("bash") else "mutation") in result["entry"]["why"]


def test_review_findings_reach_review_while_registered_and_unknown_test_targets_still_need_proof(tmp_git_repo, run_measure):
    from common import skill_review

    work, run = str(tmp_git_repo), "review-only-round"
    first = skill_review.pass_of(1, [{"skill": "review", "findings": [{"title": "Missing home directory"}]}])
    fid = first["findings"][0]["id"]
    item = {"id": "review-findings", "kind": "fix", "fixes": [fid]}
    blackboard.post_fact(run, "harness", skill_review.PASS_KIND, {"round": 1, "pass": first})
    blackboard.post_fact(run, "harness", tasks.ROUND_KIND, {"round": 2, "compiled": True, "items": [item]})
    assert measure.own_check_tasks(work, item, 2, run) == measure.OWN_NONE
    assert not tasks._harness_rejection(item, {"done": True}, {}, work, [], run)
    result = run_measure(work, run=run)
    assert result["allGreen"] and not result["results"] and "review skill" in result["summary"]
    assert [r["id"] for r in skill_review.fold(run, 2, [], {}, [])] == [fid]
    declined = {"findingRulings": [{"id": fid, "ruling": "decline", "reason": "Proved in review"}]}
    assert not skill_review.fold(run, 2, [], declined, [])
    mixed = {**item, "fixes": [fid, "finding-unknown"]}
    assert measure.own_checks(work, mixed, run) == []          # a build: a name that is no check runs nothing
    marker = tmp_git_repo / fix_targets.REPAIR_MARKER
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("Targeted local verification\n")
    assert [r["id"] for r in measure.own_checks(work, mixed, run)] == ["finding-unknown"]
    marker.unlink()
    cfg = tmp_git_repo / ".cc/checks.json"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(json.dumps([{"id": fid, "command": "node --test home.test.cjs"}]))
    assert measure.own_checks(work, item, run)[0]["command"] == "node --test home.test.cjs"
    assert fid in tasks._harness_rejection(item, {"done": True}, {}, work, [], run)


def test_a_failed_executable_check_named_finding_retains_its_evidence_in_the_handout():
    from common import round_rules
    red = {"id": "finding-regression", "exitCode": 1, "command": "node --test home.test.cjs", "output": "wrong owner"}
    group, = round_rules.hand_out([red], slots=1, handed={})
    item = tasks._group_item(group)
    assert item["fixes"] == [red["id"]] and "wrong owner" in item["brief"]


def test_review_only_round_preserves_a_real_test_failure_through_remeasurement(tmp_git_repo, run_measure):
    from common import skill_review

    run = "review-with-red-check"
    review = skill_review.pass_of(1, [{"skill": "quality", "findings": [{"title": "Misleading message"}]}])
    fid = review["findings"][0]["id"]
    blackboard.post_fact(run, "harness", skill_review.PASS_KIND, {"round": 1, "pass": review})
    blackboard.post_fact(run, "harness", tasks.ROUND_KIND, {"round": 2, "compiled": True, "items": [
        {"id": "review-feedback", "fixes": [fid]}]})
    cfg = tmp_git_repo / ".cc/checks.json"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(json.dumps([{"id": "ordinary", "command": "node --test bad.cjs"}]))
    (tmp_git_repo / "bad.cjs").write_text("throw new Error('expected failure')")
    before = run_measure(str(tmp_git_repo), run=run)
    after = run_measure(str(tmp_git_repo), run=run, stage="remeasure", previous=before)
    for measurement in [before, after]:
        assert not measurement["allGreen"]
        assert [(r["id"], r["exitCode"]) for r in measurement["results"]] == [("ordinary", 1)]


@pytest.mark.parametrize("other_red", [False, True])
def test_retry_of_an_old_round_settles_only_the_recorded_review_finding(tmp_git_repo, fake_task_input, other_red):
    from common import skill_review

    run = "old-round"
    review = skill_review.pass_of(1, [{"skill": "quality", "findings": [{"title": "Missing home directory"}]}])
    fid = review["findings"][0]["id"]
    blackboard.post_fact(run, "harness", skill_review.PASS_KIND, {"round": 1, "pass": review})
    rows = [{**fix_targets.selected({"id": fid}), "exitCode": 2, "output": fix_targets.UNRESOLVED}]
    if other_red:
        rows.append({**fix_targets.selected({"id": "finding-unit"}), "exitCode": 2, "output": "missing test selector"})
    measurement = tmp_git_repo / tasks.LAST_MEASUREMENT
    measurement.parent.mkdir(exist_ok=True)
    measurement.write_text(json.dumps({"results": rows}))
    verdict = {"items": [], "delivered": True, "findingRulings": [{"id": fid, "ruling": "decline", "reason": "proved"}]}
    decision = tasks.swarm_round(fake_task_input(runId=run, workdir=str(tmp_git_repo), round=2, maxRounds=4,
                                                allGreen=False, evaluation={"structured": verdict})).output_data
    assert decision["delivered"] == (not other_red)
    assert [it["fixes"] for it in decision["items"]] == ([["finding-unit"]] if other_red else [])


def test_review_only_round_preserves_the_builds_gate_and_an_explicit_repairs_scope(tmp_git_repo):
    from common import skill_review

    work, run = str(tmp_git_repo), "gate-scope"
    review = skill_review.pass_of(1, [{"skill": "quality", "findings": [{"title": "Home directory"}]}])
    fid = review["findings"][0]["id"]
    blackboard.post_fact(run, "harness", skill_review.PASS_KIND, {"round": 1, "pass": review})
    blackboard.post_fact(run, "harness", tasks.ROUND_KIND, {"round": 2, "compiled": True,
                                                          "items": [{"id": "review-findings", "fixes": [fid]}]})
    assert fix_targets.round_targets(run, work) == []
    assert fix_targets.verification_targets(run, work) is None
    marker = tmp_git_repo / fix_targets.REPAIR_MARKER
    marker.parent.mkdir(exist_ok=True)
    marker.touch()
    assert fix_targets.verification_targets(run, work) == []
    blackboard.post_fact(run, "harness", tasks.ROUND_KIND, {"round": 3, "compiled": True,
                                                          "items": [{"id": "repair", "fixes": ["unknown-test"]}]})
    assert fix_targets.verification_targets(run, work)[0]["command"] == fix_targets.UNRESOLVED


def test_final_verification_keeps_the_explicit_repair_scope_and_uses_declared_targets(tmp_path):
    from swarm import verify
    work = str(tmp_path)
    checks = tmp_path / ".cc/checks.json"
    checks.parent.mkdir()
    checks.write_text(json.dumps([{"id": name, "command": f"bash .cc/checks/{name}.sh",
                                   "fixCommand": f"pytest tests/test_flags.py::test_{name}"}
                                  for name in ("port", "heap")]))
    blackboard.post_fact("jvm", "harness", tasks.ROUND_KIND,
                         {"compiled": True, "items": [{"kind": "fix", "fixes": ["port"]}]})
    assert verify.command_targets(work, "jvm")["heap"]["command"] == "pytest tests/test_flags.py::test_heap"
    marker = tmp_path / fix_targets.REPAIR_MARKER
    marker.parent.mkdir(exist_ok=True)
    marker.touch()
    assert set(verify.command_targets(work, "jvm")) == {"port"}


def test_a_repair_of_a_check_the_harness_computes_is_measured_like_any_round_and_never_unresolved(tmp_path):
    """Todo-app run 4ef60f2b handed out a repair for template-conforms in rounds 2, 3 and 4: as a target it was red
    in 0 s as "Test target unresolved" beside its own pass, which no agent could change (2026-12-19)."""
    import inspect
    import re
    computed = set(re.findall(r'"id": "([\w-]+)",\s*"command": f?"harness:', inspect.getsource(measure)))
    from common import app_templates
    assert computed | {app_templates.CHECK_ID} == set(fix_targets.HARNESS_COMPUTED)   # every one the harness computes
    (tmp_path / fix_targets.REPAIR_MARKER).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / fix_targets.REPAIR_MARKER).write_text("Targeted local verification\n")
    item = {"id": "red-template", "kind": "fix", "fixes": ["template-conforms"]}
    assert fix_targets.for_items(str(tmp_path), [item]) == []
    blackboard.post_fact("harness-red", "harness", tasks.ROUND_KIND, {"compiled": True, "round": 2, "items": [item]})
    assert fix_targets.round_targets("harness-red", str(tmp_path)) is None
    # Beside a check of the project's, only that one is a target.
    both = {**item, "fixes": ["template-conforms", "todo-unit"]}
    blackboard.post_fact("harness-red", "harness", tasks.ROUND_KIND, {"compiled": True, "round": 3, "items": [both]})
    assert [c["id"] for c in fix_targets.round_targets("harness-red", str(tmp_path))] == ["todo-unit"]


def test_a_repair_whose_item_owns_one_test_file_is_proven_by_that_file_alone(tmp_path):
    """Run ac2be4f7: a fix of one vitest file for the template's check (`sh scripts/check.sh`) came with no fixCommand,
    and round 2 measured Test target unresolved. Run on its tree with a failing sentinel beside it, the derived target
    ran TodoList.test.tsx alone (7 tests, 3 s) and not the sentinel (2026-12-19)."""
    import json as _json
    (tmp_path / ".cc").mkdir()
    (tmp_path / ".cc/checks.json").write_text(_json.dumps([{"id": "template-build-test", "command": "sh scripts/check.sh",
                                                            "level": "unit"}]))
    (tmp_path / "package.json").write_text(_json.dumps({"devDependencies": {"vitest": "^3"}}))
    (tmp_path / "src/routes").mkdir(parents=True)
    (tmp_path / "src/routes/TodoList.test.tsx").write_text("")
    item = {"id": "fix-filter-test-order", "owns": ["src/routes/TodoList.test.tsx"], "fixes": ["template-build-test"]}
    (check,) = fix_targets.for_items(str(tmp_path), [item])
    assert check["command"] == "npx --no-install vitest run src/routes/TodoList.test.tsx" and fix_targets.runnable(check)
    # Two test files, or none, is not one target: the repair stays unresolved, and says why and what would do.
    (tmp_path / "src/routes/Other.test.tsx").write_text("")
    both = {**item, "owns": ["src/routes/TodoList.test.tsx", "src/routes/Other.test.tsx"]}
    (whole,) = fix_targets.for_items(str(tmp_path), [both])
    assert whole["command"] == "sh scripts/check.sh" and not whole.get("fixTarget")   # a build: the check as itself
    (tmp_path / fix_targets.REPAIR_MARKER).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / fix_targets.REPAIR_MARKER).write_text("Targeted local verification\n")
    (two,) = fix_targets.for_items(str(tmp_path), [both])
    assert two["command"] == fix_targets.UNRESOLVED
    why = fix_targets.unresolved_reason(str(tmp_path), two)
    assert "`sh scripts/check.sh` is not one test" in why and "npx --no-install vitest run <the failing test file>" in why
    assert "`owns`" in why and "Nothing was run." in why


def test_a_qa_tests_check_is_its_own_target_whatever_fixcommand_the_lead_adds():
    """Fix run 0d252ff0's lead gave each QA test's check the bare `node .cc/qa/tests/…mjs` as its fixCommand; that hid
    the valid `qa-run` command, its plan was refused three times and no fix's test ran in two rounds."""
    from swarm import fix_targets as ft
    qa = ".cc-cache/bin/qa-run --tree -- node .cc/qa/tests/input-robustness/fuzz-protocol.mjs"
    check = {"id": "fuzz-protocol", "command": qa, "fixCommand": "node .cc/qa/tests/input-robustness/fuzz-protocol.mjs"}
    assert ft.target(check) == qa and ft.runnable(ft.selected(check))
    assert ft.target({**check, "fixCommand": "node --test .cc/qa/tests/input-robustness/fuzz-protocol.mjs"}) == qa
    assert ft.target({"id": "u", "command": "go test ./x", "fixCommand": "go test ./x -run ^TestY$"}) == "go test ./x -run ^TestY$"
    assert ft.target({"id": "ci", "command": "bash scripts/ci.sh", "fixCommand": "bash scripts/ci.sh"}) is None
    own = ".cc-cache/bin/qa-run --tree -- node .cc/checks/mass-conservation.mjs"   # the lead's own script, run by QA's runner
    assert ft.target({"id": "m", "command": own, "fixCommand": own}) == own
    assert ft.target({"id": "m", "command": own}) is None                          # declared as a fixCommand only
    told = ft.unresolved_reason("", {"id": "t", "command": "node .cc/qa/tests/a/b.mjs"})
    assert "qa-run --tree -- node .cc/qa/tests/a/b.mjs" in told and "go test" not in told


def test_a_qa_tests_check_installs_qa_run_and_qas_kit_when_the_tree_has_neither(tmp_path, monkeypatch):
    """Fix run 0d252ff0's tree got QA's tests back after its setup: every check ended "No such file or directory:
    '.cc-cache/bin/qa-run'" in 0 s, then, with the runner, ERR_MODULE_NOT_FOUND for QA's kit."""
    from swarm import measure
    from common import qa_tools
    kit = str(tmp_path / "home" / "qa_kit.mjs")
    monkeypatch.setattr(qa_tools, "KIT", kit)   # never the operator's kit, which running QA runs import
    seen = {}
    def execute(argv, cwd, **kw):
        seen["runner"] = os.path.isfile(os.path.join(cwd, ".cc-cache", "bin", "qa-run"))
        seen["kit"] = kw["env"].get("QA_KIT") == kit and os.path.isfile(kit)
        raise OSError("stop here")
    monkeypatch.setattr("common.check_execution.execute", execute)
    os.makedirs(tmp_path / "work")
    measure.run_one(str(tmp_path / "work"), "", {}, {"id": "t", "command": ".cc-cache/bin/qa-run --tree -- node .cc/qa/tests/a/b.mjs"},
                    alone=True)
    assert seen["runner"] is True and seen["kit"] is True


def test_qas_kit_installs_whole_when_a_measurements_checks_install_it_side_by_side(tmp_path, monkeypatch):
    """The checks of one measurement run as threads of one worker: with one temporary name per process, 7 of 8
    threads failed and logged an error, and one could delete the file another was moving in."""
    import threading
    from common import qa_tools
    kit = str(tmp_path / "qa_kit.mjs")
    monkeypatch.setattr(qa_tools, "KIT", kit)
    results = []
    threads = [threading.Thread(target=lambda: results.append(qa_tools.install_kit())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [True] * 8 and open(kit).read() == open(qa_tools._KIT_SOURCE).read()


@pytest.mark.parametrize("repair", [False, True])
def test_a_round_of_fixes_measures_every_check_carrying_passes_and_running_what_failed_or_changed(
        tmp_git_repo, run_measure, repair):
    """A round of fixes gave the planner its targets alone: every other check left the measurement, neither carried nor
    red. Fix run 0d252ff0 was delivered with a check its lead had rewritten and no measurement ran, and builds
    12256530, 12723ae4, 771a5cc3 and f6efdee9 with 2 to 19 checks unmeasured on the tree they delivered."""
    from common import git
    work, run = str(tmp_git_repo), f"fix-round-{repair}"
    if repair:
        (tmp_git_repo / fix_targets.REPAIR_MARKER).parent.mkdir(parents=True, exist_ok=True)
        (tmp_git_repo / fix_targets.REPAIR_MARKER).write_text("Targeted local verification\n")
    cfg = tmp_git_repo / ".cc/checks.json"
    cfg.parent.mkdir(exist_ok=True)
    for name, body in (("ok", ""), ("fixed", "throw new Error('red')"), ("rewritten", "throw new Error('red')")):
        (tmp_git_repo / f"{name}.test.cjs").write_text(body)
    checks = [{"id": n, "command": f"node --test {n}.test.cjs"} for n in ("ok", "fixed", "rewritten")]
    cfg.write_text(json.dumps(checks))
    git.git(work, "add", "-A"); git.git(work, "commit", "-qm", "build")
    first = run_measure(work, run=run)                                   # the build's measurement: everything once
    assert {r["id"]: r["exitCode"] for r in first["results"] if r["id"] != "repair-target"} == {
        "ok": 0, "fixed": 1, "rewritten": 1}                               # a repair's first measurement also has its marker
    # Round 2: one fix item names `fixed`; the lead rewrote `rewritten` itself (no item names it).
    blackboard.post_fact(run, "harness", tasks.ROUND_KIND, {"round": 2, "compiled": True, "items": [
        {"id": "fix-it", "kind": "fix", "fixes": ["fixed"]}]})
    (tmp_git_repo / "fixed.test.cjs").write_text("")
    (tmp_git_repo / "rewritten.test.cjs").write_text("")
    git.git(work, "add", "-A"); git.git(work, "commit", "-qm", "round 2")
    second = run_measure(work, run=run, previous=first)
    got = {r["id"]: r for r in second["results"]}
    assert set(got) == {"ok", "fixed", "rewritten"}                       # no check leaves the measurement
    assert got["ok"]["exitCode"] == 0 and got["ok"].get("carried")         # passed, same command: carried, not run
    assert got["fixed"]["exitCode"] == 0 and got["rewritten"]["exitCode"] == 0   # what failed runs
    assert second["allGreen"]


def test_a_round_that_fixes_the_specs_replay_is_measured_with_the_spec_not_as_an_unresolved_target(tmp_git_repo):
    """Build 9ebbf3aa's round 1 replay had 24 of 383 traces diverge; from round 2 its red-spec item's target was
    "Test target unresolved" in 0 s, the spec was never run again, and the same item went out in rounds 2 to 20
    while all 383 traces conformed from round 3 (2026-12-20)."""
    work, run = str(tmp_git_repo), "spec-repair"
    for check in ("spec-conformance", "spec-proof"):
        item = {"id": "red-spec", "kind": "repair", "fixes": [check]}
        assert fix_targets.for_items(work, [item]) == []
        blackboard.post_fact(run + check, "harness", tasks.ROUND_KIND, {"round": 2, "compiled": True, "items": [item]})
        assert fix_targets.round_targets(run + check, work) is None   # measured as any round: the spec runs


def test_a_builds_fix_runs_the_checks_it_names_as_themselves_and_never_makes_up_a_red(tmp_path, monkeypatch):
    """Run 71bc8a9e (2026-12-21): its fix items named nine `node .cc/checks/*.mjs` checks with no fixCommand, and in
    four rounds every one was "Test target unresolved": red without being run, handed to implementers who may not edit
    `.cc/checks.json`; none of 8 items ($41) could be accepted. Builds refused their own checks 309 times in 9 runs.
    In a build a named check runs as it does in every other round; its lead's narrower fixCommand is used when given."""
    (tmp_path / ".cc").mkdir()
    checks = [{"id": "auth-401", "command": "node .cc/checks/auth-401.mjs", "level": "integration"},
              {"id": "unit", "command": "./gradlew test", "level": "unit",
               "fixCommand": "./gradlew test --tests pkg.AuthTest.rejects"}]
    (tmp_path / ".cc/checks.json").write_text(json.dumps(checks))
    item = {"id": "red-auth", "kind": "fix", "fixes": ["auth-401", "unit"]}
    named = {c["id"]: c for c in fix_targets.for_items(str(tmp_path), [item])}
    assert named["auth-401"]["command"] == "node .cc/checks/auth-401.mjs" and not named["auth-401"].get("fixTarget")
    assert named["unit"]["command"] == "./gradlew test --tests pkg.AuthTest.rejects" and fix_targets.runnable(named["unit"])
    monkeypatch.setattr(git, "working_tree", lambda _: "tree")
    ran = []
    from common import check_execution
    monkeypatch.setattr(measure, "run_one", lambda work, tree, env, c, **k: ran.append(c["command"]) or
                        {"id": c["id"], "command": c["command"], "exitCode": 0})
    measure.run_group(str(tmp_path), "item-red-auth", {"own": True, "checks": [{"n": 1, **named["auth-401"]}]})
    assert ran == ["node .cc/checks/auth-401.mjs"]
    assert fix_targets.for_items(str(tmp_path), [{"id": "tidy", "kind": "fix"}]) == []   # names nothing: nothing to run

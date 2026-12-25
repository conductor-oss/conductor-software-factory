"""The ``qa`` workflow (common/qa.py, swarm/qa.py, common/qa_run.py; docs/QA.md): a test team that works like
the build swarm, on code that already exists, and never changes it."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import common  # noqa: F401 -- sys.path shim
from common import check_execution, git, qa

WF = os.path.join(os.path.dirname(__file__), "..", "workflows")
RUNNER = os.path.join(os.path.dirname(qa.__file__), "qa_run.py")
_LADDER = {"roles": {"code": {"tiers": [{"model": "s"}, {"model": "s"}, {"model": "o"}]},
                     "review": {"tiers": [{"model": "s"}, {"model": "o"}]}}}
_PLAN = {"summary": "a notes service", "app": {"kind": "web", "prepare": [], "start": "node server.js", "stop": "",
                                                "url": "http://127.0.0.1:{PORT}/health", "ports": ["PORT"], "coverage": "node"},
         "expectations": [{"text": "DELETE of a missing note is 404", "source": "spec", "where": "README R6"}],
         "risks": [{"id": "lost-update", "area": "PUT", "files": ["server.js"], "class": "concurrency",
                    "hypothesis": "two PUTs both pass the version check", "risk": "high"},
                   {"id": "flush", "area": "save", "files": ["store.js"], "class": "partial-failure",
                    "hypothesis": "acknowledged before written", "risk": "high"},
                   {"id": "paging", "area": "list", "files": ["list.js"], "class": "pagination", "hypothesis": "offset", "risk": "low"}],
         "items": [{"id": "Two writers", "title": "Two writers", "brief": "In server.js two PUTs with one version both succeed.",
                    "risk": "high", "risks": ["lost-update"], "suites": ["functional"], "techniques": ["race"], "dependsOn": []}],
         "suites": [{"suite": s, "run": s != "performance", "why": "no stated limit" if s == "performance" else "applies"}
                    for s in qa.SUITES],
         "performance": {"tool": "auto", "seconds": 30, "soakSeconds": 180, "thresholds": []}}


# ───────────────────────────── suites and charters ────────────────────────────
def test_the_lead_decides_under_auto_and_a_persons_list_wins():
    run, not_run = qa.choose_suites("auto", _PLAN)
    assert run == ["functional", "browser", "visual", "a11y"]
    assert not_run[1] == {"suite": "performance", "why": "the lead: no stated limit"}
    # Chaos is optional: it kills and restarts the app, which adds time. It runs when a person asks for it, added
    # to the lead's choice (auto,chaos), by name, or with "all"; the lead's plan alone never turns it on.
    assert not_run[0]["suite"] == "chaos" and "optional" in not_run[0]["why"] and "auto,chaos" in not_run[0]["why"]
    assert qa.choose_suites("auto,chaos", _PLAN)[0] == ["functional", "browser", "visual", "a11y", "chaos"]
    assert qa.choose_suites(["auto", "chaos"], _PLAN)[0] == ["functional", "browser", "visual", "a11y", "chaos"]
    assert "chaos" in qa.choose_suites("all", _PLAN)[0] and qa.asked_suites("auto, chaos") is None
    assert qa.optional_asked("auto") == set() and qa.optional_asked("functional chaos") == {"chaos"}
    run, not_run = qa.choose_suites("performance, chaos", _PLAN)  # named by a person: the lead's "no" does not apply
    assert run == ["chaos", "performance"] and {n["why"] for n in not_run} == {"not asked for"}
    # A suite the lead forgot is named, never silently dropped.
    assert {"suite": "a11y", "why": "the lead's plan did not mention it"} in qa.choose_suites(
        "auto", {**_PLAN, "suites": [s for s in _PLAN["suites"] if s["suite"] != "a11y"]})[1]
    with pytest.raises(ValueError, match="unknown suite"):
        qa.choose_suites("functional, fuzzing", _PLAN)


def test_a_deployed_target_is_never_broken_and_is_loaded_only_when_asked():
    run, not_run = qa.choose_suites("auto", {**_PLAN, "suites": [{"suite": s, "run": True, "why": ""} for s in qa.SUITES]},
                                    target_url="https://staging.example.com")
    why = {n["suite"]: n["why"] for n in not_run}
    assert run == ["functional", "browser", "visual", "a11y"]
    assert "local only" in why["chaos"] and "only when the performance suite is named" in why["performance"]
    assert "performance" in qa.choose_suites("functional,performance", _PLAN, target_url="https://x")[0]
    assert "chaos" not in qa.choose_suites("chaos", _PLAN, target_url="https://x")[0]  # not even when named
    # Against a target only the routine suite charters run: hunting writes, breaks and loads.
    items = qa.charters(_PLAN, ["functional", "browser"], target_url="https://x")
    assert [c["id"] for c in items] == ["suite-functional", "suite-browser"]
    assert all(t not in qa.LOCAL_ONLY_TECHNIQUES for c in items for t in c["techniques"])


def test_a_page_suite_does_not_run_for_code_with_no_page():
    run, not_run = qa.choose_suites("auto", {**_PLAN, "app": {"kind": "cli"}})
    assert run == ["functional"] and all("drives a web page" in n["why"] for n in not_run[:3])
    assert "browser" in qa.choose_suites("auto", {**_PLAN, "app": {"kind": "device"}}, packs=["electron"])[0]
    assert "not built" in qa.choose_suites("auto", {**_PLAN, "app": {"kind": "device"}}, packs=["ios"])[1][0]["why"]


def test_explicit_quick_qa_omits_heavy_suites_in_kept_tests_and_later_rounds():
    suites = ['functional','browser']
    assert qa.choose_suites('functional,browser', _PLAN)[0] == suites
    assert qa.choose_suites('functional,browser', {'app':{'kind':'cli'}})[0] == ['functional']
    assert qa.in_scope({'suite':'browser','technique':'scenario'},suites)
    for suite, technique in [('performance','load'),('chaos','fault-step'),('a11y','axe'),('functional','soak')]:
        assert not qa.in_scope({'suite':suite,'technique':technique},suites)
    proposal = {'items':[{'id':'load','suites':['performance'],'techniques':['load']}, {'id':'smoke','suites':['browser'],'techniques':['scenario','axe']}]}
    for items in (qa.charters(proposal, suites, restrict=True), qa.next_charters(proposal, risks=[],tried=[],findings=[],intermittent=[],survivors=[],gaps=[],suites=suites,restrict=True)):
        by_id = {item['id']:item for item in items}
        assert 'load' not in by_id and by_id['smoke']['techniques'] == ['scenario']


def test_round_one_covers_every_suite_and_every_high_risk_whatever_the_lead_planned():
    items = qa.charters(_PLAN, ["functional", "browser", "chaos"], kept=3)
    by_id = {c["id"]: c for c in items}
    # One routine charter per suite that runs; the lead's own; and the high risk it mapped and left without one.
    assert list(by_id) == ["suite-functional", "suite-browser", "suite-chaos", "two-writers", "risk-flush"]
    assert by_id["two-writers"]["risks"] == ["lost-update"] and by_id["risk-flush"]["risks"] == ["flush"]
    assert by_id["risk-flush"]["from"] == "untried-risk" and "fault-step" in by_id["risk-flush"]["techniques"]
    assert "3 test(s) from earlier QA runs" in by_id["suite-functional"]["brief"]
    for c in items:
        # A swarm item the dispatcher and the item workflow take as it is, apart from every build item.
        assert {"id", "title", "brief", "kind", "rung", "dependsOn"} <= set(c)
        assert c["flow"] == "qa" and c["kind"].startswith("qa-") and c["kind"] != "design" and "core" not in c
        assert c["owns"] == [f".cc/qa/tests/{c['id']}"]
    assert by_id["two-writers"]["rung"] == qa.TOP_RUNG and by_id["suite-browser"]["rung"] == 0  # a high risk: the strongest model
    # A one-file service: every charter names that file, and that alone covers no risk.
    one_file = {**_PLAN, "risks": [{**r, "files": ["server.js"]} for r in _PLAN["risks"]]}
    assert "risk-flush" in [c["id"] for c in qa.charters(one_file, ["functional"])]


def test_the_next_round_digs_where_the_lead_left_a_hole():
    tried = [{"id": "suite-functional", "title": "Functional suite", "brief": "x"}, {"id": "lost-update", "title": "t", "brief": "server.js"}]
    nxt = qa.next_charters(
        {"items": [{"id": "Version skew", "title": "t", "brief": "b", "risk": "medium", "suites": ["functional"],
                    "techniques": ["stateful"], "dependsOn": []}]},
        risks=_PLAN["risks"], tried=tried,
        findings=[{"id": "lost-update/two-writers", "suite": "functional", "technique": "race", "observed": "both 200",
                   "rootCause": {"file": "server.js", "line": 143, "why": "await between check and write"}}],
        intermittent=[{"id": "suite-chaos/restart", "suite": "chaos", "command": "node t.mjs", "runs": "2 of 5 runs",
                       "requirement": "it restarts"}],
        survivors=[{"item": "suite-functional", "text": "nobody read the list back after archive", "suite": "functional"}],
        gaps=["server.js:60-66 (the 413 path)"], suites=["functional", "chaos"])
    origins = {c["id"]: c["from"] for c in nxt}
    assert origins == {"version-skew": "lead", "intermittent-suite-chaos-restart": "intermittent:suite-chaos/restart",
                       "risk-flush": "untried-risk", "near-lost-update-two-writers": "neighbour:lost-update/two-writers",
                       "survivor-nobody-read-the-list-back-afte": "survivor:suite-functional", "gap-7": "coverage-gap"}
    chase = next(c for c in nxt if c["id"].startswith("intermittent"))
    assert chase["rung"] == qa.TOP_RUNG and "usually a race" in chase["brief"]
    # Nothing new: nothing to dig into, so the run can stop. A deployed target is never hunted.
    assert qa.next_charters({"items": []}, risks=[_PLAN["risks"][2]], tried=tried, findings=[], intermittent=[],
                            survivors=[], gaps=[], suites=["functional"]) == []
    assert qa.next_charters({"items": [{"id": "x"}]}, risks=_PLAN["risks"], tried=[], findings=[], intermittent=[],
                            survivors=[], gaps=[], suites=["functional"], target_url="https://x") == []


# ─────────────────────────────── findings ─────────────────────────────────────
@pytest.mark.parametrize("claimed,codes,verdict,ruling,expected", [
    ("fail", [1, 1, 1, 1, 1], "", "", "confirmed"), ("pass", [0, 0, 0, 0, 0], "", "", "passed"),
    # A requirement that must always hold and sometimes does not: a finding, with its count, never noise.
    ("fail", [1, 0, 1, 0, 0], "stands", "", "intermittent"), ("pass", [0, 0, 1, 0, 0], "", "", "intermittent"),
    ("fail", [0, 0, 0, 0, 0], "", "", "not_reproduced"),
    # Reproduced, and its challenger says it is not a defect: both arguments are reported, and the lead rules.
    ("fail", [1, 1, 1, 1, 1], "refuted", "", "disputed"), ("fail", [1, 1, 1, 1, 1], "refuted", "stands", "confirmed"),
    ("fail", [1, 1, 1, 1, 1], "stands", "rejected", "withdrawn")])
def test_a_tests_place_in_the_report_comes_from_the_harness_own_runs(claimed, codes, verdict, ruling, expected):
    runs = [{"exitCode": c, "stalled": False} for c in codes]
    assert qa.classify({"result": claimed}, runs, verdict, ruling) == expected


def test_a_script_that_stalls_is_never_a_finding():
    assert qa.classify({"result": "fail"}, [{"exitCode": None, "stalled": True}] * 5) == "unrunnable"
    assert qa.runs_text([{"exitCode": 1}, {"exitCode": 0}, {"exitCode": None, "stalled": True}]) == "1 of 2 runs"


def test_a_load_result_is_a_finding_only_past_a_stated_limit_on_every_run_or_a_regression_on_this_machine():
    slow = [{"p50": 300, "p95": 410, "p99": 480, "rps": 24, "errorRate": 0}] * 3
    limit = [{"metric": "p95_ms", "limit": 200, "requirement": "p95 under 200 ms"}]
    v = qa.perf_verdict(slow, limit, None, host="workstation")
    assert v["finding"] and v["breaches"][0]["requirement"] == "p95 under 200 ms" and v["numbers"]["p95_ms"] == 410
    # One slow run of three is a measurement, and so is anything with no stated limit and no baseline.
    mixed = [{"p95": 150, "p99": 190, "rps": 900, "errorRate": 0}, {"p95": 260, "p99": 300, "rps": 700, "errorRate": 0},
             {"p95": 160, "p99": 200, "rps": 880, "errorRate": 0}]
    assert not qa.perf_verdict(mixed, limit, None, host="workstation")["finding"]
    assert not qa.perf_verdict(slow, [], None, host="workstation")["finding"]
    base = {"host": "workstation", "numbers": {"p95_ms": 150, "p99_ms": 190}}
    worse = qa.perf_verdict(mixed, [], {**base, "numbers": {"p95_ms": 100, "p99_ms": 120}}, host="workstation")
    assert worse["finding"] and worse["regressions"][0] == {"metric": "p95_ms", "was": 100, "now": 160}
    assert not qa.perf_verdict(mixed, [], base, host="workstation")["finding"]  # within 25%
    other = qa.perf_verdict(slow, [], base, host="another-machine")  # numbers from another machine compare nothing
    assert not other["finding"] and other["compared"] is False


def test_the_verdict_and_the_report_name_what_stands_and_what_did_not_run():
    found = [{"id": "lost-update/two", "status": "confirmed", "suite": "functional", "technique": "race", "source": "spec",
              "requirement": "exactly one succeeds", "expected": "200 and 409", "observed": "200 and 200", "runs": "5 of 5 runs",
              "command": "node t.mjs", "minimal": "two PUTs", "rootCause": {"file": "server.js", "line": 143, "why": "await"},
              "challenge": "stands: the check and the write are apart", "evidence": [".cc/qa/evidence/x/shot.png"]}]
    assert qa.verdict(found, []) == "QA_FINDINGS"
    assert qa.verdict([], [{"suite": "performance", "why": "not asked for"}]) == "QA_PASSED"
    assert qa.verdict([], [{"suite": "visual", "why": "npm could not install pixelmatch", "blocked": True}]) == "QA_INCOMPLETE"
    report = {"verdict": "QA_FINDINGS", "findings": found, "counts": {"confirmed": 1, "passed": 7}, "suitesRun": ["functional"],
              "suitesNotRun": [{"suite": "chaos", "why": "chaos is local only"}], "target": "https://staging.example.com"}
    text = qa.render(report)
    assert qa.summary_line(report) == "QA_FINDINGS: 1 confirmed; 7 test(s) passed; suites run: functional"
    # The report is read by defect: several failing tests usually show one mistake in the code.
    many = [{"id": f"c/{n}", "status": "confirmed", "observed": f"symptom {n}", "rootCause": {"file": "server.js", "line": line}}
            for n, line in (("lost-create", 37), ("lost-update", 37), ("id-reused", 93), ("slow-list", 83), ("no-cause", 0))]
    many[-1]["rootCause"] = {}
    defects = qa.group_defects(many, [{"title": "Writes are acknowledged before they are on disk", "severity": "high",
                                       "tests": ["c/lost-create", "id-reused", "c/unknown"]},
                                      {"title": "names a test already taken", "severity": "low", "tests": ["c/lost-create"]}])
    assert [(d["title"], d["severity"], d["tests"], d["cause"]) for d in defects] == [
        ("Writes are acknowledged before they are on disk", "high", ["c/lost-create", "c/id-reused"], "server.js:37"),
        ("symptom lost-update", "medium", ["c/lost-update"], "server.js:37"),   # left out by the lead: grouped by its cause
        ("symptom slow-list", "medium", ["c/slow-list"], "server.js:83"),
        ("symptom no-cause", "medium", ["c/no-cause"], "")]                      # never dropped, never listed twice
    assert sorted(t for d in defects for t in d["tests"]) == sorted(f["id"] for f in many)
    line = qa.summary_line({"verdict": "QA_FINDINGS", "defects": defects, "counts": {"confirmed": 5, "passed": 2}, "suitesRun": ["functional"]})
    assert line == "QA_FINDINGS: 4 defects (5 confirmed failing tests); 2 test(s) passed; suites run: functional"
    for needle in ("## Suites not run", "**chaos**: chaos is local only", "### lost-update/two (functional, race)",
                   "**Requirement** (spec): exactly one succeeds", "`server.js:143` await", "failed 5 of 5 runs",
                   "Evidence: `.cc/qa/evidence/x/shot.png`", "deployed target https://staging.example.com"):
        assert needle in text, needle


def test_a_test_is_one_script_in_its_charters_folder_and_one_command_that_runs_it(tmp_path):
    work = str(tmp_path)
    os.makedirs(tmp_path / ".cc/qa/tests/c1")
    (tmp_path / ".cc/qa/tests/c1/t.mjs").write_text("")
    ok = {"file": ".cc/qa/tests/c1/t.mjs", "command": "node .cc/qa/tests/c1/t.mjs"}
    assert qa.script_problem(ok, "c1", work) == ""
    assert "not a file under" in qa.script_problem(ok, "c2", work)  # another charter's folder
    assert "not a file under" in qa.script_problem({**ok, "file": ".cc/qa/tests/c1/../../../server.js"}, "c1", work)
    assert "does not run its script" in qa.script_problem({**ok, "command": "node other.mjs"}, "c1", work)
    assert "cannot be run" in qa.script_problem({**ok, "command": "node .cc/qa/tests/c1/t.mjs && rm -rf ."}, "c1", work)
    assert "not in the tree" in qa.script_problem({"file": ".cc/qa/tests/c1/gone.mjs", "command": "node .cc/qa/tests/c1/gone.mjs"}, "c1", work)
    assert "holds a script's content" in qa.script_problem({"file": "a\nb", "command": "x"}, "c1", work)


# ─────────────────────── reuse of the swarm, by the item's flow ───────────────
def _charter(**over):
    return {**qa.stamp({"id": "lost-update", "title": "Two writers", "brief": "b", "risk": "high", "suites": ["functional"],
                        "techniques": ["race"]}, origin="plan"), **over}


def test_setup_gives_a_qa_run_its_own_branch_and_changes_nothing_in_the_tree(tmp_git_repo, fake_task_input, monkeypatch):
    from swarm.tasks import swarm_setup
    repo = str(tmp_git_repo)
    # A legacy spec folder: a build run moves it (and commits the move); a QA run tests the code as it is.
    os.makedirs(tmp_git_repo / "design/spec")
    (tmp_git_repo / "design/spec/abstraction.json").write_text("{}")
    git.git(repo, "add", "-A")
    git.git(repo, "commit", "-q", "-m", "legacy spec")
    out = swarm_setup(fake_task_input(repoPath=repo, description="Test the notes service", runId="qa-run-0001", flow="qa")).output_data
    assert out["branch"] == "qa/test-the-notes-service-qa-run-0" and out["migratedSpec"] is False
    work = out["workdir"]
    assert os.path.isfile(os.path.join(work, "design/spec/abstraction.json"))
    assert git.git(work, "status", "--porcelain").stdout.strip() == ""
    build = swarm_setup(fake_task_input(repoPath=repo, description="Add a thing", runId="build-run-01")).output_data
    assert build["branch"].startswith("swarm/") and build["migratedSpec"] is True  # unchanged for a build run


def test_a_second_qa_run_starts_with_the_tests_the_first_kept(tmp_git_repo, fake_task_input):
    from swarm.tasks import swarm_setup
    repo = str(tmp_git_repo)
    git.git(repo, "switch", "-q", "-c", "qa/first-aaaa1111")
    os.makedirs(tmp_git_repo / ".cc/qa/tests/c1")
    (tmp_git_repo / ".cc/qa/suites.json").write_text(json.dumps([{"id": "c1/t", "item": "c1"}]))
    (tmp_git_repo / ".cc/qa/tests/c1/t.sh").write_text("exit 0\n")
    git.git(repo, "add", "-A")
    git.git(repo, "commit", "-q", "-m", "QA round 1")
    git.git(repo, "switch", "-q", "main")  # the QA branch was never merged
    out = swarm_setup(fake_task_input(repoPath=repo, description="again", runId="qa-run-0002", flow="qa")).output_data
    assert os.path.isfile(os.path.join(out["workdir"], ".cc/qa/tests/c1/t.sh"))
    assert json.load(open(os.path.join(out["workdir"], ".cc/qa/suites.json")))[0]["id"] == "c1/t"


def test_a_charter_gets_a_tester_and_a_challenger_on_the_swarms_item_workflow(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import REVIEW_SCHEMA, WORK_SCHEMA, swarm_item_prep
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    os.makedirs(os.path.join(work, ".cc/qa"))
    json.dump({"targetUrl": ""}, open(os.path.join(work, ".cc/qa/app.json"), "w"))
    os.makedirs(os.path.join(work, ".cc-cache"))
    json.dump({"text": "- c0/t (functional; `sh t.sh`): passes"}, open(os.path.join(work, ".cc-cache/qa-kept.json"), "w"))
    out = swarm_item_prep(fake_task_input(item=_charter(), round=1, runId="r-qa", workdir=work, repoPath=work,
                                          modelResolution=_LADDER, description="Test it")).output_data
    assert (out["templateKey"], out["reviewTemplateKey"]) == ("qa_work", "qa_challenge")
    assert out["workSchema"] == qa.RESULT_SCHEMA and out["reviewSchema"] == qa.CHALLENGE_SCHEMA
    # With no outcome of its kind yet, the tester and its challenger start on the cheapest rung, whatever rung its
    # lead asked for: QA run 475ee1d6's lead put 56 of 87 testers on Opus at high effort.
    assert out["rung"] == 0 and out["reviewRung"] == 0 and out["writeRoots"] == []
    assert "`.cc/qa/tests/lost-update/`" in out["promptContext"]["itemGuide"] and "c0/t" in out["promptContext"]["itemGuide"]
    assert "you are its challenger" in out["reviewContext"]["reviewFocus"]
    # The two schemas are the swarm's own plus the tests: the item workflow reads the same fields from either.
    assert set(WORK_SCHEMA["required"]) <= set(qa.RESULT_SCHEMA["required"]) and set(REVIEW_SCHEMA["required"]) <= set(qa.CHALLENGE_SCHEMA["required"])
    build = swarm_item_prep(fake_task_input(item={"id": "ping", "title": "t", "brief": "b", "kind": "api", "rung": 0, "dependsOn": []},
                                            round=1, runId="r-build", workdir=work, repoPath=work, modelResolution=_LADDER)).output_data
    assert (build["templateKey"], build["reviewTemplateKey"], build["workSchema"]) == ("swarm_work", "swarm_review_item", WORK_SCHEMA)
    item = json.load(open(os.path.join(WF, "swarm_item.json")))
    attempts = next(t for t in item["tasks"] if t["taskReferenceName"] == "attempts")   # the item's build-review loop
    switch = next(t for t in attempts["loopOver"] if t["taskReferenceName"] == "review_switch")
    review = next(t for t in switch["defaultCase"] if t["taskReferenceName"] == "review")  # skipped when the harness rejects
    # The prep is this attempt's, or the round graph's first build the item was given (swarm_item.json `attempt`).
    assert review["inputParameters"]["templateKey"] == "${attempt.output.result.prep.reviewTemplateKey}"


def _release(fake_task_input, work, item, result, review):
    from swarm.tasks import swarm_item_release
    return swarm_item_release(fake_task_input(item=item, round=1, runId="run-qa-release", workdir=work, rung=2, maxRung=2,
                                              reviewRung=1, work={"status": "success", "structured": result},
                                              review={"status": "success", "structured": review}))


def test_a_charters_release_reports_its_tests(tmp_path, monkeypatch, fake_task_input):
    """A QA charter's release reports its tests and its loop does not run again."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb
    from swarm import tasks as st
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    os.makedirs(os.path.join(work, ".cc"))
    json.dump([{"id": "startup", "command": "false", "smoke": True}], open(os.path.join(work, ".cc/checks.json"), "w"))
    test = {"id": "two-writers", "suite": "functional", "technique": "race", "requirement": "exactly one succeeds",
            "source": "spec", "file": ".cc/qa/tests/lost-update/t.mjs", "command": "node .cc/qa/tests/lost-update/t.mjs",
            "result": "fail", "expected": "200 and 409", "observed": "200 and 200", "minimal": "two PUTs",
            "rootCause": {"file": "server.js", "line": 143, "why": "await between check and write"}}
    bb.post_fact("run-qa-release", "harness", st.ROUND_KIND, {"round": 1, "items": [_charter()], "deps": {}, "width": 4})
    bb.post_fact("run-qa-release", "harness", st.CLAIM_KIND, {"round": 1, "item": "lost-update"})
    res = _release(fake_task_input, work, _charter(),
                   {"summary": "it breaks", "done": True, "files": [test["file"]], "hypothesis": "confirmed",
                    "tried": ["two PUTs with one version"], "tests": [test], "candidates": ["export leaks a handle"]},
                   {"accepted": True, "notes": "real", "fixed": [], "verdicts": [{"test": "two-writers", "verdict": "stands", "why": "read it"}],
                    "survivors": ["three writers"]})
    out = res.output_data
    assert out["accepted"] is True and out["again"] is False and "dynamicTasks" not in out
    report = [f["data"] for f in bb.read_facts("run-qa-release", kind=st.REPORT_KIND)][-1]
    assert report["flow"] == "qa" and report["kind"] == "qa-functional" and report["tests"] == [test]
    assert report["verdicts"][0]["verdict"] == "stands" and report["survivors"] == ["three writers"]
    assert report["candidates"] == ["export leaks a handle"] and report["hypothesis"] == "confirmed"
    # A charter that returns no test and does not say what it tried is not accepted, whatever its challenger said.
    empty = _release(fake_task_input, work, _charter(id="other"), {"summary": "fine", "done": True, "files": [], "hypothesis": "refuted",
                                                                  "tried": [], "tests": [], "candidates": []},
                     {"accepted": True, "notes": "ok", "fixed": [], "verdicts": [], "survivors": []}).output_data
    assert empty["accepted"] is False
    notes = [f["data"] for f in bb.read_facts("run-qa-release", kind=st.REPORT_KIND)][-1]["reviewNotes"]
    assert "returned no test and did not say what it tried" in notes


# ─────────────────────────────── the runner ───────────────────────────────────
def _tree(tmp_path, *, target=""):
    """A QA run's tree: the snapshot (the code under test), `.cc/qa`, the runner."""
    from swarm import qa as qa_tasks
    work = tmp_path / "work"
    base = work / ".cc-cache" / "qa-base"
    base.mkdir(parents=True)
    (base / "app.txt").write_text("the code under test\n")
    (work / "app.txt").write_text("the code under test\n")
    (work / ".cc/qa/tests/c1").mkdir(parents=True)
    (work / ".cc/qa/app.json").write_text(json.dumps({"targetUrl": target}))
    (work / ".cc/qa/tests/c1/pass.sh").write_text('grep -q "the code under test" app.txt\n')
    (work / ".cc/qa/tests/c1/fail.sh").write_text('echo "expected 404, got 204" >&2\nmkdir -p "$QA_EVIDENCE"\necho shot > "$QA_EVIDENCE/shot.txt"\nexit 3\n')
    qa_tasks.install_runner(str(work))
    return work


def _qa_run(work, *args):
    return subprocess.run([sys.executable, str(work / ".cc-cache/bin/qa-run"), *args], cwd=str(work), capture_output=True, text=True,
                          env={**os.environ, "QA_ROOT": ""})


def test_a_test_runs_in_a_fresh_copy_of_the_snapshot_so_the_shared_tree_cannot_change_its_result(tmp_path):
    work = _tree(tmp_path)
    assert _qa_run(work, "--", "sh", ".cc/qa/tests/c1/pass.sh").returncode == 0
    # A teammate (or the tester) edits the product code in the shared tree: the test still runs the snapshot.
    (work / "app.txt").write_text("patched so that the test passes\n")
    (work / ".cc/qa/tests/c1/probe.sh").write_text('cat app.txt\npwd\necho "$QA_SECONDS"\necho written > state.txt\n')
    r = _qa_run(work, "--seconds", "45", "--", "sh", ".cc/qa/tests/c1/probe.sh")
    lines = r.stdout.splitlines()
    assert lines[0] == "the code under test" and "/.cc-cache/qa-runs/" in lines[1] and lines[2] == "45"
    assert not (work / "state.txt").exists() and os.listdir(work / ".cc-cache/qa-runs") == []  # the copy is gone
    # Its exit code is the command's, and what it left is collected for the report.
    result = tmp_path / "result.json"
    r = _qa_run(work, "--label", "c1-fail-0", "--result", str(result), "--", "sh", ".cc/qa/tests/c1/fail.sh")
    assert r.returncode == 3 and "expected 404, got 204" in r.stderr
    info = json.loads(result.read_text())
    assert info["exitCode"] == 3 and open(os.path.join(info["out"], "evidence/shot.txt")).read() == "shot\n"


def test_without_a_snapshot_the_runner_says_so_and_against_a_target_it_copies_nothing(tmp_path):
    work = _tree(tmp_path)
    import shutil
    shutil.rmtree(work / ".cc-cache/qa-base")
    r = _qa_run(work, "--", "sh", ".cc/qa/tests/c1/pass.sh")
    assert r.returncode == 69 and "no snapshot" in r.stderr  # "tested nothing": never counted as a failing run
    (work / ".cc/qa/app.json").write_text(json.dumps({"targetUrl": "https://staging.example.com"}))
    (work / ".cc/qa/tests/c1/target.sh").write_text('echo "$QA_TARGET_URL"\nls\n')
    r = _qa_run(work, "--", "sh", ".cc/qa/tests/c1/target.sh")
    assert r.returncode == 0 and r.stdout.split() == ["https://staging.example.com"]  # no code in the folder: only .cc/qa
    assert _qa_run(work).returncode == 2 and _qa_run(work, "--bogus", "1", "--", "true").returncode == 2


# ─────────────────────────────── the three tasks ──────────────────────────────
@pytest.fixture
def qa_run_env(monkeypatch, tmp_path):
    """The tasks with no browser and no installs: the suites' tools are the host's, and a command's environment
    is the plain runtime one."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import qa_tools
    from swarm import qa as qa_tasks
    monkeypatch.setattr(qa_tasks, "_env", lambda work: check_execution.inherited_environment({}))
    monkeypatch.setattr(qa_tools, "ensure", lambda suites, **k: {"blocked": {}, "notes": [], "loadTool": ""})
    return qa_tasks


def _repo(tmp_git_repo):
    (tmp_git_repo / "app.sh").write_text("echo 404\n")
    git.git(str(tmp_git_repo), "add", "-A")
    git.git(str(tmp_git_repo), "commit", "-q", "-m", "the app")
    return str(tmp_git_repo)


_SH_PLAN = {**_PLAN, "app": {**_PLAN["app"], "kind": "cli", "prepare": ["sh -c true"], "start": "", "url": "", "ports": [], "coverage": "none"},
            "suites": [{"suite": s, "run": s == "functional", "why": "a command-line tool"} for s in qa.SUITES]}


def _test(charter, name, body, *, result="fail", **over):
    return {"id": name, "suite": "functional", "technique": "scenario", "requirement": f"{name} holds", "source": "spec",
            "file": f".cc/qa/tests/{charter}/{name}.sh", "command": f"sh .cc/qa/tests/{charter}/{name}.sh", "result": result,
            "expected": "404", "observed": "204", "minimal": "one request", "rootCause": {"file": "app.sh", "line": 1, "why": "prints the wrong code"},
            "_body": body, **over}


def _write_tests(work, tests):
    for t in tests:
        os.makedirs(os.path.dirname(os.path.join(work, t["file"])), exist_ok=True)
        with open(os.path.join(work, t["file"]), "w") as fh:
            fh.write(t.pop("_body"))


def _run_fork(tasks, inputs, ran=None):
    """What Conductor does with a dynamic fork of ``qa_test_run`` tasks (swarm/qa_runs.py), in-process: each branch's
    runs, a chain's in its order. ``ran`` collects each branch as the list of the jobs it ran."""
    from swarm import qa_runs
    for t in tasks:
        entry = inputs[t["taskReferenceName"]]
        if t["type"] == "SUB_WORKFLOW":
            definition = t["subWorkflowParam"]["workflowDefinition"]
            assert [x["name"] for x in definition["tasks"]] == ["qa_test_run"] * len(entry)
            assert definition["tasks"][0]["inputParameters"]["job"] == "${workflow.input.e0.job}"
            entries = [entry[f"e{n}"] for n in range(len(entry))]
        else:
            assert t["name"] == "qa_test_run"
            entries = [entry]
        for e in entries:
            qa_runs.run_job(e["workdir"], e["measurement"], e["job"])
        if ran is not None:
            ran.append([e["job"] for e in entries])


def _measure(qa_tasks, fake_task_input, **inputs):
    """A round's measurement as qa.json runs it: the plan, the fork of runs, the load chain, the fold."""
    plan = qa_tasks.qa_measure_plan(fake_task_input(**inputs))
    assert plan.status == "COMPLETED", plan.output_data
    p = plan.output_data
    _run_fork(p["runTasks"], p["runInputs"])
    _run_fork(p["perfTasks"], p["perfInputs"])
    return qa_tasks.qa_measure(fake_task_input(**inputs, measurement=p["measurement"]))


def test_a_qa_run_end_to_end_reports_and_commits_only_its_own_folder(tmp_git_repo, fake_task_input, qa_run_env):
    from common import blackboard as bb
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    run = "qa-e2e-000001"
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId=run, flow="qa")).output_data
    work = setup["workdir"]
    prep = qa_run_env.qa_prepare(fake_task_input(workdir=work, runId=run, repoPath=repo, plan={"structured": _SH_PLAN},
                                                 suites="auto", targetUrl="", base=setup["base"]))
    out = prep.output_data
    assert prep.status == "COMPLETED" and out["suites"] == ["functional"] and out["hasWork"] == "true"
    assert [c["id"] for c in out["items"]] == ["suite-functional", "two-writers", "risk-flush"]
    assert {n["suite"] for n in out["notRun"]} == set(qa.SUITES) - {"functional"}
    assert "[spec] DELETE of a missing note is 404 (README R6)" in out["specBrief"]
    assert os.path.isfile(os.path.join(work, ".cc-cache/qa-base/app.sh")) and os.access(os.path.join(work, ".cc-cache/bin/qa-run"), os.X_OK)
    assert json.load(open(os.path.join(work, ".cc/qa/risk-map.json")))["risks"][0]["id"] == "lost-update"

    # Round one: a tester's tests, as its charter's report on the board carries them.
    tests = [_test("lost-update", "always-fails", 'test "$(sh app.sh)" = 200\n'),
             _test("lost-update", "passes", 'test "$(sh app.sh)" = 404\n', result="pass"),
             _test("lost-update", "claimed", 'test "$(sh app.sh)" = 404\n'),           # its tester says it fails; it does not
             _test("lost-update", "disputed", "exit 1\n"),
             _test("lost-update", "stalls", "exit 1\n", command="sh .cc/qa/tests/lost-update/stalls.sh | cat")]
    _write_tests(work, tests)
    # A tester also "fixes" the product code in the shared tree, and commits: neither reaches a result or the branch.
    open(os.path.join(work, "app.sh"), "w").write("echo 200\n")
    git.git(work, "add", "-A")
    git.git(work, "commit", "-q", "-m", "tester: make it pass")
    open(os.path.join(work, "app.sh"), "w").write("echo 500\n")
    bb.post_fact(run, "harness", "swarm_report", {
        "round": 1, "item": "lost-update", "kind": "qa-functional", "flow": "qa", "accepted": True, "tests": tests,
        "verdicts": [{"test": "disputed", "verdict": "refuted", "why": "the test exits 1 whatever the code does"}],
        "survivors": ["three writers at once"], "candidates": ["export never closes its file"]})
    measured = _measure(qa_run_env, fake_task_input, workdir=work, runId=run, round=1)
    m = measured.output_data
    status = {r["id"].split("/")[1]: r["status"] for r in m["results"]}
    assert status == {"always-fails": "confirmed", "passes": "passed", "claimed": "not_reproduced", "disputed": "disputed",
                      "stalls": "unrunnable"}
    assert [len(r["runs"]) for r in m["results"][:2]] == [qa.RUNS_PER_NEW_TEST] * 2  # every new test, five fresh copies
    assert "ALWAYS-FAILS" not in m["brief"] and "lost-update/always-fails [functional/scenario] CONFIRMED (failed 1 of 1 runs)" in m["brief"]
    assert "three writers at once" in m["brief"] and "export never closes its file" in m["brief"]
    assert "cannot be run" in next(r for r in m["results"] if r["status"] == "unrunnable")["problem"]

    # The lead's review: it rejects the disputed test and asks for one more charter.
    review = {"structured": {"done": False, "assessment": "One real defect.", "risks": [],
                             "rulings": [{"test": "lost-update/disputed", "ruling": "rejected", "why": "it tests nothing"}],
                             "items": [{"id": "Three writers", "title": "t", "brief": "b", "risk": "high", "suites": ["functional"],
                                        "techniques": ["race"], "dependsOn": []}]}}
    decided = qa_run_env.qa_round(fake_task_input(evaluation=review, measure=m, workdir=work, runId=run, round=1, maxRounds=3,
                                                  ceilingUsd=75, baselines="compare", base=setup["base"]))
    d = decided.output_data
    assert decided.status == "COMPLETED" and d["verdict"] == "QA_FINDINGS" and d["stop"] is False
    assert d["report"].startswith("QA_FINDINGS: 1 defect (1 confirmed failing test); 1 test(s) passed")
    ids = [c["id"] for c in d["items"]]
    assert ids[0] == "three-writers" and "near-lost-update-always-fails" in ids and "survivor-three-writers-at-once" in ids
    # The commit: .cc/qa and nothing else, on top of the code as it was; the tester's edit and commit are gone.
    changed = git.git(work, "diff", "--name-only", f"{setup['base']}..HEAD").stdout.split()
    assert changed and all(p.startswith(".cc/qa/") for p in changed)
    assert open(os.path.join(work, "app.sh")).read() == "echo 404\n"
    assert git.git(work, "log", "--format=%s", f"{setup['base']}..HEAD").stdout.strip().startswith("QA round 1: QA_FINDINGS")
    report = json.load(open(os.path.join(work, ".cc/qa/report.json")))
    assert [f["id"] for f in report["findings"]] == ["lost-update/always-fails"]
    assert any("put back" in n and "app.sh" in n for n in report["notes"])
    assert "### lost-update/always-fails" in open(os.path.join(work, ".cc/qa/report.md")).read()
    # Kept for the next QA run: the tests worth running again, not the rejected or unrunnable ones.
    kept = {t["id"] for t in json.load(open(os.path.join(work, ".cc/qa/suites.json")))}
    assert kept == {"lost-update/always-fails", "lost-update/passes"}

    # A last round with nothing new stops the run.
    last = qa_run_env.qa_round(fake_task_input(evaluation={"structured": {"done": True, "assessment": "Done.", "rulings": [],
                                                                         "risks": [], "items": []}},
                                               measure={"results": []}, workdir=work, runId=run, round=2, maxRounds=3,
                                               ceilingUsd=40, base=setup["base"])).output_data
    assert last["stop"] is True and last["verdict"] == "QA_FINDINGS" and last["items"] == []  # round one's finding still stands


def test_a_run_whose_tests_never_ran_is_incomplete_not_passed(tmp_git_repo, fake_task_input, qa_run_env):
    """Run e4af50d7 tested a tree with no code: every test failed before it reached the service, the lead
    rightly rejected them all, and the verdict was QA_PASSED with 0 tests passed."""
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    run = "qa-nothing-0001"
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId=run, flow="qa")).output_data
    work = setup["workdir"]
    qa_run_env.qa_prepare(fake_task_input(workdir=work, runId=run, repoPath=repo, plan={"structured": _SH_PLAN}, suites="auto",
                                          base=setup["base"]))
    measured = {"results": [{"id": "c1/t", "suite": "functional", "status": "confirmed", "runs": [{"exitCode": 1}] * 5, "result": "fail"}]}
    review = {"structured": {"done": True, "assessment": "Nothing could be tested.", "risks": [], "items": [],
                             "rulings": [{"test": "c1/t", "ruling": "rejected", "why": "it failed before any request"}]}}
    out = qa_run_env.qa_round(fake_task_input(evaluation=review, measure=measured, workdir=work, runId=run, round=1, maxRounds=1,
                                              ceilingUsd=40, base=setup["base"])).output_data
    assert out["verdict"] == "QA_INCOMPLETE" and out["report"].startswith("QA_INCOMPLETE: no findings; 0 test(s) passed")
    assert {"suite": "functional", "blocked": True, "why": "none of its 1 test(s) could be run or stood"} in out["qa"]["suitesNotRun"]


def test_a_commit_with_no_file_is_not_planned_against(tmp_path, fake_task_input, qa_run_env):
    from swarm.tasks import swarm_setup
    repo = tmp_path / "empty"
    git.ensure_ready(str(repo))  # a repository with one empty commit and no file anywhere
    setup = swarm_setup(fake_task_input(repoPath=str(repo), description="Test it", runId="qa-empty-00001", flow="qa")).output_data
    out = qa_run_env.qa_prepare(fake_task_input(workdir=setup["workdir"], runId="qa-empty-00001", repoPath=str(repo),
                                                plan={"structured": _SH_PLAN}, suites="auto", base=setup["base"])).output_data
    assert out["items"] == [] and out["hasWork"] == "false"
    assert "the commit under test holds no file" in next(n for n in out["notRun"] if n["suite"] == "functional")["why"]


def test_a_source_charter_can_run_with_an_unusable_app_recipe_from_an_earlier_plan(tmp_git_repo, fake_task_input, qa_run_env):
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    run = "qa-source-0001"
    setup = swarm_setup(fake_task_input(repoPath=repo, runId=run, flow="qa")).output_data
    plan = {**_SH_PLAN, "app": {**_SH_PLAN["app"], "kind": "source", "prepare": ["false"], "start": "false",
                                "url": "http://localhost:{PORT}", "services": {"start": "false"}}}
    task = qa_run_env.qa_prepare(fake_task_input(workdir=setup["workdir"], runId=run, repoPath=repo,
                                                 plan={"structured": plan}, suites="functional", base=setup["base"]))
    assert task.output_data["suites"] == ["functional"] and task.output_data["items"]
    config = json.loads(Path(setup["workdir"], qa.APP_FILE).read_text())
    assert config["prepare"] == [] and config["start"] == "" and config["services"] == {}


def test_an_app_that_cannot_be_prepared_is_reported_not_run_by_the_command_that_failed(tmp_git_repo, fake_task_input, qa_run_env):
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId="qa-noprep-0001", flow="qa")).output_data
    plan = {**_SH_PLAN, "app": {**_SH_PLAN["app"], "prepare": ["sh -c 'echo no such registry >&2; exit 7'"]}}
    out = qa_run_env.qa_prepare(fake_task_input(workdir=setup["workdir"], runId="qa-noprep-0001", repoPath=repo,
                                                plan={"structured": plan}, suites="auto", base=setup["base"])).output_data
    blocked = next(n for n in out["notRun"] if n["suite"] == "functional")
    assert out["items"] == [] and out["hasWork"] == "false" and blocked["blocked"] is True
    assert "the app could not be prepared" in blocked["why"] and "exited 7" in blocked["why"] and "no such registry" in blocked["why"]
    # The run still reports, without a lead reviewing nothing (qa.json's default branch).
    done = qa_run_env.qa_round(fake_task_input(evaluation={}, measure={}, workdir=setup["workdir"], runId="qa-noprep-0001",
                                               round=0, maxRounds=0, ceilingUsd=40, base=setup["base"])).output_data
    assert done["verdict"] == "QA_INCOMPLETE" and done["stop"] is True
    assert "**functional**: the app could not be prepared" in open(os.path.join(setup["workdir"], ".cc/qa/report.md")).read()


def test_a_suite_whose_tool_cannot_be_had_is_named_not_run(tmp_git_repo, fake_task_input, qa_run_env, monkeypatch):
    from common import qa_tools
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId="qa-notool-0001", flow="qa")).output_data
    monkeypatch.setattr(qa_tools, "ensure", lambda suites, **k: {"blocked": {"functional": "npm could not install fast-check into the harness's cache"},
                                                                  "notes": [], "loadTool": ""})
    out = qa_run_env.qa_prepare(fake_task_input(workdir=setup["workdir"], runId="qa-notool-0001", repoPath=repo,
                                                plan={"structured": _SH_PLAN}, suites="auto", base=setup["base"])).output_data
    assert out["suites"] == [] and {"suite": "functional", "why": "npm could not install fast-check into the harness's cache",
                                    "blocked": True} in out["notRun"]


# ─────────────────────────────── the workflow ─────────────────────────────────
def _tasks(tasks):
    for t in tasks:
        yield t
        for key in ("loopOver", "defaultCase"):
            yield from _tasks(t.get(key) or [])
        for case in (t.get("decisionCases") or {}).values():
            yield from _tasks(case)


def test_qa_is_its_own_workflow_built_from_the_swarms_tasks():
    wf = json.load(open(os.path.join(WF, "qa.json")))
    by_ref = {t["taskReferenceName"]: t for t in _tasks(wf["tasks"])}
    assert wf["version"] == 1 and wf["failureWorkflow"] == "run_retrospective" and wf["timeoutSeconds"] == 0
    # The swarm's own tasks, by the reference names the retrospective, the timings and the console read.
    assert {r: by_ref[r]["name"] for r in ("intake", "setup", "dispatch", "fold", "permissions", "finish")} == {
        "intake": "swarm_intake", "setup": "swarm_setup", "dispatch": "swarm_dispatch", "fold": "swarm_round",
        "permissions": "swarm_permissions", "finish": "swarm_finish"}
    assert {r: by_ref[r]["name"] for r in ("prepare", "measure", "decide", "report_only")} == {
        "prepare": "qa_prepare", "measure": "qa_measure", "decide": "qa_round", "report_only": "qa_round"}
    # Every harness run of a test is a task of its own: the kept tests' runs, the runs of each round's tests and the
    # load runs are dynamic forks a planning step returns, each followed by its join and a fold (swarm/qa_runs.py).
    top = [t["taskReferenceName"] for t in wf["tasks"]]
    assert top[top.index("prepare"):top.index("seed_round")] == [
        "prepare", "kept_runs", "kept_runs_join", "kept_again", "kept_again_runs", "kept_again_join", "kept"]
    loop = [t["taskReferenceName"] for t in by_ref["rounds"]["loopOver"]]
    assert loop[loop.index("measure_plan"):loop.index("measure") + 1] == [
        "measure_plan", "measure_runs", "measure_runs_join", "measure_load", "measure_load_join", "measure"]
    forks = {r: by_ref[r]["inputParameters"]["dynamicTasks"] for r in ("kept_runs", "kept_again_runs", "measure_runs", "measure_load")}
    assert forks == {"kept_runs": "${prepare.output.keptTasks}", "kept_again_runs": "${kept_again.output.againTasks}",
                     "measure_runs": "${measure_plan.output.runTasks}", "measure_load": "${measure_plan.output.perfTasks}"}
    assert by_ref["measure"]["inputParameters"]["measurement"] == "${measure_plan.output.measurement}"
    assert by_ref["kept"]["inputParameters"]["keptRun"] == by_ref["kept_again"]["inputParameters"]["keptRun"] == "${prepare.output.keptRun}"
    # What reads the measurement reads the fold, by the reference it always had.
    assert by_ref["decide"]["inputParameters"]["measure"] == "${measure.output}"
    assert by_ref["evaluate"]["inputParameters"]["promptContext"]["measurement"] == "${measure.output.brief}"
    assert by_ref["setup"]["inputParameters"]["flow"] == "qa"
    assert by_ref["plan"]["inputParameters"]["schema"] == qa.PLAN_SCHEMA  # the one schema, not a second copy
    assert by_ref["plan"]["inputParameters"]["tools"] == ["Read", "Grep", "Glob"]  # the lead reads and plans; it writes nothing
    assert by_ref["retrospective"]["type"] == "START_WORKFLOW"
    assert by_ref["retrospective"]["inputParameters"]["startWorkflow"]["input"]["verdict"] == "${workflow.variables.verdict}"
    # Never part of a build, and a build is never part of it.
    assert not [t for t in _tasks(wf["tasks"]) if t.get("type") == "SUB_WORKFLOW"]
    swarm = open(os.path.join(WF, "swarm.json")).read()
    assert '"qa"' not in swarm and "qa_" not in swarm
    assert '"WAIT"' not in open(os.path.join(WF, "qa.json")).read()


# ─────────────────────────────── the retrospective ────────────────────────────
def test_a_qa_runs_retrospective_reads_what_the_team_found_and_asks_for_two_kinds_of_learning(tmp_path, monkeypatch):
    """A QA run ends with the same retrospective a build does. Its evidence carries what QA did, and the prompt
    asks for what the next QA run should know about testing this code and for one building rule per class of
    defect found, so later BUILD runs read what QA learned."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, retrospective as retro
    run = "qa-retro-0001"
    bb.post_fact(run, "harness", "qa_plan", {
        "suitesRun": ["functional", "chaos"], "suitesNotRun": [{"suite": "visual", "why": "npm could not install pixelmatch", "blocked": True}],
        "risks": [{"id": "flush", "class": "partial-failure", "risk": "high", "hypothesis": "acknowledged before written"}],
        "charters": [{"id": "suite-functional", "title": "Functional suite", "from": "suite"}], "notes": ["the plan named wrk"],
        "app": {"start": "node server.js"}, "kept": {"count": 0, "failed": 0}, "target": ""})
    finding = {"id": "risk-flush/kill-after-ack", "suite": "chaos", "technique": "fault-step", "status": "confirmed", "runsText": "5 of 5 runs",
               "round": 2, "requirement": "every acknowledged note survives a crash", "observed": "5 of 5 lost",
               "minimal": "one POST, kill, restart", "rootCause": {"file": "server.js", "line": 41, "why": "save() only sets a flag"},
               "challenge": "read the timer", "ruling": ""}
    bb.post_fact(run, "harness", "qa_round", {"round": 1, "results": [{"id": "suite-functional/r6", "status": "passed"}],
                                              "next": [{"id": "risk-flush", "title": "save: partial-failure", "from": "untried-risk"}]})
    bb.post_fact(run, "harness", "qa_round", {"round": 2, "results": [finding, {"id": "x/bad", "status": "unrunnable", "problem": "its command cannot be run"}], "next": []})
    bb.post_fact(run, "harness", "qa_measure", {"round": 2, "signals": ["suite-functional/r9: open files grew from 40 to 900 while the test ran"]})
    ev = retro.evidence(run, {"status": "COMPLETED", "output": {"verdict": "QA_FINDINGS", "report": "QA_FINDINGS: 1 confirmed"}})
    q = ev["qa"]
    assert ev["verdict"] == "QA_FINDINGS" and retro.happened(ev)
    assert q["findings"][0]["technique"] == "fault-step" and q["findings"][0]["rootCause"]["line"] == 41
    assert q["chartersAddedByLaterRounds"] == [{"id": "risk-flush", "title": "save: partial-failure", "from": "untried-risk"}]
    assert q["testsThatWereWrong"] == [{"id": "x/bad", "status": "unrunnable", "why": "its command cannot be run"}]
    assert q["testsPassed"] == 1 and q["suitesNotRun"][0]["suite"] == "visual" and "open files grew" in q["signalsOnPassingTests"][0]
    ctx = retro.prompt_context(ev, languages=["javascript"], host_name="workstation")
    assert "THIS WAS A QA RUN" in ctx["qaSection"] and "About BUILDING" in ctx["qaSection"] and "About TESTING" in ctx["qaSection"]
    # A build run's evidence and prompt are unchanged.
    build = retro.evidence("build-0001", {"status": "COMPLETED", "output": {"verdict": "DELIVERED"}})
    assert "qa" not in build and retro.prompt_context(build, languages=[], host_name="h")["qaSection"] == ""
    assert "{{qaSection}}" in open(os.path.join(os.path.dirname(WF), "defaults", "prompts", "retrospective.md")).read()


def test_a_qa_run_that_missed_its_retrospective_is_caught_up_like_a_build(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import retrospective as retro
    rows = [{"workflowId": "q1", "status": "TERMINATED", "workflowType": "qa"}, {"workflowId": "s1", "status": "COMPLETED", "workflowType": "swarm"},
            {"workflowId": "p1", "status": "COMPLETED", "workflowType": "pr_review"}, {"workflowId": "q2", "status": "RUNNING", "workflowType": "qa"}]
    assert retro.needing_retrospective(rows, lambda wid: False) == ["q1", "s1"]
    from swarm import retro as retro_tasks
    asked = []
    monkeypatch.setattr(retro_tasks.conductor_config, "api", lambda method, path, *a, **k: asked.append(path) or {"results": []})
    retro_tasks.catch_up(current="x")
    assert "workflowType%20IN%20%28swarm%2Cqa%2Cproduct%2Cdeploy%29" in asked[0]


# ───────────────── what the first live run found (run e4af50d7) ───────────────
def test_a_folder_that_was_never_committed_is_tested_as_it_is(tmp_path, fake_task_input, qa_run_env):
    """The run's first step makes a plain folder a repository with an EMPTY first commit and leaves its files
    as they were, so the clone of such a folder held no code: every tester reported "there is no code under
    test in this tree"."""
    from swarm.memory import repo_memory_read
    from swarm.tasks import swarm_setup
    repo = tmp_path / "prototype"
    (repo / "src").mkdir(parents=True)
    (repo / "app.sh").write_text("echo 404\n")
    (repo / "src/lib.sh").write_text("true\n")
    (repo / ".gitignore").write_text("data/\n")
    (repo / "data").mkdir()
    (repo / "data/state.json").write_text("{}")
    repo_memory_read(fake_task_input(repoPath=str(repo), runId="qa-folder-0001"))
    assert git.git(str(repo), "ls-files").stdout.strip() == ""  # nothing committed, as the first step leaves it
    setup = swarm_setup(fake_task_input(repoPath=str(repo), description="Test it", runId="qa-folder-0001", flow="qa")).output_data
    work = setup["workdir"]
    assert sorted(git.git(work, "ls-files").stdout.split()) == [".gitignore", "app.sh", "src/lib.sh"]  # not what it ignores
    assert setup["base"] == git.head(work) and "never committed" in git.git(work, "log", "-1", "--format=%s").stdout
    out = qa_run_env.qa_prepare(fake_task_input(workdir=work, runId="qa-folder-0001", repoPath=str(repo),
                                                plan={"structured": _SH_PLAN}, suites="auto", base=setup["base"])).output_data
    assert any("nothing was committed" in n and "3 file(s) were tested as they are" in n for n in out["notes"])
    assert os.path.isfile(os.path.join(work, ".cc-cache/qa-base/app.sh"))
    # The source folder is untouched: its files are still uncommitted there.
    assert git.git(str(repo), "ls-files").stdout.strip() == "" and (repo / "app.sh").read_text() == "echo 404\n"


def test_uncommitted_changes_in_a_repository_are_named_as_not_tested(tmp_git_repo, fake_task_input, qa_run_env):
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    (tmp_git_repo / "app.sh").write_text("echo 200\n")      # work in progress: not in the commit
    (tmp_git_repo / "new.sh").write_text("true\n")
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId="qa-dirty-0001", flow="qa")).output_data
    out = qa_run_env.qa_prepare(fake_task_input(workdir=setup["workdir"], runId="qa-dirty-0001", repoPath=repo,
                                                plan={"structured": _SH_PLAN}, suites="auto", base=setup["base"])).output_data
    note = next(n for n in out["notes"] if "NOT tested" in n)
    assert "2 uncommitted file(s)" in note and "app.sh" in note and "new.sh" in note
    assert open(os.path.join(setup["workdir"], ".cc-cache/qa-base/app.sh")).read() == "echo 404\n"  # the commit


def test_the_snapshot_holds_no_git_folder_and_is_built_again_when_a_session_changed_it(tmp_git_repo, fake_task_input, qa_run_env):
    """An agent's sandbox refuses to write `.git/config` anywhere, so no tester could copy a snapshot that had
    one: the runner failed before any test ran. And a session can write anywhere in the tree, the snapshot
    included."""
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId="qa-snap-0001", flow="qa")).output_data
    work = setup["workdir"]
    qa_run_env.qa_prepare(fake_task_input(workdir=work, runId="qa-snap-0001", repoPath=repo, plan={"structured": _SH_PLAN},
                                          suites="auto", base=setup["base"]))
    base = os.path.join(work, ".cc-cache/qa-base")
    assert os.path.isfile(os.path.join(base, "app.sh")) and not os.path.exists(os.path.join(base, ".git"))
    env = check_execution.inherited_environment({})
    assert qa_run_env.check_base(work, env) == ""
    open(os.path.join(base, "app.sh"), "w").write("echo 200\n")  # a tester "fixes" the snapshot
    note = qa_run_env.check_base(work, env)
    assert "had been changed and was built again: app.sh" in note
    assert open(os.path.join(base, "app.sh")).read() == "echo 404\n" and qa_run_env.check_base(work, env) == ""


def test_a_copy_leaves_out_what_a_sandbox_protects_and_fails_on_anything_else(tmp_path, monkeypatch, capsys):
    import shutil
    from common import qa_run
    src = tmp_path / "base"
    (src / ".claude").mkdir(parents=True)
    monkeypatch.setattr(qa_run.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 1})())  # no copy-on-write here

    def denied(paths):
        def copytree(_src, dst, **_k):
            os.makedirs(dst)
            raise shutil.Error([(str(src / p), str(tmp_path / "dst" / p), "[Errno 1] Operation not permitted") for p in paths])
        return copytree
    monkeypatch.setattr(qa_run.shutil, "copytree", denied([".claude/settings.json", "sub/.git/config"]))
    qa_run.copy_tree(str(src), str(tmp_path / "dst"))
    assert "2 file(s) under .git, .claude, .codex, .gemini were not copied" in capsys.readouterr().err
    monkeypatch.setattr(qa_run.shutil, "copytree", denied(["server.js"]))
    with pytest.raises(OSError, match="the snapshot could not be copied: .*server.js"):
        qa_run.copy_tree(str(src), str(tmp_path / "dst2"))


def test_the_coverage_map_names_the_code_no_test_has_run_error_handling_first():
    source = ("function save(note) {\n"            # 1
              "  store[note.id] = note;\n"          # 2
              "}\n"                                 # 3
              "function load(id) {\n"               # 4
              "  if (!store[id]) {\n"               # 5
              "    throw new Error('missing');\n"   # 6
              "  }\n"                               # 7
              "  return store[id];\n"               # 8
              "}\n"                                 # 9
              "function purge() {\n"                # 10
              "  store = {};\n"                     # 11
              "}\n")                                # 12
    at = source.index
    def report(*ranges):
        return {"result": [{"url": "file:///w/.cc-cache/qa-runs/t-1/app.js", "functions": [{"ranges": [
            {"startOffset": a, "endOffset": b, "count": n} for a, b, n in ranges]}]},
            {"url": "node:internal/x", "functions": [{"ranges": [{"startOffset": 0, "endOffset": 5, "count": 0}]}]}]}
    rel_of = lambda url: "app.js" if url.endswith("/app.js") else ""  # noqa: E731
    read = lambda rel: source  # noqa: E731
    whole = (0, len(source), 1)
    # Run one called load() on a note that exists: save, the throw and purge never ran.
    one = qa.uncovered_lines(report(whole, (at("function save"), at("function load"), 0),
                                    (at("{\n    throw"), at("  return store"), 0), (at("function purge"), len(source), 0)), rel_of, read)
    assert one == {"app.js": {1, 2, 6, 10, 11}}
    # Run two called save(): a line leaves the map the first time any test runs it.
    two = qa.uncovered_lines(report(whole, (at("function load"), at("function purge"), 0), (at("function purge"), len(source), 0)), rel_of, read)
    state = qa.merge_uncovered(qa.merge_uncovered({}, [one]), [two])
    assert state == {"app.js": [6, 10, 11]}
    assert qa.coverage_gaps(state, read) == ["app.js:6: throw new Error('missing');", "app.js:10-11: function purge() {"]


# ─────────────────────────────── tools and targets ────────────────────────────
def test_the_harness_installs_k6_into_its_own_cache_only_when_the_archive_is_the_published_one(tmp_path, monkeypatch):
    import hashlib
    import io
    import platform
    import zipfile
    from common import qa_tools
    monkeypatch.setattr(qa_tools, "TOOLS", str(tmp_path / "tools"))
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("k6-v2.4.0-macos-arm64/k6", "#!/bin/sh\necho k6\n")
        z.writestr("k6-v2.4.0-macos-arm64/README", "x")
    archive = buf.getvalue()
    asked = []
    fetch = lambda url: asked.append(url) or archive  # noqa: E731
    # Not the archive the release published: nothing is unpacked.
    assert qa_tools.install_k6(fetch=fetch) == "" and not os.path.exists(qa_tools.k6_path())
    assert asked == ["https://github.com/grafana/k6/releases/download/v2.4.0/k6-v2.4.0-macos-arm64.zip"]
    monkeypatch.setitem(qa_tools.K6_ARCHIVES, ("Darwin", "arm64"), ("macos-arm64.zip", hashlib.sha256(archive).hexdigest()))
    path = qa_tools.install_k6(fetch=fetch)
    assert path == qa_tools.k6_path() and os.access(path, os.X_OK) and str(tmp_path) in path  # the cache, never system-wide
    assert qa_tools.install_k6(fetch=lambda url: pytest.fail("downloaded again")) == path
    monkeypatch.setattr(qa_tools.shutil, "which", lambda name: None)
    assert qa_tools.load_tools()["k6"] == path
    monkeypatch.setattr(platform, "machine", lambda: "riscv64")
    monkeypatch.setattr(qa_tools, "TOOLS", str(tmp_path / "other"))
    assert qa_tools.install_k6(fetch=fetch) == ""  # no release archive for this platform


def test_a_plan_that_names_wrk_on_a_host_without_it_asks_an_approver_and_a_deny_falls_back(tmp_git_repo, fake_task_input, qa_run_env, monkeypatch):
    import threading
    import time
    import common.progress as progress
    from common import permissions, qa_tools
    from swarm import approval
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    run = "qa-wrk-000001"
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId=run, flow="qa")).output_data
    monkeypatch.setattr(qa_tools, "ensure", lambda suites, **k: {"blocked": {}, "notes": [], "loadTool": "k6", "ask": "wrk"})
    monkeypatch.setattr(progress.ProgressReporter, "start", lambda self: self)
    monkeypatch.setattr(progress.ProgressReporter, "stop", lambda self: None)
    monkeypatch.setattr(progress.ProgressReporter, "ended", lambda self: False)
    monkeypatch.setattr(approval, "POLL_S", 0.05)

    def deny_soon():
        for _ in range(200):
            waiting = permissions.pending(run)
            if waiting:
                permissions.decide(run, waiting[0]["id"], "deny", by="human:a@b", note="no system installs here")
                return
            time.sleep(0.02)
    threading.Thread(target=deny_soon).start()
    plan = {**_SH_PLAN, "performance": {**_SH_PLAN["performance"], "tool": "wrk"}}
    out = qa_run_env.qa_prepare(fake_task_input(workdir=setup["workdir"], runId=run, repoPath=repo, plan={"structured": plan},
                                                suites="auto", base=setup["base"])).output_data
    asked = list(permissions.requests(run).values())
    assert len(asked) == 1 and asked[0]["kind"] == "decision" and "wrk" in asked[0]["target"] and "brew install wrk" in asked[0]["why"]
    assert any("an approver denied installing it" in n and "the load tests use k6" in n for n in out["notes"])


def test_the_target_a_person_named_is_allowed_for_the_runs_sessions_and_no_other_host(tmp_git_repo, fake_task_input, qa_run_env):
    from common import permissions
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    run = "qa-target-00001"
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId=run, flow="qa")).output_data
    out = qa_run_env.qa_prepare(fake_task_input(workdir=setup["workdir"], runId=run, repoPath=repo, plan={"structured": _SH_PLAN},
                                                suites="auto", targetUrl="https://staging.example.com/app", base=setup["base"])).output_data
    assert "staging.example.com" in permissions.grants(run)["allowedDomains"]
    assert permissions.pending(run) == [] and out["suites"] == ["functional"]
    # Against a target there is no snapshot to build and only the routine suite charters run.
    assert not os.path.exists(os.path.join(setup["workdir"], ".cc-cache/qa-base")) and [c["id"] for c in out["items"]] == ["suite-functional"]
    assert json.load(open(os.path.join(setup["workdir"], ".cc/qa/app.json")))["targetUrl"] == "https://staging.example.com/app"


def test_a_load_tests_numbers_become_the_baseline_on_this_machine_and_baselines_are_capped(tmp_path, qa_run_env, monkeypatch):
    work = str(tmp_path)
    numbers = {"p50_ms": 2, "p95_ms": 5, "p99_ms": 9, "rps": 900, "error_rate": 0}
    results = [{"id": "suite-performance/list", "performance": {"numbers": numbers}}, {"id": "x/plain"}]
    assert qa_run_env._perf_baselines(work, results, False, host="workstation") == ["performance baseline recorded for suite-performance/list on workstation"]
    assert qa_run_env._perf_baselines(work, results, False, host="workstation") == []  # kept: the next run compares with it
    assert json.load(open(os.path.join(work, ".cc/qa/baselines/perf.json")))["suite-performance/list"] == {"host": "workstation", "numbers": numbers}
    assert len(qa_run_env._perf_baselines(work, results, True, host="workstation")) == 1   # the person accepts the current speed
    assert len(qa_run_env._perf_baselines(work, results, False, host="other")) == 1   # another machine: its own baseline
    # Visual baselines are committed, so they are capped.
    monkeypatch.setattr(qa_run_env, "MAX_BASELINE_BYTES", 1000)
    new = os.path.join(work, ".cc-cache/qa-baselines-new/visual")
    os.makedirs(new)
    open(os.path.join(new, "a.png"), "wb").write(b"x" * 600)
    open(os.path.join(new, "b.png"), "wb").write(b"x" * 600)
    notes = qa_run_env._harvest(work, False, first_round=True)
    assert notes == ["baseline recorded: visual/a.png", "baseline NOT recorded: visual/b.png (the baselines would pass 0 MB)"]
    assert os.listdir(os.path.join(work, ".cc/qa/baselines/visual")) == ["a.png"]


# ─────────── what a session did to the tree, against where it started ─────────
def test_a_sessions_file_changes_are_against_the_tree_it_started_in():
    """In a shared tree nothing is committed until the round ends, so git's letter is against the last commit:
    a file a teammate created an hour ago and this session edited read "A", and a file this session deleted
    that a teammate had created did not show as deleted."""
    from coding_agent.tasks import _session_codes
    before = {"teammate-new.css": ("file", b"a", 0o644), "half-done.js": ("file", b"x", 0o644), "gone-before.txt": ("absent", None, 0)}
    after = {"teammate-new.css": ("file", b"ab", 0o644), "half-done.js": ("absent", None, 0), "gone-before.txt": ("file", b"back", 0o644)}
    codes = {"teammate-new.css": "A", "gone-before.txt": "M", "mine.css": "A", "old.css": "D", "app.js": "M"}
    assert _session_codes(["teammate-new.css", "half-done.js", "gone-before.txt", "mine.css", "old.css", "app.js"], before, after, codes) == {
        "teammate-new.css": "M",    # it existed, uncommitted, when the session started: this session updated it
        "half-done.js": "D",        # a teammate's uncommitted file this session removed
        "gone-before.txt": "A",     # deleted before the session, created again by it
        "mine.css": "A", "old.css": "D", "app.js": "M"}  # clean at the start: git's letter says it


def test_an_items_report_carries_what_its_agent_and_its_reviewer_did_to_the_tree(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb
    from swarm import tasks as st
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    item = {"id": "web-css", "title": "t", "brief": "b", "kind": "ui", "rung": 0, "dependsOn": []}
    st.swarm_item_release(fake_task_input(
        item=item, round=1, runId="run-changes", workdir=work, rung=0, maxRung=2, reviewRung=0,
        work={"status": "success", "structured": {"summary": "styled", "done": True, "files": ["web/theme.css"]},
              "fileChanges": [{"path": "web/theme.css", "status": "A"}, {"path": "web/legacy.css", "status": "D"},
                              {"path": ".cc-cache/npm/x", "status": "A"}]},
        review={"status": "success", "structured": {"accepted": True, "notes": "ok", "fixed": ["web/index.html"]},
                "fileChanges": [{"path": "web/index.html", "status": "M"}]}))
    report = [f["data"] for f in bb.read_facts("run-changes", kind=st.REPORT_KIND)][-1]
    assert report["changes"] == [{"path": "web/theme.css", "status": "A"}, {"path": "web/legacy.css", "status": "D"}]  # not the harness's own folders
    assert report["reviewChanges"] == [{"path": "web/index.html", "status": "M"}]


def test_a_charter_is_never_sent_back_to_a_tester(tmp_path, monkeypatch, fake_task_input):
    """What a charter is worth is its tests, each judged by the harness's own runs. Sending the whole charter back
    for every objection of its challenger cost a session each: six charters became 13 sessions, $43 and one test
    (QA run 2d73070d), and sixteen charters ran 30% past a $30 ceiling (13b989f8). What the challenger asked for
    goes to the lead, and the charter is done on the board."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, budget_gate
    from swarm import tasks as st
    work = str(tmp_path / "clone")
    git.ensure_ready(work)
    result = {"summary": "s", "done": True, "files": [], "hypothesis": "open", "tried": ["one thing"], "tests": [], "candidates": []}
    review = {"accepted": False, "notes": "it stopped at the first green run", "fixed": [], "verdicts": [], "survivors": []}

    def release(run, ceiling):
        bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 1, "items": [_charter()], "deps": {}, "width": 4})
        bb.post_fact(run, "harness", st.CLAIM_KIND, {"round": 1, "item": "lost-update"})
        return st.swarm_item_release(fake_task_input(item=_charter(), round=1, runId=run, workdir=work, rung=1, maxRung=2, reviewRung=1,
                                                     ceilingUsd=ceiling, work={"status": "success", "structured": result},
                                                     review={"status": "success", "structured": review})).output_data
    bb.post_fact("qa-under", "agent:x", budget_gate.SPEND_KIND, {"usd": 12.0, "author": "agent:x"})
    under = release("qa-under", 30)
    assert under["accepted"] is False and under["again"] is False   # with money left, too
    from common import team_board
    state = [f["data"] for f in bb.read_facts("qa-under", kind="state") if f["data"].get("item") == "lost-update"][-1]
    assert state["state"] == team_board.DONE and "its challenger: it stopped at the first green run" in state["reason"]
    bb.post_fact("qa-over", "agent:x", budget_gate.SPEND_KIND, {"usd": 31.5, "author": "agent:x"})
    over = release("qa-over", 30)
    assert over["accepted"] is False and over["again"] is False  # its report stands; the lead's review sees it


def _read_report(work: str) -> dict:
    with open(os.path.join(work, ".cc", "qa", "report.json"), encoding="utf-8") as fh:
        return json.load(fh)


# ─────────────────────────────── the ceiling holds ────────────────────────────
def test_a_round_takes_on_only_the_charters_its_share_of_the_ceiling_pays_for():
    """The first full runs planned sixteen charters under ceilings of $30 and $40: each session's share was about
    a dollar, the stronger models needed more, and the runs spent $45 and $86."""
    assert qa.round_budget(40, 0, 1) == 40 and qa.round_budget(60, 0, 3) == 20 and qa.round_budget(60, 50, 2) == 5
    assert qa.round_budget(40, 55, 2) == 0
    items = ([{"id": f"suite-{s}", "from": "suite", "risk": "low"} for s in ("functional", "browser", "chaos")]
             + [{"id": "low-1", "from": "plan", "risk": "low"}, {"id": "high-1", "from": "plan", "risk": "high"},
                {"id": "medium-1", "from": "plan", "risk": "medium"}, {"id": "high-2", "from": "untried-risk", "risk": "high"}])
    now, later = qa.fit(items, 30)   # five charters at two sessions of $3 each
    assert [c["id"] for c in now] == ["suite-functional", "suite-browser", "suite-chaos", "high-1", "high-2"]  # suites, then the highest risks
    assert [c["id"] for c in later] == ["low-1", "medium-1"]
    # With no ceiling everything runs.
    assert qa.fit(items, 0) == (items, [])


def test_charters_that_waited_run_in_a_later_round_and_are_named_when_they_never_do(tmp_git_repo, fake_task_input, qa_run_env):
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    run = "qa-budget-00001"
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId=run, flow="qa")).output_data
    work = setup["workdir"]
    plan = {**_SH_PLAN, "items": [{"id": f"hunt {n}", "title": "t", "brief": "b", "risk": "high" if n < 2 else "medium",
                                   "risks": [], "suites": ["functional"], "techniques": ["race"], "dependsOn": []} for n in range(5)]}
    # $36 over two rounds: $18 for round one, which pays for three charters.
    out = qa_run_env.qa_prepare(fake_task_input(workdir=work, runId=run, repoPath=repo, plan={"structured": plan}, suites="auto",
                                                base=setup["base"], ceilingUsd=36, maxRounds=2)).output_data
    assert [c["id"] for c in out["items"]] == ["suite-functional", "hunt-0", "hunt-1"] and out["roundCeiling"] == 18
    assert len(out["deferred"]) == 5 and any("wait for a later round" in n and "pays for 3" in n for n in out["notes"])
    review = {"structured": {"done": True, "assessment": "ok", "rulings": [], "defects": [], "risks": [], "items": []}}
    one = qa_run_env.qa_round(fake_task_input(evaluation=review, measure={"results": []}, workdir=work, runId=run, round=1,
                                              maxRounds=2, ceilingUsd=36, base=setup["base"])).output_data
    # The lead is done, and charters are still waiting: the run goes on with them, within what is left.
    assert one["stop"] is False and one["roundCeiling"] == 36 and len(one["items"]) == 5
    # A round that is not the last says the same about a suite with no result: never "passed" over nothing run.
    assert one["verdict"] == "QA_INCOMPLETE" and "so far (round 1)" in json.dumps(_read_report(work)["suitesNotRun"])
    assert {c["id"] for c in one["items"]} >= {"hunt-2", "hunt-3", "hunt-4"}
    two = qa_run_env.qa_round(fake_task_input(evaluation=review, measure={"results": []}, workdir=work, runId=run, round=2,
                                              maxRounds=2, ceilingUsd=36, base=setup["base"])).output_data
    assert two["stop"] is True and two["items"] == [] and two["roundCeiling"] == 0
    wf = json.load(open(os.path.join(WF, "qa.json")))
    refs = {t["taskReferenceName"]: t for t in _tasks(wf["tasks"])}
    assert refs["dispatch"]["inputParameters"]["ceilingUsd"] == "${workflow.variables.roundCeiling}"
    assert refs["seed_round"]["inputParameters"]["roundCeiling"] == "${prepare.output.roundCeiling}"
    assert refs["next"]["inputParameters"]["roundCeiling"] == "${decide.output.roundCeiling}"


# ───────────────── what QA run 08c62d40 (a compose-started app) showed ─────────────────
def test_a_reworked_charters_tests_are_those_of_all_its_attempts(tmp_path, monkeypatch):
    """A charter reported a test on attempt 2 and nothing on attempt 3 (its session ran out of its cap). Taking
    each charter's last report dropped four of the run's six tests: "its charters returned no test"."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb
    from swarm import qa as qa_tasks, tasks as st
    run = "qa-merge-0001"
    def post(attempt, tests, **more):
        bb.post_fact(run, "harness", st.REPORT_KIND, {"round": 1, "item": "suite-functional", "flow": "qa", "kind": "qa-functional",
                                                     "attempt": attempt, "tests": tests, **more})
    post(1, [{"id": "a", "command": "node a.mjs", "result": "pass"}], survivors=["s1"])
    post(2, [{"id": "a", "command": "node a2.mjs", "result": "fail"}, {"id": "b", "command": "node b.mjs", "result": "fail"}],
         verdicts=[{"test": "b", "verdict": "stands"}], survivors=["s1", "s2"])
    post(3, [])
    (merged,) = qa_tasks._round_reports(run, 1)
    assert {t["id"]: t["command"] for t in merged["tests"]} == {"a": "node a2.mjs", "b": "node b.mjs"}  # the newest of each
    assert merged["verdicts"] == [{"test": "b", "verdict": "stands"}] and merged["survivors"] == ["s1", "s2"]


@pytest.mark.parametrize("reported, inner", [
    (".cc-cache/bin/qa-run -- node .cc/qa/tests/c/t.mjs", "node .cc/qa/tests/c/t.mjs"),
    (".cc-cache/bin/qa-run --label perf --result .cc-cache/r.json -- node t.mjs", "node t.mjs"),
    ("qa-run --seconds 30 -- sh t.sh", "sh t.sh"),
    ("node .cc/qa/tests/c/t.mjs", "node .cc/qa/tests/c/t.mjs"),
])
def test_a_tests_command_is_what_runs_inside_the_copy(reported, inner):
    """Both tests the harness ran in that run were reported with the runner in front; inside the copy there is no
    runner, and each died on "could not start '.cc-cache/bin/qa-run'"."""
    assert qa.inner_command(reported) == inner


def test_a_test_whose_app_never_started_is_not_run_and_never_a_finding():
    """Five runs that all end "the app did not start" are not a requirement failing five times."""
    not_run = [{"exitCode": 69, "stalled": False}] * 5
    assert qa.classify({"result": "fail"}, not_run) == "unrunnable"
    assert qa.classify({"result": "fail"}, [{"exitCode": 127, "stalled": False}]) == "unrunnable"
    mixed = [{"exitCode": 69, "stalled": False}, {"exitCode": 1, "stalled": False}, {"exitCode": 1, "stalled": False}]
    assert qa.classify({"result": "fail"}, mixed) == "confirmed" and qa.runs_text(mixed) == "2 of 2 runs"
    assert qa.classify({"result": "pass"}, [{"exitCode": 69, "stalled": False}, {"exitCode": 0, "stalled": False}]) == "passed"


def test_each_copy_is_a_compose_project_of_its_own_and_an_exclusive_app_runs_one_test_at_a_time(tmp_path):
    """Every copy of that app was compose project `harness` on fixed host ports: testers side by side stopped each
    other's database, and wrote into the volume the developer's own stack uses."""
    import subprocess, sys, threading, time
    from common import qa_run
    assert qa_run.project_name("/x/qa-runs/Challenge_Chat-a8e23ddc") == "qa-challenge-chat-a8e23ddc"
    assert "exclusive" in qa.PLAN_SCHEMA["properties"]["app"]["required"]
    root = tmp_path / "tree"
    (root / ".cc" / "qa").mkdir(parents=True)
    (root / ".cc-cache" / "qa-base").mkdir(parents=True)
    (root / ".cc" / "qa" / "app.json").write_text(json.dumps({"exclusive": True, "start": "node server.js", "stop": ""}))
    probe = ("import os, time; p = os.path.join(os.environ['QA_ROOT'], 'busy'); assert not os.path.exists(p), 'two at once';"
             "assert os.environ['FACTORY_VITE_CACHE_ROOT'] == os.path.join(os.environ['TMPDIR'], 'vite');"
             "open(p, 'w').close(); time.sleep(0.6); os.remove(p); print(os.environ['COMPOSE_PROJECT_NAME'])")
    outs = []
    def one(n):
        outs.append(subprocess.run([sys.executable, qa_run.__file__, "--label", f"t{n}", "--", sys.executable, "-c", probe],
                                   cwd=root, capture_output=True, text=True, env={**os.environ, "QA_ROOT": str(root)}))
    threads = [threading.Thread(target=one, args=(n,)) for n in range(3)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert [o.returncode for o in outs] == [0, 0, 0], [o.stderr[-300:] for o in outs]
    names = {o.stdout.strip().splitlines()[-1] for o in outs}
    assert len(names) == 3 and all(n.startswith("qa-t") for n in names)   # a project each
    assert os.listdir(root / ".cc-cache" / "qa-runs") == []                  # and no copy left behind


def test_an_app_whose_test_was_cut_off_is_not_left_running(tmp_path):
    """The kit starts an app in a process group of its own, so stopping a test does not reach it: the run ended
    with a database and a second Conductor still up. The runner ends the groups the kit recorded."""
    import subprocess, sys
    from common import qa_run
    root = tmp_path / "tree"
    (root / ".cc" / "qa").mkdir(parents=True)
    (root / ".cc-cache" / "qa-base").mkdir(parents=True)
    # A "test" that starts an app in its own group, records it as the kit does, and ends without stopping it.
    app = "import os,time; time.sleep(12); open(os.path.join(os.environ['QA_ROOT'],'app-finished'), 'w').close()"
    script = (f"import os, subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {app!r}], start_new_session=True);"
              "open(os.path.join(os.environ['QA_RUN_DIR'], '.cc-cache', 'qa-app-groups'), 'a').write(f'{p.pid}\\n');"
              "open(os.path.join(os.environ['QA_ROOT'], 'pid'), 'w').write(str(p.pid))")
    r = subprocess.run([sys.executable, qa_run.__file__, "--", sys.executable, "-c", script], cwd=root, capture_output=True,
                       text=True, env={**os.environ, "QA_ROOT": str(root)})
    assert r.returncode == 0, r.stderr
    assert not (root / 'app-finished').exists(), 'the runner waited for the background app to exit by itself'
    pid = int((root / "pid").read_text())
    with pytest.raises(OSError):
        os.killpg(pid, 0)   # the group is gone


# ───────────────── what QA run 2d73070d (the same app, after the first fixes) showed ─────────────────
def test_a_charters_tests_are_the_list_on_disk_whatever_its_sessions_last_message_said(tmp_path):
    """Five of six testers wrote and ran tests and were cut off at their cap, or ended on a reply to a teammate
    ("Acknowledged, no report changes are needed"): each reported no test, and the harness had one test to run."""
    work = tmp_path
    folder = work / ".cc" / "qa" / "tests" / "suite-visual"
    folder.mkdir(parents=True)
    listed = [{"id": "phone-nav", "suite": "visual", "file": ".cc/qa/tests/suite-visual/nav.mjs", "command": "node .cc/qa/tests/suite-visual/nav.mjs",
               "result": "fail", "requirement": "New chat is visible at 320px"}, {"id": "themes", "result": "pass", "command": "node t.mjs"}]
    (folder / "tests.json").write_text(json.dumps(listed))
    assert [t["id"] for t in qa.read_manifest(str(work), "suite-visual")] == ["phone-nav", "themes"]
    assert qa.read_manifest(str(work), "no-such-charter") == []
    (work / ".cc" / "qa" / "tests" / "broken").mkdir()
    (work / ".cc" / "qa" / "tests" / "broken" / "tests.json").write_text("{not json")
    assert qa.read_manifest(str(work), "broken") == []
    # No report at all (the session was cut off), and a last message with no tests: the list stands.
    for result in ({}, {"summary": "Acknowledged. No report changes are needed.", "tests": []}):
        extras = qa.report_extras(result, {"verdicts": [{"test": "phone-nav", "verdict": "stands"}]}, qa.read_manifest(str(work), "suite-visual"))
        assert [(t["id"], t["result"]) for t in extras["tests"]] == [("phone-nav", "fail"), ("themes", "pass")]
    # A report says more about a listed test, and may name one the list lacks.
    extras = qa.report_extras({"tests": [{"id": "phone-nav", "observed": "hidden at xs", "result": ""}, {"id": "late", "result": "pass"}]}, {},
                              qa.read_manifest(str(work), "suite-visual"))
    assert [(t["id"], t.get("result"), t.get("observed")) for t in extras["tests"]] == [
        ("phone-nav", "fail", "hidden at xs"), ("themes", "pass", None), ("late", "pass", None)]
    prompts = os.path.join(os.path.dirname(__file__), "..", "defaults", "prompts")
    assert "tests.json" in open(os.path.join(prompts, "qa_work.md")).read() and "tests.json" in open(os.path.join(prompts, "qa_challenge.md")).read()


def test_a_cap_and_a_rework_count_what_running_sessions_may_still_spend(tmp_path, monkeypatch):
    """Six reworks started while their neighbours were mid-session, each given a share of what was not yet SPENT:
    $43 on a round whose share was $26."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, budget_gate
    from swarm import tasks as st
    run = "qa-room-0001"
    for item in ("a", "b", "c"):
        bb.post_fact(run, "harness", "dispatch", {"item": item, "round": 1, "attempt": 1, "capUsd": 3.0, "flow": "qa"})
    bb.post_fact(run, "qa-lead", budget_gate.SPEND_KIND, {"usd": 2.0, "author": "qa-lead"})
    assert st._room(run, 1, 26.0) == pytest.approx(26 - 2 - 3 * 6)          # three attempts hold two caps each
    bb.post_fact(run, "agent:a", budget_gate.SPEND_KIND, {"usd": 2.5, "author": "agent:a"})  # a's tester is done
    assert st._room(run, 1, 26.0) == pytest.approx(26 - 4.5 - (3.5 + 6 + 6))  # a still holds its challenger's cap
    assert st._ceiling_reached(run, 25.0, 1) is True                            # $6 for a rework is not there ($5 is)
    for item in ("a", "b", "c"):
        bb.post_fact(run, "harness", st.REPORT_KIND, {"round": 1, "item": item, "attempt": 1})
    assert st._room(run, 1, 26.0) == pytest.approx(26 - 4.5) and st._ceiling_reached(run, 26.0, 1) is False
    assert st._ceiling_reached(run, 0, 1) is False                              # no ceiling, no limit


def test_suite_charters_take_their_turn_like_every_charter():
    """Six suite charters ran whatever the budget: a $24 round left each session $2, and five testers ran out."""
    items = ([{"id": f"suite-{s}", "from": "suite", "risk": "low"} for s in ("functional", "browser", "visual", "a11y", "chaos", "performance")]
             + [{"id": "high-1", "from": "plan", "risk": "high"}])
    now, later = qa.fit(items, 25)   # four charters at two sessions of $3
    assert [c["id"] for c in now] == ["suite-functional", "suite-browser", "suite-visual", "suite-a11y"]
    assert [c["id"] for c in later] == ["suite-chaos", "suite-performance", "high-1"]
    assert [c["id"] for c in qa.fit(items, 1)[0]] == ["suite-functional"]   # at least one runs


# ───────────────── counts by suite, and the report as CSV ─────────────────
def test_the_report_counts_each_suites_tests_failures_and_defects():
    results = [{"id": "f/a", "suite": "functional", "status": "passed"}, {"id": "f/b", "suite": "functional", "status": "confirmed"},
               {"id": "f/c", "suite": "functional", "status": "intermittent"}, {"id": "f/d", "suite": "functional", "status": "withdrawn"},
               {"id": "b/a", "suite": "browser", "status": "confirmed"}, {"id": "b/b", "suite": "browser", "status": "unrunnable"},
               {"id": "c/a", "suite": "chaos", "status": "disputed"}, {"id": "v/a", "suite": "visual", "status": "passed"}]
    defects = [{"title": "lost update", "tests": ["f/b", "b/a"]}, {"title": "leak", "tests": ["f/c"]}]
    counts = qa.suite_counts(results, defects)
    assert counts["functional"] == {"tests": 3, "passed": 1, "failing": 2, "disputed": 0, "unrunnable": 0, "defects": 2}  # a withdrawn test is not counted
    assert counts["browser"] == {"tests": 2, "passed": 0, "failing": 1, "disputed": 0, "unrunnable": 1, "defects": 1}  # one defect, seen in two suites
    assert counts["chaos"]["disputed"] == 1 and counts["visual"] == {"tests": 1, "passed": 1, "failing": 0, "disputed": 0, "unrunnable": 0, "defects": 0}


def test_the_defects_and_the_failing_tests_export_as_csv():
    import csv, io
    report = {"findings": [
        {"id": "f/b", "status": "confirmed", "suite": "functional", "technique": "race", "requirement": "R4: exactly one succeeds",
         "source": "request", "expected": "200 and 409", "observed": "=200, 200\nboth acknowledged", "runsText": "5 of 5 runs",
         "minimal": "two PUTs", "rootCause": {"file": "server.js", "line": 105, "why": "stale lookup"}, "verdict": "stands",
         "challenge": "reproduced", "command": "node .cc/qa/tests/f/b.mjs", "item": "f", "round": 1},
        {"id": "b/a", "status": "intermittent", "suite": "browser", "command": "node x.mjs"}],
        "defects": [{"title": "Lost update, \"quoted\"", "severity": "high", "cause": "server.js:105", "tests": ["f/b", "b/a"]}]}
    rows = list(csv.reader(io.StringIO(qa.export_csv(report, "defects"))))
    assert rows[0][:6] == ["#", "Severity", "Defect", "Cause (file:line)", "Suites", "Failing tests"]
    assert rows[1][:7] == ["1", "high", 'Lost update, "quoted"', "server.js:105", "browser, functional", "2", "f/b; b/a"]
    assert rows[1][8] == ".cc-cache/bin/qa-run -- node .cc/qa/tests/f/b.mjs" and len(rows) == 2
    rows = list(csv.reader(io.StringIO(qa.export_csv(report, "findings"))))
    head = rows[0]
    first = dict(zip(head, rows[1]))
    assert len(rows) == 3 and first["Test id"] == "f/b" and first["Defect #"] == "1" and first["Severity"] == "high"
    assert first["Cause file"] == "server.js" and first["Cause line"] == "105" and first["Runs failed"] == "5 of 5 runs"
    # One line a cell, and a cell a spreadsheet would run as a formula is written as text.
    assert first["Observed"] == "'=200, 200 both acknowledged"
    assert qa.export_csv({}, "defects").count("\n") == 1   # only the header


# ───────────────── what QA run 49914e5b showed: every test booted the whole stack ─────────────────
def test_a_runs_services_start_once_are_shared_by_every_test_and_stop_when_the_run_ends(tmp_path):
    """One test started a database and a workflow server, migrated, loaded data and tore it all down: 80 seconds
    a run, one at a time. The services start once, from a copy of their own; a test starts only the app."""
    import subprocess, sys, threading
    from common import qa_run
    app = qa.PLAN_SCHEMA["properties"]["app"]
    assert "services" in app["required"] and app["properties"]["services"]["required"] == ["start", "stop", "ports"]
    root = tmp_path / "tree"
    (root / ".cc" / "qa").mkdir(parents=True)
    base = root / ".cc-cache" / "qa-base"
    base.mkdir(parents=True)
    # "Services": a script that counts its starts and records the project it was started under.
    (base / "up.py").write_text("; ".join([
        "import os, pathlib", "p = pathlib.Path(os.environ['MARK'])", "p.mkdir(exist_ok=True)",
        "print(os.environ['COMPOSE_PROJECT_NAME'], os.getcwd(), file=(p / 'starts').open('a'))"]))
    (base / "down.py").write_text("import os, pathlib; (pathlib.Path(os.environ['MARK']) / 'stopped').write_text(os.getcwd())")
    (root / ".cc" / "qa" / "app.json").write_text(json.dumps(
        {"start": "", "stop": "", "exclusive": False, "services": {"start": f"{sys.executable} up.py", "stop": f"{sys.executable} down.py"}}))
    mark = tmp_path / "mark"
    env = {**os.environ, "QA_ROOT": str(root), "MARK": str(mark)}
    outs = []
    def one(n):
        outs.append(subprocess.run([sys.executable, qa_run.__file__, "--label", f"t{n}", "--", sys.executable, "-c",
                                    "import os; print(os.environ['COMPOSE_PROJECT_NAME'])"], cwd=root, capture_output=True, text=True, env=env))
    threads = [threading.Thread(target=one, args=(n,)) for n in range(3)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert [o.returncode for o in outs] == [0, 0, 0], [o.stderr[-300:] for o in outs]
    starts = (mark / "starts").read_text().splitlines()
    project, home = starts[0].split(" ", 1)
    # Started once for the three tests, as one project, from one copy; asked for again once that is half a minute
    # old (a service that died comes back), never by every test.
    assert len(starts) == 1 and project == qa_run.services_project(str(root)) and project.startswith("qa-svc-")
    stamp = root / ".cc-cache" / "qa-services.stamp"
    os.utime(stamp, (stamp.stat().st_mtime - 120, stamp.stat().st_mtime - 120))
    one(9)
    assert (mark / "starts").read_text().splitlines() == [starts[0]] * 2
    assert os.path.realpath(home) == os.path.realpath(root / ".cc-cache" / "qa-services")
    # Each test is still its own compose project, and no test copy is left; the services' copy stays for the run.
    assert all(o.stdout.strip().startswith("qa-t") for o in outs) and os.listdir(root / ".cc-cache" / "qa-runs") == []
    assert (root / ".cc-cache" / "qa-services" / "up.py").exists() and not (mark / "stopped").exists()
    done = subprocess.run([sys.executable, qa_run.__file__, "--stop-services"], cwd=root, capture_output=True, text=True, env=env)
    assert json.loads(done.stdout)["removed"] == [project] and (mark / "stopped").exists()
    assert not (root / ".cc-cache" / "qa-services").exists() and not stamp.exists()
    # Services that cannot start: the test did not run, and says why. It is never a finding.
    (root / ".cc" / "qa" / "app.json").write_text(json.dumps({"start": "", "stop": "", "services": {"start": f"{sys.executable} -c 'import sys; sys.exit(3)'", "stop": ""}}))
    r = subprocess.run([sys.executable, qa_run.__file__, "--", sys.executable, "-c", "print(1)"], cwd=root, capture_output=True, text=True, env=env)
    assert r.returncode == 69 and "the services did not start" in r.stderr


def test_every_new_test_is_run_once_by_the_harness():
    """Test once, then targeted fixes (the person's rule, 2026-11-30): every test used to be topped up to five runs."""
    assert qa.EXCLUSIVE_RUNS == 1 and qa.RUNS_PER_NEW_TEST == 1
    src = open(os.path.join(os.path.dirname(__file__), "..", "swarm", "qa.py")).read()
    assert 'qa.EXCLUSIVE_RUNS if app.get("exclusive") else qa.RUNS_PER_NEW_TEST' in src


# ───────────────── speed: one shared instance, and a start-up probe ─────────────────
def test_a_shared_test_runs_against_one_instance_started_once_and_waits_for_no_turn(tmp_path):
    """On an app tested one at a time, starting it for each test cost 20 to 35 seconds a test and a queue. A test
    that only reads runs against the instance the run keeps up: no start, no turn."""
    import subprocess, sys, threading, time
    from common import qa_run
    root = tmp_path / "tree"
    (root / ".cc" / "qa").mkdir(parents=True)
    base = root / ".cc-cache" / "qa-base"
    base.mkdir(parents=True)
    (base / "app.py").write_text("\n".join([
        "import http.server, os, pathlib",
        "pathlib.Path(os.environ['MARK']).open('a').write('started\\n')",
        "class H(http.server.BaseHTTPRequestHandler):",
        "    def do_GET(self):",
        "        self.send_response(200); self.end_headers(); self.wfile.write(b'ok')",
        "    def log_message(self, *a): pass",
        "http.server.HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()"]))
    (root / ".cc" / "qa" / "app.json").write_text(json.dumps(
        {"start": f"{sys.executable} app.py", "stop": "", "url": "http://127.0.0.1:{PORT}/", "ports": ["PORT"], "exclusive": True}))
    mark = tmp_path / "starts"
    env = {**os.environ, "QA_ROOT": str(root), "MARK": str(mark)}
    probe = "import os, urllib.request, time; u = os.environ['QA_TARGET_URL']; assert urllib.request.urlopen(u).read() == b'ok'; time.sleep(0.5); print(u)"
    outs = []
    def one(n):
        outs.append(subprocess.run([sys.executable, qa_run.__file__, "--shared", "--label", f"s{n}", "--", sys.executable, "-c", probe],
                                   cwd=root, capture_output=True, text=True, env=env))
    began = time.time()
    threads = [threading.Thread(target=one, args=(n,)) for n in range(4)]
    [t.start() for t in threads]; [t.join() for t in threads]
    try:
        assert [o.returncode for o in outs] == [0, 0, 0, 0], [o.stderr[-300:] for o in outs]
        assert len({o.stdout.strip() for o in outs}) == 1          # all four read the same instance
        assert mark.read_text().splitlines() == ["started"]        # which was started once
        assert json.loads((root / ".cc-cache" / "qa-shared.json").read_text())["url"] == outs[0].stdout.strip() + "/"
        assert os.listdir(root / ".cc-cache" / "qa-runs") == []
        group = json.loads((root / ".cc-cache" / "qa-shared.json").read_text())["group"]
    finally:
        done = subprocess.run([sys.executable, qa_run.__file__, "--stop-services"], cwd=root, capture_output=True, text=True, env=env)
    with pytest.raises(OSError):
        os.killpg(group, 0)                                        # the run ended: the instance is gone
    assert not (root / ".cc-cache" / "qa-shared.json").exists()
    # The harness runs a test the way its entry says, whichever way its tester wrote that down.
    assert qa.is_shared({"shared": True, "command": "node t.mjs"}) and not qa.is_shared({"shared": False, "command": "node t.mjs"})
    assert qa.is_shared({"command": ".cc-cache/bin/qa-run --shared -- node t.mjs"})
    assert qa.inner_command(".cc-cache/bin/qa-run --shared --label x -- node t.mjs") == "node t.mjs"
    assert "shared" in qa.TEST["required"]


def test_the_harness_starts_the_app_itself_before_any_tester_does(tmp_path, monkeypatch):
    """A start recipe that does not work is found once, in the preparation step, and the run says so: six testers
    each found it for themselves, at a session each (QA run 08c62d40)."""
    from swarm import qa as qa_tasks
    calls = []
    def fake(work, command, *, label, env, seconds=0, shared=False):
        calls.append((label, shared))
        return {"exitCode": outcome[shared], "seconds": 12.0, "output": "NOT RUN: the app did not start, so nothing was tested: ECONNREFUSED\napp log"}
    monkeypatch.setattr(qa_tasks, "run_test", fake)
    (tmp_path / ".cc-cache").mkdir()
    app = {"start": "bash start.sh", "exclusive": True}
    os.makedirs(tmp_path / ".cc" / "qa", exist_ok=True)
    outcome = {True: 0, False: 0}
    how, problem = qa_tasks.probe_app(str(tmp_path), {}, app)
    # Said to run one at a time, it started twice side by side: tests run side by side.
    assert problem == "" and calls[0] == ("probe-shared", True) and sorted(calls[1:]) == [("probe-pair-0", False), ("probe-pair-1", False)]
    assert "--shared" in how and "answered in 12 s" in how and "ONE test at a time" not in how and app["exclusive"] is False
    assert json.loads((tmp_path / ".cc" / "qa" / "app.json").read_text())["exclusive"] is False
    app = {"start": "bash start.sh", "exclusive": True}
    seen = []
    def pair_fails(work, command, *, label, env, seconds=0, shared=False):
        seen.append(label)
        return {"exitCode": 0 if shared or label == "probe-own" or label == "probe-pair-0" else 69, "seconds": 12.0, "output": ""}
    monkeypatch.setattr(qa_tasks, "run_test", pair_fails)
    how, problem = qa_tasks.probe_app(str(tmp_path), {}, app)
    assert "ONE test at a time" in how and app["exclusive"] is True and "probe-own" in seen
    assert json.loads((tmp_path / ".cc" / "qa" / "app.json").read_text())["exclusive"] is True
    monkeypatch.setattr(qa_tasks, "run_test", fake)
    calls.clear()
    outcome = {True: 69, False: 0}
    how, problem = qa_tasks.probe_app(str(tmp_path), {}, app)
    assert problem == "" and "`--shared` does not work here (NOT RUN: the app did not start" in how
    outcome = {True: 69, False: 69}
    how, problem = qa_tasks.probe_app(str(tmp_path), {}, app)
    assert how == "" and problem.startswith("the app did not start when the harness tried it before any tester did: NOT RUN:")
    assert qa_tasks.probe_app(str(tmp_path), {}, {"start": ""}) == ("", "")   # nothing to start: a library, a CLI


# ───────────────── from a QA report to a build run that fixes it ─────────────────
def test_a_qa_report_becomes_the_request_of_a_fix_run():
    report = {"findings": [
        {"id": "f/race", "status": "confirmed", "suite": "functional", "requirement": "R4: exactly one succeeds", "source": "request",
         "observed": "both got 200", "rootCause": {"file": "server.js", "line": 174, "why": "the check is before an await"},
         "command": ".cc-cache/bin/qa-run -- node .cc/qa/tests/f/race.mjs"},
        {"id": "b/nav", "status": "intermittent", "suite": "browser", "requirement": "New chat is visible", "command": "node .cc/qa/tests/b/nav.mjs"}],
        "defects": [{"title": "Lost update", "severity": "high", "cause": "server.js:174", "tests": ["f/race"]},
                    {"title": "Hidden link", "severity": "medium", "cause": "", "tests": ["b/nav"]}]}
    text = qa.fix_request(report, "68bcae47-dfc7")
    assert text.startswith("Fix the defects a QA run found in this code (QA run 68bcae47): 2 defect(s), shown by 2 failing test(s).")
    assert "1. [high] Lost update" in text and "Cause: server.js:174: the check is before an await" in text
    assert "Requirement: R4: exactly one succeeds (request)" in text and "Observed: both got 200" in text
    assert "Failing tests: `node .cc/qa/tests/f/race.mjs`" in text          # the command as it runs, without the runner
    assert "2. [medium] Hidden link" in text
    assert "An agent never changes, weakens or deletes a QA test" in text and "qa-run --tree --" in text
    assert qa.fix_request({"findings": [], "defects": []}) == "" and qa.fix_request({}) == ""


def test_a_fix_is_proven_against_the_working_tree_as_it_is_now(tmp_path):
    """The snapshot is the code QA tested. A build run that fixes it runs QA's test against a copy of its own tree."""
    import subprocess, sys
    from common import qa_run
    root = tmp_path / "tree"
    (root / ".cc" / "qa").mkdir(parents=True)
    (root / ".cc" / "qa" / "app.json").write_text(json.dumps({"start": "", "stop": ""}))
    (root / ".cc-cache").mkdir()
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("x")
    (root / "value.txt").write_text("broken")
    check = "import os, sys; sys.exit(0 if open('value.txt').read() == 'fixed' and not os.path.exists('.git') and not os.path.exists('.cc-cache/secret') else 1)"
    (root / ".cc-cache" / "secret").write_text("x")
    run = lambda: subprocess.run([sys.executable, qa_run.__file__, "--tree", "--", sys.executable, "-c", check], cwd=root,  # noqa: E731
                                 capture_output=True, text=True, env={**os.environ, "QA_ROOT": str(root)})
    assert run().returncode == 1            # there is no snapshot, and none is needed
    (root / "value.txt").write_text("fixed")
    assert run().returncode == 0, run().stderr
    assert (root / "value.txt").read_text() == "fixed" and os.listdir(root / ".cc-cache" / "qa-runs") == []
    assert qa.inner_command(".cc-cache/bin/qa-run --tree -- node t.mjs") == "node t.mjs"


def test_a_person_can_ask_a_running_qa_run_to_finish_with_its_round(tmp_git_repo, fake_task_input, qa_run_env):
    """Stopping a run keeps its report and loses its branch. Asked to finish, the run ends with the round it is in
    as it would have ended its last: report, branch, retrospective."""
    from common import blackboard as bb
    from swarm import qa as qa_tasks
    from swarm.tasks import swarm_setup
    repo = _repo(tmp_git_repo)
    run = "qa-finish-0001"
    setup = swarm_setup(fake_task_input(repoPath=repo, description="Test it", runId=run, flow="qa")).output_data
    work = setup["workdir"]
    plan = {**_SH_PLAN, "items": [{"id": f"hunt {n}", "title": "t", "brief": "b", "risk": "high", "risks": [], "suites": ["functional"],
                                   "techniques": ["race"], "dependsOn": []} for n in range(3)]}
    qa_run_env.qa_prepare(fake_task_input(workdir=work, runId=run, repoPath=repo, plan={"structured": plan}, suites="auto",
                                          base=setup["base"], ceilingUsd=150, maxRounds=5))
    review = {"structured": {"done": False, "assessment": "more to dig", "rulings": [], "defects": [], "risks": [],
                             "items": [{"id": "dig", "title": "t", "brief": "b", "risk": "high", "risks": [], "suites": ["functional"],
                                        "techniques": ["race"], "dependsOn": []}]}}
    args = dict(evaluation=review, measure={"results": []}, workdir=work, runId=run, round=1, maxRounds=5, ceilingUsd=150, base=setup["base"])
    assert qa_run_env.qa_round(fake_task_input(**args)).output_data["stop"] is False        # four rounds to go
    bb.post_fact(run, "human:ops@example.com", qa_tasks.FINISH_KIND, {"by": "human:ops@example.com"})
    out = qa_run_env.qa_round(fake_task_input(**{**args, "round": 2})).output_data
    assert out["stop"] is True and out["items"] == []
    assert _read_report(work)["stopped"] == "a person asked it to finish with this round"


def test_what_outlives_the_shared_instances_group_is_ended_with_the_run(tmp_path):
    """A web server of a shared instance was still serving twenty minutes after its run was stopped: it had left
    the group the runner ended. Whatever runs from the services' copy of the code goes with the run."""
    import subprocess, sys, time
    from common import qa_run
    root = tmp_path / "tree"
    home = root / ".cc-cache" / "qa-services"
    home.mkdir(parents=True)
    (root / ".cc" / "qa").mkdir(parents=True)
    (root / ".cc" / "qa" / "app.json").write_text("{}")
    # A process of its own session whose working directory is the services' copy, and one named by a file in it.
    by_cwd = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], cwd=home, start_new_session=True)
    (home / "serve.py").write_text("import time; time.sleep(600)")
    by_name = subprocess.Popen([sys.executable, str(home / "serve.py")], cwd=tmp_path, start_new_session=True)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], cwd=tmp_path, start_new_session=True)
    try:
        time.sleep(0.5)
        done = subprocess.run([sys.executable, qa_run.__file__, "--stop-services"], cwd=root, capture_output=True, text=True,
                              env={**os.environ, "QA_ROOT": str(root)})
        assert done.returncode == 0, done.stderr
        assert by_cwd.wait() != 0 and by_name.wait() != 0     # both ended
        assert other.poll() is None                             # a process that is not the run's is left alone
        assert not home.exists()
    finally:
        for p in (by_cwd, by_name, other):
            if p.poll() is None:
                p.kill()


def test_runs_a_tester_already_made_through_the_runner_are_not_made_again(tmp_path):
    """The harness ran every test five more times at the end of a round, whatever its tester and its challenger
    had already run through the same runner: 87 runs, ten minutes of a 35-minute run. Every run through the
    runner is written down; the harness adds only what is missing, and one of its own."""
    import subprocess, sys
    from common import qa_run
    from swarm import qa as qa_tasks
    root = tmp_path / "tree"
    folder = root / ".cc" / "qa" / "tests" / "c1"
    folder.mkdir(parents=True)
    (root / ".cc" / "qa" / "app.json").write_text("{}")
    (root / ".cc-cache" / "qa-base").mkdir(parents=True)
    (folder / "fails.sh").write_text("exit 1\n")
    command = "sh .cc/qa/tests/c1/fails.sh"
    run = lambda *flags: subprocess.run([sys.executable, qa_run.__file__, *flags, "--", *command.split()], cwd=root,  # noqa: E731
                                        capture_output=True, text=True, env={**os.environ, "QA_ROOT": str(root)})
    assert run().returncode == 1 and run().returncode == 1      # the tester, then the challenger
    ledger = qa_tasks.read_ledger(str(root))
    assert [(e["charter"], e["command"], e["exitCode"], e["shared"]) for e in ledger] == [("c1", command, 1, False)] * 2
    earlier = qa_tasks.earlier_runs(ledger, str(root), "c1", command, False)
    assert [r["exitCode"] for r in earlier] == [1, 1]
    # Five wanted and two had: three more. Two wanted (an app tested one at a time) and two had: one of its own.
    assert max(qa.RUNS_PER_NEW_TEST - len(earlier), 1) == 1 and max(qa.EXCLUSIVE_RUNS - len(earlier), 1) == 1
    assert qa.classify({"result": "fail"}, earlier + [{"exitCode": 1, "stalled": False}]) == "confirmed"
    # A run made another way, or of a script since changed, is not this test's run.
    assert qa_tasks.earlier_runs(ledger, str(root), "c1", command, True) == []
    (folder / "fails.sh").write_text("exit 1  # reworked\n")
    assert qa_tasks.earlier_runs(ledger, str(root), "c1", command, False) == []
    # A fix run's runs (--tree) are of other code and are not written down as runs of the code under test.
    (folder / "fails.sh").write_text("exit 1\n")
    assert run("--tree").returncode == 1 and len(qa_tasks.read_ledger(str(root))) == 2


# ───────────────── a finding is checked the moment it is listed ─────────────────
def test_a_finding_is_checked_by_the_harness_the_moment_its_tester_lists_it(tmp_path, monkeypatch):
    """The checks were one step after every tester had finished, one test after another: eleven to fifteen minutes
    of a round in which nothing else happened, and a tester learned a finding did not hold a round later. A listed
    finding is run at once, while its tester works on: confirmed and kept, or denied and thrown away."""
    import sys, time
    from common import blackboard as bb, qa_live, qa_run
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    monkeypatch.setattr(qa_live, "env", lambda work: {**os.environ, "QA_ROOT": work, "QA_RUN_BY": "harness"})
    root = tmp_path / "tree"
    folder = root / ".cc" / "qa" / "tests" / "c1"
    folder.mkdir(parents=True)
    (root / ".cc" / "qa" / "app.json").write_text(json.dumps({"start": "", "exclusive": False}))
    (root / ".cc-cache" / "qa-base").mkdir(parents=True)
    (root / ".cc-cache" / "bin").mkdir(parents=True)
    (root / ".cc-cache" / "bin" / "qa-run").write_text(open(qa_run.__file__).read())
    (folder / "real.sh").write_text("echo 'FAILED: the update was lost'; exit 1\n")
    (folder / "mine-only.sh").write_text("exit 0\n")          # fails only in its tester's head
    (folder / "fine.sh").write_text("exit 0\n")
    entry = lambda tid, script, result: {"id": tid, "suite": "functional", "technique": "scenario", "result": result,  # noqa: E731
                                         "file": f".cc/qa/tests/c1/{script}", "command": f"sh .cc/qa/tests/c1/{script}", "shared": False}
    (folder / "tests.json").write_text(json.dumps([entry("real", "real.sh", "fail"), entry("mine-only", "mine-only.sh", "fail"),
                                                   entry("fine", "fine.sh", "pass")]))
    run = "qa-live-0001"
    # Each check starts as a `qa_check` workflow; here its one task (qa_live_check) runs at once, as a worker would.
    started = []
    monkeypatch.setattr(qa_live, "start_check", lambda *a: started.append(a) or qa_live.check(*a) is not None)
    assert qa_live.tick(str(root), "c1", run) == 2        # the two findings; a passing test waits for the round's own step
    assert sorted(a[2]["id"] for a in started) == ["mine-only", "real"]
    assert qa_live.tick(str(root), "c1", run) == 0        # each is checked once
    for _ in range(200):
        if len(qa_live.read_checks(str(root), "c1")) == 2:
            break
        time.sleep(0.1)
    checks = qa_live.read_checks(str(root), "c1")
    assert checks["real"]["status"] == "confirmed" and checks["real"]["runsText"] == "2 of 2 runs"
    assert checks["mine-only"]["status"] == "not_reproduced"
    facts = {f["data"]["test"]: f["data"] for f in bb.read_facts(run, kind=qa_live.CHECK_KIND)}
    assert facts["real"]["status"] == "confirmed" and facts["real"]["said"] == "FAILED: the update was lost"
    # Its tester hears at its next step: kept, or thrown away.
    told = {d["data"]["text"] for d in bb.read_facts(run, kind="directive") if d["data"].get("target") == "c1"}
    assert any("`real`" in t and "CONFIRMED" in t and "recorded and kept" in t for t in told)
    assert any("`mine-only`" in t and "DENIED" in t and "thrown away" in t for t in told)
    # The runs are the harness's own in the ledger, and the round's step has nothing left to run for them.
    ledger = qa_live.read_ledger(str(root))
    assert {e["by"] for e in ledger} == {"harness"} and len(ledger) == 4
    assert qa_live.current(checks["real"], str(root), "c1", "sh .cc/qa/tests/c1/real.sh", False)
    # A test its tester changes is checked again as what it is now; the others are left alone, however many more
    # tests the charter gains (ten findings were checked 37 times when a new file made them all look changed).
    (folder / "mine-only.sh").write_text("exit 1\n")
    (folder / "another.sh").write_text("exit 0\n")
    assert not qa_live.current(checks["mine-only"], str(root), "c1", "sh .cc/qa/tests/c1/mine-only.sh", False)
    assert qa_live.current(checks["real"], str(root), "c1", "sh .cc/qa/tests/c1/real.sh", False)
    assert qa_live.tick(str(root), "c1", run) == 1
    # A helper the charter's tests share (a file named `_...`) is part of every one of them.
    (folder / "_helpers.sh").write_text("x=1\n")
    assert not qa_live.current(checks["real"], str(root), "c1", "sh .cc/qa/tests/c1/real.sh", False)


def test_planning_on_work_that_exists_is_a_review_not_a_design():
    """A follow-up's architect reads the design that exists once and updates what the request changes; a QA lead
    starts from the plan an earlier QA run left."""
    from swarm import spec as spec_mod, team as team_mod
    guide = spec_mod.plan_guide("auto", "auto", "", [], ["design/architecture.md"])["designGuide"]
    assert "THE DESIGN EXISTS. Do not design it again" in guide and "go straight to the items" in guide
    assert "THE DESIGN EXISTS" not in spec_mod.plan_guide("auto", "auto", "", [], [])["designGuide"]
    assert "a round of fixes on code that exists and has no spec" in spec_mod.CHOICE_GUIDE
    assert "a follow-up on code that already exists" in team_mod.kickoff_guide("auto")
    plan = open(os.path.join(os.path.dirname(__file__), "..", "defaults", "prompts", "qa_plan.md")).read()
    assert "PLAN IN MINUTES" in plan and "Do NOT start over" in plan and ".cc/qa/risk-map.json" in plan


def test_a_kit_that_parses_is_installed_and_one_that_does_not_is_refused(tmp_path, monkeypatch):
    """The check that keeps a broken kit out read a field the command result does not have, so the first kit
    change after it was never installed (2026-11-20)."""
    from common import qa_tools
    good, bad = tmp_path / "good.mjs", tmp_path / "bad.mjs"
    good.write_text("export const ok = 1;\n")
    bad.write_text("export const ok = 'it's broken';\n")
    target = tmp_path / "installed" / "qa_kit.mjs"
    monkeypatch.setattr(qa_tools, "KIT", str(target))
    monkeypatch.setattr(qa_tools, "_KIT_SOURCE", str(good))
    assert qa_tools.install_kit() is True and target.read_text() == good.read_text()
    monkeypatch.setattr(qa_tools, "_KIT_SOURCE", str(bad))
    assert qa_tools.install_kit() is False and target.read_text() == good.read_text()


def test_a_prepared_snapshot_is_reused_by_the_next_run_of_the_same_code(tmp_path):
    """Preparing `cse` (a venv, pip install, npm ci, a build) took 165 seconds on every QA run of the same code."""
    import sys
    from swarm import qa as qa_tasks
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    open(os.path.join(work, "app.py"), "w").write("print(1)\n")
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "one")
    count = tmp_path / "prepared"
    prepare = [f"{sys.executable} -c \"open('{count}', 'a').write('x')\""]
    env = {**os.environ}
    assert qa_tasks.build_base(work, git.head(work), prepare, env) == ""
    assert qa_tasks.build_base(work, git.head(work), prepare, env) == ""
    assert count.read_text() == "x"                                     # prepared once, used twice
    base = os.path.join(work, qa.BASE)
    assert os.path.isfile(os.path.join(base, "app.py")) and not os.path.exists(os.path.join(base, qa_tasks.READY_MARK))
    open(os.path.join(work, "app.py"), "w").write("print(2)\n")         # new code: prepared again
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "two")
    assert qa_tasks.build_base(work, git.head(work), prepare, env) == "" and count.read_text() == "xx"
    failing = [f"{sys.executable} -c \"import sys; sys.exit(3)\""]      # a failed preparation is never kept
    assert "exited 3" in qa_tasks.build_base(work, git.head(work), failing, env)
    assert "exited 3" in qa_tasks.build_base(work, git.head(work), failing, env)
    assert not [n for n in os.listdir(qa_tasks.SNAPSHOTS) if os.path.isdir(os.path.join(qa_tasks.SNAPSHOTS, n))
                and not os.path.isfile(os.path.join(qa_tasks.SNAPSHOTS, n, qa_tasks.READY_MARK))]


def test_a_fix_run_splits_by_defect_and_its_lead_may_retire_a_test_it_proves_wrong():
    """One fix run put all ten defects in one item: one agent, one after another, thirty minutes. Two QA tests could
    not pass on correct code, and it ended INCOMPLETE with every defect fixed (run f48b91dc)."""
    text = qa.fix_request({"findings": [{"id": "a/b", "status": "confirmed", "command": "node t.mjs"}],
                           "defects": [{"title": "x", "tests": ["a/b"]}]})
    assert "ONE ITEM PER DEFECT, all in parallel, even when several are in the same file" in text
    assert "A QA TEST CAN BE WRONG" in text and "Never remove a test that fails because the product is still wrong" in text
    assert "An agent never changes, weakens or deletes a QA test" in text


def test_a_fix_proven_against_the_tree_records_the_new_look_instead_of_comparing_with_the_broken_one(tmp_path):
    import subprocess, sys
    from common import qa_run
    root = tmp_path / "tree"
    (root / ".cc" / "qa").mkdir(parents=True)
    (root / ".cc" / "qa" / "app.json").write_text("{}")
    (root / ".cc-cache").mkdir()
    check = "import os, sys; sys.exit(0 if os.environ.get('QA_BASELINES') == 'update' else 1)"
    r = subprocess.run([sys.executable, qa_run.__file__, "--tree", "--", sys.executable, "-c", check], cwd=root,
                       capture_output=True, text=True, env={**os.environ, "QA_ROOT": str(root)})
    assert r.returncode == 0, r.stderr


def test_a_challenger_is_right_when_the_harness_runs_bear_out_its_verdicts():
    assert qa.challenger_held({"c/a": "stands", "c/b": "refuted"}, {"c/a": "confirmed", "c/b": "passed"}) is True
    assert qa.challenger_held({"c/a": "stands"}, {"c/a": "not_reproduced"}) is False
    # A refuted test that still fails is the lead's call, and "unsure" claims nothing: no evidence either way.
    assert qa.challenger_held({"c/a": "refuted", "c/b": "unsure"}, {"c/a": "confirmed", "c/b": "passed"}) is None


def _kept_registry(work, tests):
    from common import qa as qa_rules
    (work / ".cc" / "qa").mkdir(parents=True, exist_ok=True)
    (work / qa_rules.REGISTRY).write_text(json.dumps(tests))


def test_kept_tests_run_as_tasks_of_their_own_side_by_side_and_one_at_a_time_on_an_exclusive_app(tmp_path, monkeypatch):
    """Run d5726be7 ran its 157 kept tests one after another for 22 minutes inside qa_prepare, and once they ran side
    by side in a thread pool the server still showed one step: no test could be seen or retried. Each run is now a
    qa_test_run task of a dynamic fork."""
    from swarm import qa as qa_tasks
    from common import qa as qa_rules
    work = tmp_path / "w"
    tests = [{"id": f"t{n}", "suite": "functional", "command": f"node t{n}.mjs", "item": "c", "shared": n < 2}
             for n in range(5)]
    _kept_registry(work, tests)
    monkeypatch.setattr(qa_rules, "script_problem", lambda *a, **k: "")
    monkeypatch.setattr(qa_tasks, "_passed_on_tree", lambda w: {})
    monkeypatch.setattr(qa_tasks, "_env", lambda w: {})
    monkeypatch.setattr(qa_tasks, "run_test", lambda w, command, **k: {
        "exitCode": 1 if command == "node t3.mjs" else 0, "stalled": False, "seconds": 1.0, "output": "boom"})
    # An app that runs many instances: every run is a branch of its own.
    wide = qa_tasks.plan_kept(str(work), key="wide-kept")
    assert wide["count"] == 5 and wide["runs"] == 5
    assert [t["type"] for t in wide["keptTasks"]] == ["SIMPLE"] * 5
    # An exclusive app: the two shared tests are branches of their own, the three others ONE chain, in order.
    narrow = qa_tasks.plan_kept(str(work), key="narrow-kept", exclusive=True)
    assert [t["type"] for t in narrow["keptTasks"]] == ["SIMPLE", "SIMPLE", "SUB_WORKFLOW"]
    branches = []
    _run_fork(narrow["keptTasks"], narrow["keptInputs"], branches)
    assert [[j["id"] for j in b] for b in branches] == [["t0"], ["t1"], ["t2", "t3", "t4"]]
    # t3 passed when it was last run and fails now: it runs once more, alone, after every other kept run.
    again = qa_tasks.kept_again(str(work), "narrow-kept")
    assert [t["type"] for t in again["againTasks"]] == ["SIMPLE"]
    assert [e["job"]["id"] for e in again["againInputs"].values()] == ["t3"]
    monkeypatch.setattr(qa_tasks, "run_test", lambda w, command, **k: {"exitCode": 0, "stalled": False, "seconds": 1.0, "output": ""})
    _run_fork(again["againTasks"], again["againInputs"])
    kept = qa_tasks.fold_kept(str(work), "narrow-kept")
    assert kept["count"] == 5 and kept["failed"] == 0
    assert kept["text"].splitlines()[0].startswith("- t0 ")               # the report keeps the registry's order
    assert "t3 (functional; `node t3.mjs`): INTERMITTENT" in kept["text"]
    assert json.load(open(work / qa_tasks.KEPT_FILE))["count"] == 5      # what the testers' guide reads


def test_the_run_page_says_how_many_kept_test_runs_are_done_from_their_tasks():
    from console import swarm_state
    wf = {"workflowName": "qa", "status": "RUNNING", "tasks": [
        {"referenceTaskName": "prepare", "status": "COMPLETED", "outputData": {"keptRuns": 3, "keptReused": 4}},
        {"referenceTaskName": "kept_k0_kept_0", "taskType": "qa_test_run", "status": "COMPLETED", "outputData": {"exitCode": 0}},
        {"referenceTaskName": "kept_k1_kept_1", "taskType": "qa_test_run", "status": "COMPLETED", "outputData": {"exitCode": 1}},
        {"referenceTaskName": "kept_k2_kept_2", "taskType": "qa_test_run", "status": "IN_PROGRESS",
         "inputData": {"test": "holds-artifacts"}}]}
    words = swarm_state.qa_prepare_words(wf)
    assert words.startswith("running the 3 tests kept from earlier QA runs (4 more already passed on this code, not run "
                            "again): 2 of 3 run tasks done, 1 failing; now holds-artifacts (")
    wf["tasks"] = [{"referenceTaskName": "prepare", "status": "IN_PROGRESS", "outputData": {"progress": {"stage": "snapshot"}}}]
    assert swarm_state.qa_prepare_words(wf) == "building the snapshot every test runs on"


def test_a_kept_test_that_passed_on_this_exact_tree_is_not_run_again(tmp_path, monkeypatch):
    """Run d5726be7 re-ran 108 kept tests that build 1ce8e85a's delivery measurement had passed on the same tree an hour
    before (861 s). A failure elsewhere is not taken: that test runs."""
    from swarm import qa as qa_tasks
    from common import qa as qa_rules
    work = tmp_path / "w"
    _kept_registry(work, [
        {"id": "a", "suite": "functional", "command": "sh .cc/qa/tests/x/a.sh", "item": "c"},
        {"id": "b", "suite": "functional", "command": "sh .cc/qa/tests/x/b.sh", "item": "c"},
        {"id": "c", "suite": "functional", "command": "sh .cc/qa/tests/x/c.sh", "item": "c"}])
    monkeypatch.setattr(qa_rules, "script_problem", lambda *a, **k: "")
    monkeypatch.setattr(qa_tasks, "_passed_on_tree", lambda w: {".cc/qa/tests/x/a.sh": "check qa-a passed on this exact tree (t)"})
    monkeypatch.setattr(qa_tasks, "_env", lambda w: {})
    ran = []
    monkeypatch.setattr(qa_tasks, "run_test", lambda w, command, **k: ran.append(command) or
                        {"exitCode": 0, "stalled": False, "seconds": 0.5, "output": ""})
    out = qa_tasks.plan_kept(str(work), key="k")
    assert out["runs"] == 2 and out["reused"] == 1
    _run_fork(out["keptTasks"], out["keptInputs"])
    assert sorted(ran) == ["sh .cc/qa/tests/x/b.sh", "sh .cc/qa/tests/x/c.sh"]
    assert qa_tasks.kept_again(str(work), "k")["againTasks"] == []
    kept = qa_tasks.fold_kept(str(work), "k")
    assert kept["count"] == 3
    assert "passes (check qa-a passed on this exact tree (t); not run again)" in kept["text"]


def test_a_measurement_runs_shared_tests_side_by_side_and_an_exclusive_apps_tests_as_one_chain(tmp_path, monkeypatch):
    """The plan's graph is the ordering: a test against the run's shared instance waits for no turn, so it is a branch of
    its own; the tests that start an app that runs one instance at a time are one branch whose tasks run in order; the
    load runs are a chain after them, alone (QA run e2d9d717's tests ran one after another inside one task)."""
    from swarm import qa as qa_tasks
    work = tmp_path / "w"
    (work / ".cc" / "qa").mkdir(parents=True)
    (work / ".cc" / "qa" / "app.json").write_text(json.dumps({"exclusive": True, "performance": {"seconds": 7}}))
    monkeypatch.setattr(qa_tasks, "_env", lambda w: {})
    monkeypatch.setattr(qa_tasks, "check_base", lambda w, e: "")
    monkeypatch.setattr(qa_tasks, "install_runner", lambda w: "")
    monkeypatch.setattr(qa_tasks, "sweep_copies", lambda w: [])
    monkeypatch.setattr(qa, "script_problem", lambda *a, **k: "")
    tests = [{"id": "s1", "suite": "browser", "shared": True, "command": "node s1.mjs"},
             {"id": "s2", "suite": "browser", "shared": True, "command": "node s2.mjs"},
             {"id": "o1", "suite": "functional", "shared": False, "command": "node o1.mjs"},
             {"id": "o2", "suite": "functional", "shared": False, "command": "node o2.mjs"},
             {"id": "load", "suite": "performance", "technique": "load", "shared": False, "command": "node load.mjs"}]
    plan = qa_tasks.plan_measure({"workdir": str(work), "round": 2, "reports": [{"item": "c", "tests": tests}]},
                                 measurement="m-r2")
    assert [(t["type"], t["taskReferenceName"].split("_")[2]) for t in plan["runTasks"]] == [
        ("SIMPLE", "j0"), ("SIMPLE", "j1"), ("SUB_WORKFLOW", "chain")]
    assert all(t["taskReferenceName"].startswith("test_r2_") for t in plan["runTasks"])
    chain = plan["runTasks"][-1]["subWorkflowParam"]["workflowDefinition"]
    assert chain["version"] == 1 and [t["optional"] for t in chain["tasks"]] == [True, True]
    assert [e["job"]["id"] for e in plan["runInputs"][plan["runTasks"][-1]["taskReferenceName"]].values()] == ["c/o1", "c/o2"]
    # The load test: its runs one after another, each its own task, with the plan's seconds.
    load = plan["perfInputs"][plan["perfTasks"][0]["taskReferenceName"]]
    assert [t["type"] for t in plan["perfTasks"]] == ["SUB_WORKFLOW"] and len(load) == qa.PERF_RUNS
    assert {e["job"]["seconds"] for e in load.values()} == {7} and all(e["job"]["perf"] for e in load.values())
    # The same app running many instances: every run is a branch of its own.
    (work / ".cc" / "qa" / "app.json").write_text(json.dumps({"exclusive": False}))
    wide = qa_tasks.plan_measure({"workdir": str(work), "round": 2, "reports": [{"item": "c", "tests": tests}]},
                                 measurement="m-wide")
    assert [t["type"] for t in wide["runTasks"]] == ["SIMPLE"] * 4
    # A retried plan answers with the plan it made.
    assert qa_tasks.plan_measure({"workdir": str(work), "round": 2, "reports": []}, measurement="m-r2") == plan


def test_a_retried_test_run_answers_from_its_kept_result_and_runs_nothing_again(tmp_path, monkeypatch):
    """A retried step answers as it did and runs nothing again (docs/MEASUREMENT.md); a run whose task was ended keeps
    nothing, so its retry runs it."""
    from swarm import qa as qa_tasks, qa_runs
    monkeypatch.setattr(qa_tasks, "_env", lambda w: {})
    ran = []
    monkeypatch.setattr(qa_tasks, "run_test", lambda w, command, **k: ran.append(command) or
                        {"exitCode": 1, "stalled": False, "seconds": 2.0, "output": "expected 404, got 204"})
    job = {"key": "j0", "id": "c/t", "label": "c-t-0", "command": "node t.mjs", "shared": False}
    first = qa_runs.run_job(str(tmp_path), "m", job)
    again = qa_runs.run_job(str(tmp_path), "m", job)
    assert ran == ["node t.mjs"] and again["answeredFromKept"] is True
    assert {k: again[k] for k in ("exitCode", "seconds", "output")} == {k: first[k] for k in ("exitCode", "seconds", "output")}
    # Ended while it ran (stopped from the UI, the run terminated): nothing kept, and its retry runs it.
    monkeypatch.setattr(qa_tasks, "run_test", lambda w, command, **k: ran.append(command) or
                        {"exitCode": -15, "stalled": False, "seconds": 1.0, "output": "", "stoppedBy": "the step was ended"})
    stopped = qa_runs.run_job(str(tmp_path), "m", {**job, "key": "j1"})
    assert stopped["stoppedBy"] and qa_runs.read_result(str(tmp_path), "m", "j1") is None


def test_the_measurement_fold_gives_what_qa_measure_always_gave(tmp_path, monkeypatch, fake_task_input):
    """qa_round reads ``${measure.output}`` and the lead's review ``${measure.output.brief}``: the fold of the runs gives
    the same output the one-task measurement did, and a run whose task never finished counts as not run."""
    from swarm import qa as qa_tasks
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = tmp_path / "w"
    (work / ".cc" / "qa").mkdir(parents=True)
    (work / ".cc" / "qa" / "app.json").write_text(json.dumps({}))
    monkeypatch.setattr(qa_tasks, "check_base", lambda w, e: "")
    monkeypatch.setattr(qa_tasks, "install_runner", lambda w: "")
    monkeypatch.setattr(qa_tasks, "sweep_copies", lambda w: [])
    monkeypatch.setattr(qa_tasks, "_env", lambda w: {})
    monkeypatch.setattr(qa_tasks, "record_passes", lambda w, passes: None)
    monkeypatch.setattr(qa, "script_problem", lambda *a, **k: "")
    monkeypatch.setattr(qa_tasks, "run_test", lambda w, command, **k: {
        "exitCode": 1 if "red" in command else 0, "stalled": False, "seconds": 1.0, "out": "", "signals": [], "perf": {},
        "output": "FAILED: expected 404" if "red" in command else ""})
    tests = [_test("c", "red", "", command="node red.mjs"), _test("c", "green", "", command="node green.mjs", result="pass"),
             _test("c", "lost", "", command="node lost.mjs", result="pass")]
    for t in tests:
        t.pop("_body")
    inputs = dict(workdir=str(work), round=1, reports=[{"item": "c", "kind": "qa-functional", "tests": tests}])
    plan = qa_tasks.qa_measure_plan(fake_task_input(**inputs)).output_data
    lost = next(r for r, e in plan["runInputs"].items() if e["job"]["id"] == "c/lost")
    _run_fork([t for t in plan["runTasks"] if t["taskReferenceName"] != lost], plan["runInputs"])
    out = qa_tasks.qa_measure(fake_task_input(**inputs, measurement=plan["measurement"])).output_data
    assert {"round", "results", "survivors", "candidates", "signals", "counts", "notes", "brief", "gaps", "summary"} <= set(out)
    status = {r["id"]: r["status"] for r in out["results"]}
    assert status == {"c/red": "confirmed", "c/green": "passed", "c/lost": "unrunnable"}
    assert "its task did not finish" in next(r for r in out["results"] if r["id"] == "c/lost")["problem"]
    assert out["counts"] == {"confirmed": 1, "passed": 1, "unrunnable": 1}
    assert out["brief"].startswith("WHAT THIS ROUND'S TESTS DID") and "c/red [functional/scenario] CONFIRMED" in out["brief"]
    # A retried fold answers as it did.
    assert qa_tasks.qa_measure(fake_task_input(**inputs, measurement=plan["measurement"])).output_data == out


def test_a_test_the_rounds_measurement_passed_is_kept_by_the_next_qa_run_on_the_same_code(tmp_path, monkeypatch):
    """QA run cb17bb6f re-ran 22 kept tests that run 77c8fce0's measurement had passed on the same code: only the kept
    stage recorded its passes."""
    from common import git
    from swarm import qa as qa_tasks
    monkeypatch.setenv("SWARM_MEASUREMENTS_DIR", str(tmp_path / "measurements"))
    work = str(tmp_path / "repo")
    git.ensure_ready(work)
    os.makedirs(os.path.join(work, ".cc", "qa", "tests", "auth"))
    with open(os.path.join(work, ".cc", "qa", "tests", "auth", "a.mjs"), "w") as fh:
        fh.write("// a test\n")
    with open(os.path.join(work, "app.py"), "w") as fh:
        fh.write("print(1)\n")
    git.git(work, "add", "-A")
    git.git(work, "commit", "-qm", "code")
    assert qa_tasks._passed_on_tree(work) == {}
    qa_tasks.record_passes(work, [("qa:auth/a", "node .cc/qa/tests/auth/a.mjs", 3.0)])
    assert ".cc/qa/tests/auth/a.mjs" in qa_tasks._passed_on_tree(work)
    with open(os.path.join(work, ".cc", "qa", "tests", "auth", "a.mjs"), "w") as fh:
        fh.write("// the test changed\n")
    assert qa_tasks._passed_on_tree(work) == {}  # a changed test runs again
    # A failure that was the test's own answer is kept the same way: the same test on the same code fails again. QA
    # run 9a1e4f1b re-ran 20 kept tests that had failed on this very code an hour before, each twice (2026-12-04).
    qa_tasks.record_failures(work, [("qa:auth/a", "node .cc/qa/tests/auth/a.mjs", 2.0, "expected 404, got 204")])
    failed = qa_tasks._failed_on_code(work)
    assert failed[".cc/qa/tests/auth/a.mjs"]["output"] == "expected 404, got 204"
    with open(os.path.join(work, ".cc", "qa", "tests", "auth", "a.mjs"), "w") as fh:
        fh.write("// fixed\n")
    assert qa_tasks._failed_on_code(work) == {}  # a changed test runs again


def test_the_services_get_free_host_ports_once_for_the_run_and_every_command_names_them(tmp_path):
    """QA run 60f9c6a5: the compose stack published Postgres on 5432, where this host's own Postgres listens; the
    migration signed in to the wrong database and all 12 tests were unrunnable."""
    from common import qa_run
    root = str(tmp_path)
    cfg = {"services": {"start": "env POSTGRES_PORT={DB_PORT} docker compose up -d", "stop": "docker compose down",
                        "ports": ["DB_PORT"]}}
    first = qa_run.service_ports(root, cfg)
    assert list(first) == ["DB_PORT"] and first["DB_PORT"].isdigit() and first["DB_PORT"] != "5432"
    assert qa_run.service_ports(root, cfg) == first  # kept for the run: every test and the stop see the same port
    assert qa_run.fill_ports(cfg["services"]["start"], first) == f"env POSTGRES_PORT={first['DB_PORT']} docker compose up -d"
    assert qa_run.fill_ports("x {UNKNOWN}", first) == "x {UNKNOWN}"
    assert qa_run.service_ports(root, {"services": {"start": "x", "stop": "", "ports": []}}) == {}


def test_tests_past_the_per_charter_cap_are_named_not_dropped_unseen():
    """A tester wrote 19 tests, the harness ran 12, and nothing said 7 never ran (QA run d57c6862)."""
    n = qa.MAX_TESTS_PER_CHARTER + 3
    extras = qa.report_extras({"tests": [{"id": f"t{i}", "result": "pass"} for i in range(n)]}, {})
    assert len(extras["tests"]) == qa.MAX_TESTS_PER_CHARTER
    assert extras["overflow"] == [f"t{i}" for i in range(qa.MAX_TESTS_PER_CHARTER, n)]
    assert qa.report_extras({"tests": [{"id": "only", "result": "pass"}]}, {})["overflow"] == []


def test_testers_are_told_how_many_tests_the_harness_runs():
    from pathlib import Path
    prompt = (Path(__file__).resolve().parents[1] / "defaults" / "prompts" / "qa_work.md").read_text()
    assert f"FIRST {qa.MAX_TESTS_PER_CHARTER} ENTRIES" in prompt


def test_a_live_check_starts_as_a_conductor_workflow_of_its_own_on_this_machines_domain(monkeypatch):
    """A finding's live check is a `qa_check` workflow pinned to the worker domain that holds the run's tree, not a
    thread of the worker process (Graph Policy, 2026-12-03); one that could not be started is tried at the next poll."""
    from common import conductor_config, qa_live, worker_domain
    calls = []
    monkeypatch.setattr(worker_domain, "name", lambda: "workstation")
    monkeypatch.setattr(worker_domain, "enabled", lambda: True)
    monkeypatch.setattr(conductor_config, "api", lambda method, path, body=None: calls.append((method, path, body)) or "wf-1")
    assert qa_live.start_check("/tree", "c1", {"id": "t1", "command": "sh t1.sh"}, False, "abc", "run-1")
    method, path, body = calls[0]
    assert (method, path, body["name"], body["taskToDomain"]) == ("POST", "/workflow", "qa_check", {"*": "workstation"})
    assert body["input"]["test"]["id"] == "t1" and body["input"]["run"] == "run-1"
    def refuse(*a, **k):
        raise RuntimeError("server down")
    monkeypatch.setattr(conductor_config, "api", refuse)
    assert qa_live.start_check("/tree", "c1", {"id": "t1"}, False, "abc", "run-1") is False


def test_a_shared_instance_the_sandbox_may_not_signal_is_still_alive(monkeypatch):
    """Inside an agent's sandbox, signalling a process the harness started outside it is refused (EPERM). The runner
    read that as "gone", and every tester's `qa-run --shared` waited forever for an instance that was up (QA runs
    5259eb1d, 9a1e4f1b; 2026-12-04)."""
    from common import qa_run

    def refused(group, sig):
        raise PermissionError(1, "Operation not permitted")

    def gone(group, sig):
        raise ProcessLookupError(3, "No such process")
    monkeypatch.setattr(qa_run.os, "killpg", refused)
    assert qa_run._alive(4242) is True
    monkeypatch.setattr(qa_run.os, "killpg", gone)
    assert qa_run._alive(4242) is False


def test_the_app_a_test_starts_keeps_its_java_temporary_files_in_the_tests_copy():
    """A JVM on macOS takes its temporary folder from the OS, not from TMPDIR, and the sandbox refuses writes there: a
    tester's own copy of a Spring Boot app could not make Tomcat's folder and exited 69 (QA run 33ff1d66, 2026-12-04).
    An earlier java.io.tmpdir (the session's) is replaced, other options kept."""
    from common import coding_agent, qa_run
    told = qa_run._java_tmpdir("-Xmx1g -Djava.io.tmpdir=/w/.cc-cache/tmp", "/w/.cc-cache/qa-runs/t-1/.cc-cache/tmp")
    assert told == "-Xmx1g -Djava.io.tmpdir=/w/.cc-cache/qa-runs/t-1/.cc-cache/tmp"
    assert coding_agent.java_tmpdir("", "/w/.cc-cache/tmp") == "-Djava.io.tmpdir=/w/.cc-cache/tmp"
    assert qa_run._java_tmpdir("-Xmx1g", "/x") == coding_agent.java_tmpdir("-Xmx1g", "/x")


def test_changes_only_uses_the_entire_selected_build_and_excludes_unrelated_charters(tmp_git_repo):
    from swarm import qa_scope
    repo = str(tmp_git_repo)
    base = git.head(repo)
    for name in ("guide.md", "config.json"):
        (tmp_git_repo / name).write_text("updated")
        git.git(repo, "add", name)
        git.git(repo, "commit", "-qm", name)
    end = git.head(repo)
    git.git(repo, "rm", "guide.md")
    git.git(repo, "commit", "-qm", "unrelated later change")
    earlier = {"kind": "swarm", "base": base, "commit": end}
    delta = qa_scope.resolve(repo, repo, "changes", earlier, {}, continuation=True)
    assert delta["files"] == ["config.json", "guide.md"]
    plan = {"risks": [{"id": "affected", "files": ["guide.md"]}, {"id": "unrelated", "files": ["service.py"]}],
            "items": [{"risks": ["affected"]}, {"risks": ["unrelated"]}]}
    scoped = qa_scope.restrict(plan, delta)
    assert scoped["items"] == [{"risks": ["affected"]}]
    assert scoped["risks"] == [plan["risks"][0]]
    assert qa_scope.restrict(plan, qa_scope.resolve(repo, repo, "full", earlier, {})) == plan
    latest = qa_scope.resolve(repo, repo, "changes", {}, {})
    assert latest["files"] == ["guide.md"]  # deletion
    git.git(repo, "commit", "--allow-empty", "-qm", "no product change")
    assert qa_scope.resolve(repo, repo, "changes", {}, {})["files"] == []


@pytest.mark.parametrize("staged", [False, True])
def test_qa_can_hand_back_its_report_when_the_product_ignores_the_factory_folder(tmp_git_repo, staged):
    from swarm.qa import commit_qa
    repo = str(tmp_git_repo)
    (tmp_git_repo / ".gitignore").write_text(".cc/\n")
    git.git(repo, "add", ".gitignore")
    git.git(repo, "commit", "-qm", "Ignore factory files on the product branch")
    root = tmp_git_repo / ".cc"
    (root / "qa").mkdir(parents=True)
    (root / "qa/report.md").write_text("No changes to test.")
    (root / "local.txt").write_text("private")
    (tmp_git_repo / ".cc-cache").mkdir()
    if staged:
        git.git(repo, "add", "--force", "--", ".cc/qa/report.md")
    (root / "qa/report.md").write_text("Report updated on retry.")
    commit_qa(repo, "QA report")
    assert git.git(repo, "diff", "--name-only", "HEAD^", "HEAD").stdout.strip() == ".cc/qa/report.md"
    assert git.git(repo, "show", "HEAD:.cc/qa/report.md").stdout.strip() == "Report updated on retry."


def test_folder_qa_uses_the_previous_completed_qa_revision_instead_of_the_last_commit(tmp_git_repo):
    from swarm import qa_scope
    repo = str(tmp_git_repo)
    original = git.git(repo, "branch", "--show-current").stdout.strip()
    baseline = git.head(repo)
    git.git(repo, "switch", "-qc", "qa/earlier")
    report = tmp_git_repo / qa.REPORT_JSON
    report.parent.mkdir(parents=True)
    report.write_text(json.dumps({"complete": True, "testedCommit": baseline}))
    git.git(repo, "add", ".")
    git.git(repo, "commit", "-qm", "Record completed QA")
    git.git(repo, "switch", "-q", original)
    for name in ("first.txt", "second.txt"):
        (tmp_git_repo / name).write_text(name)
        git.git(repo, "add", ".")
        git.git(repo, "commit", "-qm", name)
    scope = qa_scope.resolve(repo, repo, "changes", {}, {})
    assert scope["base"] == baseline
    assert scope["files"] == ["first.txt", "second.txt"]


def test_pr_qa_uses_the_merge_base_and_omits_later_base_branch_changes(tmp_git_repo, monkeypatch, tmp_path):
    from common import github
    from swarm import qa_scope
    repo = str(tmp_git_repo)
    branch = git.git(repo, "branch", "--show-current").stdout.strip()
    git.git(repo, "switch", "-qc", "feature")
    (tmp_git_repo / "feature.txt").write_text("feature")
    git.git(repo, "add", ".")
    git.git(repo, "commit", "-qm", "Feature")
    work = str(tmp_path / "pr")
    git.git(repo, "clone", "--quiet", repo, work)
    git.git(repo, "switch", "-q", branch)
    (tmp_git_repo / "unrelated.txt").write_text("base")
    git.git(repo, "add", ".")
    git.git(repo, "commit", "-qm", "Base change")
    monkeypatch.setattr(github, "clone_url", lambda slug: repo)
    scope = qa_scope.resolve(work, repo, "", {}, {"kind": "pull", "base": branch, "slug": "org/example"})
    assert scope["files"] == ["feature.txt"]


def test_changes_only_dispatches_kept_tests_with_evidence_for_a_changed_file(tmp_git_repo, monkeypatch):
    from swarm import qa as tasks, qa_scope
    tests = [{"id": "matched", "coversFiles": ["src/touched.py"]},
             {"id": "unrelated", "coversFiles": ["src/untouched.py"]},
             {"id": "legacy"}]
    _kept_registry(tmp_git_repo, [{**t, "suite": "functional", "command": "node probe.mjs", "item": "probe"} for t in tests])
    monkeypatch.setattr(qa, "script_problem", lambda *args: "")
    scope = tmp_git_repo / qa_scope.MANIFEST
    scope.parent.mkdir(exist_ok=True)
    scope.write_text(json.dumps({"mode": "changes", "files": ["src/touched.py"]}))
    selected = tasks.plan_kept(str(tmp_git_repo), key="diff")
    assert [inp["job"]["id"] for inp in selected["keptInputs"].values()] == ["matched"]
    scope.write_text(json.dumps({"mode": "full"}))
    assert tasks.plan_kept(str(tmp_git_repo), key="all")["count"] == 3


def test_a_source_only_library_uses_its_snapshot_when_the_tester_marks_a_check_shared():
    app = {"kind": "library", "start": "", "url": ""}
    for test in ({"shared": True}, {"command": "qa-run --shared -- python test_note.py"}):
        assert not qa.is_shared(test, app)
        assert qa.is_shared(test, {**app, "start": "./serve", "url": "http://localhost:{PORT}"})


def test_a_qa_run_continuing_a_build_whose_setup_was_retried_gets_the_commit_range_of_the_attempt_that_ran(tmp_path, monkeypatch):
    """Build 42596559's first setup failed when Postgres restarted; QA run 20fade68 read that attempt, found no base,
    and was refused for "no recorded commit range"."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import earlier_run
    prior = {"workflowName": "swarm", "output": {"sourceHandoff": {"commit": "c" * 40, "originalHead": "a" * 40}},
             "tasks": [{"referenceTaskName": "setup", "outputData": {"error": "postmaster exit"}},
                       {"referenceTaskName": "setup", "outputData": {"base": "b" * 40}}]}
    assert earlier_run("r", prior, "")["base"] == "b" * 40
    assert earlier_run("r", {**prior, "tasks": prior["tasks"][:1]}, "")["base"] == "a" * 40   # the start it was handed


def test_a_build_fixing_a_qa_runs_findings_gets_that_runs_tests_in_place_of_any_the_tree_has(tmp_path):
    """Fix run 0d252ff0 started on master, which the console took to hold QA's branch (it changes only `.cc/qa/`, a
    harness folder): none of QA's tests was in its tree, and its five checks never ran in six rounds. A main that took
    an earlier QA run's folder has that run's tests instead."""
    from common import git
    from swarm import qa as qa_tasks
    repo, work = str(tmp_path / "repo"), str(tmp_path / "work")
    git.ensure_ready(repo)
    base = git.git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    heads, no_tests = {}, git.head(repo)
    for name in ("qa/qa-earlier", "qa/qa-this", "qa/qa-newer"):
        git.git(repo, "switch", "-q", "-c", name, base)
        os.makedirs(os.path.join(repo, ".cc", "qa", "tests", name[3:]), exist_ok=True)
        with open(os.path.join(repo, ".cc", "qa", "suites.json"), "w") as fh:
            fh.write(json.dumps({"from": name}))
        open(os.path.join(repo, ".cc", "qa", "tests", name[3:], "t.mjs"), "w").write(name)
        git.git(repo, "add", "-f", ".cc"); git.git(repo, "commit", "-q", "-m", name)
        heads[name] = git.head(repo)
    git.git(repo, "switch", "-q", base)
    git.git(repo, "merge", "-q", "--no-ff", "-m", "an earlier QA run merged", "qa/qa-earlier")   # main has its tests
    git.git(repo, "clone", "--quiet", "--no-local", repo, work)
    assert qa_tasks.restore_kept(work, repo, heads["qa/qa-this"]) == heads["qa/qa-this"]
    assert json.load(open(os.path.join(work, ".cc", "qa", "suites.json"))) == {"from": "qa/qa-this"}
    assert sorted(os.listdir(os.path.join(work, ".cc", "qa", "tests"))) == ["qa-this"]    # not the earlier run's
    assert qa_tasks.restore_kept(work, repo, heads["qa/qa-this"]) == heads["qa/qa-this"]  # a retried setup: the same
    assert qa_tasks.restore_kept(work, repo, no_tests) == ""  # a QA run that kept no tests: the tree keeps what it has
    assert json.load(open(os.path.join(work, ".cc", "qa", "suites.json"))) == {"from": "qa/qa-this"}

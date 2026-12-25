"""The measurement (the `measure` workflow) and the rounds around it: one measurement per code state (run 2bc5d0c6 ran
the whole-app check 18 times in a round)."""
from __future__ import annotations

import json
import os

from common import git


def _repo(tmp_path):
    repo = str(tmp_path / "clone")
    git.ensure_ready(repo)
    os.makedirs(os.path.join(repo, ".cc"), exist_ok=True)
    counter = tmp_path / "runs.txt"
    with open(os.path.join(repo, ".cc", "count.cjs"), "w") as fh:
        fh.write(f"require('node:fs').appendFileSync({str(counter)!r}, 'x'); console.log('ok')\n")
    with open(os.path.join(repo, ".cc", "checks.json"), "w") as fh:
        json.dump([{"id": "count", "command": "node .cc/count.cjs"}], fh)
    return repo, counter


def test_the_tree_is_committed_measured_once_and_reused_until_it_changes(run_measure, tmp_path, fake_task_input):
    repo, counter = _repo(tmp_path)
    first = run_measure(workdir=repo, label="swarm round 1")
    assert first["allGreen"] is True and first["reused"] is False and counter.read_text() == "x"
    assert ".cc/checks.json" in first["changes"]  # what the commit changed, for the architect's review
    assert git.git(repo, "status", "--porcelain").stdout.strip() == ""  # the round's work is committed
    again = run_measure(workdir=repo, label="review", previous=first)
    assert again["reused"] is True and again["tree"] == first["tree"] and counter.read_text() == "x"
    assert again["brief"] == first["brief"] and first["results"][0]["id"] in again["brief"]
    with open(os.path.join(repo, "app.txt"), "w") as fh:  # the architect changed something the check does not own
        fh.write("fix\n")
    changed = run_measure(workdir=repo, label="review", previous=first)
    assert changed["reused"] is False and changed["tree"] != first["tree"] and counter.read_text() == "x"  # its pass is kept
    with open(os.path.join(repo, ".cc", "count.cjs"), "a") as fh:  # the check's own script changed: it runs
        fh.write("// changed\n")
    own = run_measure(workdir=repo, label="review", previous=changed)
    assert own["allGreen"] is True and counter.read_text() == "xx"
    assert "review" in git.git(repo, "log", "-1", "--format=%s").stdout


def test_the_architects_verdict_settles_items_it_did_not_hand_back(tmp_path, monkeypatch, fake_task_input):
    """Run dc50a7bb: the launcher agent reported its item unfinished, the architect completed it in review
    and delivered, and the item stayed "reopened" on a delivered run's board."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import team_board as tb
    from swarm.tasks import swarm_round
    run = "run-settle"
    for iid in ("api", "launcher", "ui"):
        tb.post_item(run, "architect", {"id": iid, "title": iid})
    tb.set_state(run, "agent", "api", tb.REVIEW)
    tb.set_state(run, "agent", "launcher", tb.REOPENED)
    tb.set_state(run, "agent", "ui", tb.REOPENED)
    out = swarm_round(fake_task_input(runId=run, allGreen=False, evaluation={"structured": {
        "delivered": False, "assessment": "ui still red", "items": [{"id": "ui", "title": "ui", "brief": "fix"}]}})).output_data
    items = tb.fold_board(run)["items"]
    assert out["delivered"] is False
    assert (items["api"]["state"], items["launcher"]["state"], items["ui"]["state"]) == (tb.DONE, tb.DONE, tb.REOPENED)


def test_the_round_review_starts_where_round_reviews_delivered_and_climbs_per_undelivered_round(
        tmp_path, monkeypatch, fake_task_input):
    """Run 649fa3c8: round reviews on the cheapest rung handed back "verify" items twice before the
    strongest fixed the integration; the round review's rung is learned across runs."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import swarm_round
    resolution = {"roles": {"review": {"tiers": [{"model": "terra"}, {"model": "terra-high"}, {"model": "sol"}]}}}
    fold = lambda rnd: swarm_round(fake_task_input(runId="r1", round=rnd, modelResolution=resolution)).output_data
    assert fold(1)["roundReviewRung"] == 0 and fold(2)["roundReviewRung"] == 1  # no history: cheapest, then climb
    decide = lambda run, rung, delivered: swarm_round(fake_task_input(
        runId=run, round=1, roundReviewRung=rung, allGreen=delivered,  # a round that is not delivered has a red check
        evaluation={"structured": {"delivered": delivered, "assessment": "", "items": []}}))
    for _ in range(3):  # one undelivered round is no evidence against a rung (common/rung_policy.py MIN_TRIES)
        decide("r1", 0, False)
        decide("r1", 1, False)
    decide("r1", 2, True)
    assert fold(1)["roundReviewRung"] == 2 and fold(3)["roundReviewRung"] == 2  # learned, and capped at the top


def test_authoring_writes_the_checks_list_and_starts_one_cheap_author_per_check_and_the_adapter(tmp_path, monkeypatch,
                                                                                               fake_task_input):
    """Planning took 17+ minutes when the architect also wrote every check on the design model; it now
    lists them and authors write them in parallel on the code role's cheapest rung."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import swarm_authoring
    work = tmp_path / "clone"
    (work / ".cc" / "spec").mkdir(parents=True)
    (work / ".cc" / "spec" / "abstraction.json").write_text("{}")
    plan = {"structured": {"items": [], "checks": [
        {"id": "strings", "file": ".cc/checks/strings.mjs", "command": "node .cc/checks/strings.mjs", "scenario": "SET then GET"},
        {"id": "lists", "file": ".cc/checks/lists.mjs", "command": "node .cc/checks/lists.mjs", "scenario": "LPUSH then LRANGE"}]}}
    out = swarm_authoring(fake_task_input(workdir=str(work), plan=plan, runId="r1", ceilingUsd=40,
                                          specKind="tla")).output_data
    assert json.loads((work / ".cc" / "checks.json").read_text()) == [
        {"id": "strings", "command": "node .cc/checks/strings.mjs", "covers": []},
        {"id": "lists", "command": "node .cc/checks/lists.mjs", "covers": []}]
    assert not (work / ".cc/checks/app_starts.py").exists()
    from swarm.tasks import _authors
    refs = out["authorRefs"]
    assert refs == ["author_check_strings", "author_check_lists", "author_adapter"]
    ins = {t["taskReferenceName"]: given for t, given in _authors("r1")}
    assert all(ins[r]["modelRole"] == "code" and ins[r]["modelTier"] == 0 and ins[r]["maxBudgetUsd"] > 0 for r in refs)
    assert ins["author_adapter"]["templateKey"] == "swarm_author_adapter" and "SET then GET" in ins["author_check_strings"]["promptContext"]["check"]
    # Each author declares the learnings it was handed, as a check author (none on file here).
    assert all(ins[r]["learningsGiven"] == {"role": "check-author", "ids": []} for r in refs)


def test_check_authors_are_only_assigned_changed_proofs_even_on_redelivery(tmp_git_repo, fake_task_input):
    from common import git
    from swarm.tasks import swarm_authoring
    work = tmp_git_repo
    folder = work / ".cc" / "checks"
    folder.mkdir(parents=True)
    originals = []
    for name in ("same", "extended", "changed"):
        path = f".cc/checks/{name}.mjs"
        (work / path).write_text("console.log('seed')")
        originals.append({"id": name, "file": path, "command": f"node {path}", "level": "integration", "covers": ["old"]})
    (work / ".cc" / "checks.json").write_text(json.dumps(originals))
    git.git(str(work), "add", ".cc")
    plan = {"checks": [originals[0], {**originals[1], "covers": ["old", "new"]},
                       {**originals[2], "command": originals[2]["command"] + " --strict"}]}
    for _ in range(2):
        result = swarm_authoring(fake_task_input(workdir=str(work), plan={"structured": plan})).output_data
        assert set(result['authorRefs']) == {'author_check_extended', 'author_check_changed'}


def test_a_round_with_nothing_to_hand_out_asks_an_approver_instead_of_running_or_ending(tmp_path, monkeypatch, fake_task_input):
    """A fix run's lead issued no item and the run measured and reviewed the same tree round after round (f48b91dc);
    ending there instead ended runs INCOMPLETE with work left (9e3d4d7d). Not green and nothing to hand out: the round
    rules ask an approver, and no empty round runs (common/round_rules.py)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import swarm_round
    idle = swarm_round(fake_task_input(runId="idle-1", allGreen=False, evaluation={"structured": {
        "done": False, "assessment": "two retained checks are invalid", "items": []}})).output_data
    assert idle["stop"] is False and idle["delivered"] is False and idle["ask"] == "rounds" and idle["askBudget"]
    busy = swarm_round(fake_task_input(runId="idle-2", allGreen=False, maxRounds=5, round=1, evaluation={"structured": {
        "done": False, "assessment": "one more fix", "items": [{"id": "fix-x", "title": "x", "description": "d"}]}})).output_data
    assert busy["stop"] is False and busy["ask"] == "" and [x["id"] for x in busy["items"]] == ["fix-x"]


def _checks_tree(tmp_path, checks: dict) -> str:
    import json as _json
    from common import git
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    import os
    os.makedirs(os.path.join(work, ".cc", "checks"), exist_ok=True)
    for name, body in checks.items():
        open(os.path.join(work, ".cc", "checks", name), "w").write(body)
    open(os.path.join(work, ".cc", "checks.json"), "w").write(_json.dumps(
        [{"id": n.split(".")[0], "command": f"sh .cc/checks/{n}"} for n in checks]))
    open(os.path.join(work, "app.txt"), "w").write("v1\n")
    return work



def test_after_a_review_that_changed_only_checks_a_passing_check_is_not_run_again(run_measure, tmp_path, fake_task_input):
    """A lead's review repaired two check scripts; the full second run took 2.4 to 4 minutes a round."""
    import os
    count = tmp_path / "ran"
    counting = f"echo x >> {count}\n"
    work = _checks_tree(tmp_path, {"good.sh": counting, "bad.sh": "exit 1\n"})
    first = run_measure(workdir=work, label="measure")
    assert count.read_text().count("x") == 1
    open(os.path.join(work, ".cc", "checks", "bad.sh"), "w").write("exit 0\n")     # the review fixes a check
    second = run_measure(workdir=work, label="remeasure", previous=first)
    by = {r["id"]: r for r in second["results"]}
    assert count.read_text().count("x") == 1                                      # the passing check was not run again
    assert by["good"]["exitCode"] == 0 and "changed no product file" in by["good"]["note"] and by["bad"]["exitCode"] == 0
    assert second["allGreen"] is True
    open(os.path.join(work, "app.txt"), "w").write("v2\n")                         # product code changed: a pass is kept
    run_measure(workdir=work, label="remeasure", previous=second)
    assert count.read_text().count("x") == 1
    open(os.path.join(work, ".cc", "checks", "good.sh"), "a").write("# changed\n")  # its own script changed: it runs
    run_measure(workdir=work, label="remeasure", previous=second)
    assert count.read_text().count("x") == 2


def test_a_check_that_hung_is_not_run_again_alone():
    """Two checks that hung five minutes each round would cost twice that if every failure ran again alone."""
    from swarm.tasks import _runs_again_alone
    check = {"id": "a", "command": "node a.mjs"}
    assert _runs_again_alone(check, {"exitCode": 1})
    assert not _runs_again_alone(check, {"exitCode": 1, "stalled": True})
    assert not _runs_again_alone(check, {"exitCode": 1, "overran": True})
    assert not _runs_again_alone(check, {"exitCode": 0})


def test_a_failure_that_cannot_be_a_clash_is_not_run_again_alone():
    """The baseline of a run fixing 134 QA findings re-ran 103 failed checks one by one for over ten minutes, and 79
    failed alone exactly as before (run 9159e0bc): a check in its own copy, or one that already failed alone, is not
    run again."""
    from swarm.tasks import _runs_again_alone
    qa = {"id": "q", "command": ".cc-cache/bin/qa-run --tree -- python3 t.py"}
    assert not _runs_again_alone(qa, {"exitCode": 1})
    assert _runs_again_alone({"id": "s", "command": ".cc-cache/bin/qa-run --shared -- python3 t.py"}, {"exitCode": 1})
    known = {"id": "k", "command": "node k.mjs"}
    assert not _runs_again_alone(known, {"exitCode": 1}, {("k", "node k.mjs")})
    assert _runs_again_alone(known, {"exitCode": 1}, {("k", "node other.mjs")})


def test_every_check_green_after_the_leads_own_repair_is_delivered(tmp_path, monkeypatch, fake_task_input):
    """Run 967b2240: the lead repaired the last red check in its review and asked for nothing more; the second
    measurement had 18 of 18 green; the run ended INCOMPLETE because the lead had not said "delivered"."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import swarm_round
    out = swarm_round(fake_task_input(runId="green-1", allGreen=True, evaluation={"fileChanges": [{"path": ".cc/checks/a.mjs", "status": "M"}],
        "structured": {"delivered": False, "assessment": "the last failure was a check defect, fixed", "items": []}})).output_data
    assert out["delivered"] is True and out["stop"] is True
    red = swarm_round(fake_task_input(runId="green-2", allGreen=False, evaluation={"structured": {
        "delivered": True, "assessment": "done", "items": []}})).output_data
    assert red["delivered"] is False                                      # never delivered over a red check
    more = swarm_round(fake_task_input(runId="green-3", allGreen=True, evaluation={"structured": {
        "delivered": False, "assessment": "green, but the request asks for more", "items": [{"id": "x", "title": "x", "description": "d"}]}})).output_data
    assert more["delivered"] is False and more["stop"] is False           # the lead asked for more work


def test_a_follow_up_starts_from_the_earlier_trees_dependencies_and_its_last_measurement(tmp_path, monkeypatch):
    """A follow-up's baseline ran every check on a bare checkout: eighteen checks each running `npm ci` into the
    same tree, all failing, then again one by one, for more than five minutes before any work (run 717aa225)."""
    import os
    from common import conductor_config, git
    from swarm import tasks
    src, work = str(tmp_path / "earlier"), str(tmp_path / "now")
    for d in (src, work):
        git.ensure_ready(d)
        open(os.path.join(d, ".gitignore"), "w").write("node_modules/\napps/api/dist/\n.cc-cache/\n")
    os.makedirs(os.path.join(src, "node_modules", "left-pad"))
    open(os.path.join(src, "node_modules", "left-pad", "index.js"), "w").write("module.exports = 1\n")
    os.makedirs(os.path.join(src, "apps", "api", "dist"))
    open(os.path.join(src, "apps", "api", "dist", "main.js"), "w").write("built\n")
    os.makedirs(os.path.join(src, "secrets"))                                   # not ignored, not a dependency
    os.makedirs(os.path.join(src, ".cc-cache"))
    open(os.path.join(src, tasks.CHECK_TIMES), "w").write('{"a|node a.mjs": [2.0]}')
    last = {"results": [{"id": "a", "command": "node a.mjs", "exitCode": 0}], "tree": "abc", "allGreen": True}
    prior = {"tasks": [{"referenceTaskName": "setup", "outputData": {"workdir": src}},
                       {"referenceTaskName": "remeasure__3", "outputData": last}]}
    monkeypatch.setattr(conductor_config, "api", lambda method, path, body=None, **k: prior)
    warmed, previous, brief, earlier = tasks._warm_from("earlier-run", work)
    assert sorted(warmed) == ["apps/api/dist", "node_modules"]
    assert open(os.path.join(work, "node_modules", "left-pad", "index.js")).read() == "module.exports = 1\n"
    assert os.path.isfile(os.path.join(work, tasks.CHECK_TIMES)) and not os.path.exists(os.path.join(work, "secrets"))
    assert previous == {"results": last["results"], "tree": "abc", "allGreen": True, "summary": None}
    assert earlier["run"] == "earlier-run" and earlier["brief"].startswith("WHERE THE EARLIER RUN STOPPED")
    assert tasks._warm_from("", work) == ([], {}, "", {})                       # not a follow-up
    import json
    wf = json.load(open(os.path.join(os.path.dirname(__file__), "..", "workflows", "swarm.json")))
    baseline = next(t for t in wf["tasks"] if t["taskReferenceName"] == "baseline")
    assert baseline["inputParameters"]["previous"] == "${setup.output.previousMeasure}"



def test_a_resumed_runs_lead_is_told_where_the_earlier_run_stopped_and_not_to_replan():
    """Each continuation's lead re-audited the whole request before handing out work (2.6 to 5.3 minutes)."""
    from swarm import tasks
    decide = {"overBudget": True, "spentUsd": 60.29, "assessment": "Startup and login block most API checks.",
              "items": [{"id": "platform-auth", "title": "Fix login", "brief": "The login envelope is wrong."}]}
    results = [{"id": "ui", "exitCode": 0}, {"id": "api", "exitCode": 1, "output": "FAIL: expected 200, got 401\n"}]
    brief = tasks.resume_brief("c9392275-xyz", {"input": {"ceilingUsd": 60}}, decide, results)
    assert brief.startswith("WHERE THE EARLIER RUN STOPPED (run c9392275): it spent its ceiling ($60.29 of $60). 1 of 2 checks pass.")
    assert "Passing (leave alone): ui" in brief and "- api: FAIL: expected 200, got 401" in brief
    assert "Its lead's last review: Startup and login block most API checks." in brief
    assert "- platform-auth: Fix login. The login envelope is wrong." in brief
    assert "DO NOT RE-PLAN, RE-DESIGN OR RE-AUDIT THE REQUEST" in tasks.RESUME_NOTE and "WHOLE request" not in tasks.RESUME_NOTE
    assert tasks.resume_brief("x", {}, {}, []) == ""



def test_where_the_earlier_run_stopped_reaches_the_first_rounds_review_only(tmp_path, monkeypatch, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.tasks import swarm_round
    assert swarm_round(fake_task_input(runId="rn", round=1, resumeNote="WHERE IT STOPPED")).output_data["resumeNote"] == "WHERE IT STOPPED"
    assert swarm_round(fake_task_input(runId="rn", round=2, resumeNote="WHERE IT STOPPED")).output_data["resumeNote"] == ""


def test_after_a_review_that_names_more_work_nothing_runs_again_whether_or_not_it_changed_the_tree(run_measure, tmp_path, fake_task_input):
    """Run b8d40519 re-ran 68 checks for 25 minutes after a review that named three items. A review that changed
    nothing is not measured again: the next round measures after its work. One that changed the tree is, so the next
    round's items are written from what is red after the lead's own fix (run 818d5085's round 1 started five sessions
    with no failure to work from); what the round's measurement ran to a pass is carried, not run again."""
    repo, counter = _repo(tmp_path)
    first = run_measure(workdir=repo, label="swarm round 1")
    more = {"structured": {"delivered": False, "items": [{"id": "next", "title": "next"}]}}
    same = run_measure(workdir=repo, label="review", stage="remeasure", previous=first, evaluation=more)
    assert same["skipped"] is True and same["allGreen"] is False and counter.read_text() == "x"  # nothing ran
    with open(os.path.join(repo, "app.txt"), "w") as fh:  # the review changed something
        fh.write("fix\n")
    after = run_measure(workdir=repo, label="review", stage="remeasure", previous=first, evaluation=more)
    assert not after.get("skipped") and after["allGreen"] is True and counter.read_text() == "x"  # carried, not run
    assert [bool(r.get("carried")) for r in after["results"] if r["id"] == "count"] == [True]
    assert git.git(repo, "status", "--porcelain").stdout.strip() == "" and after["tree"] != first["tree"]  # committed
    with open(os.path.join(repo, "app.txt"), "w") as fh:
        fh.write("fix 2\n")
    done = {"structured": {"delivered": True, "items": []}}
    final = run_measure(workdir=repo, label="review", stage="remeasure", previous=after, evaluation=done)
    assert final["reused"] is False and final["allGreen"] is True and counter.read_text() == "x"  # its pass stands


def test_a_tree_measured_before_keeps_its_passing_checks_and_runs_the_rest(run_measure, tmp_path, fake_task_input):
    """Run b8d40519's fourth round had no item and re-ran all 71 checks for 19 minutes to retry the one red check
    its third round left on the same tree. Run fc452278 re-ran 106 red checks on an unchanged tree: a failure on the same
    tree is kept too, until something it may depend on outside the tree changes (a permission granted on the run)."""
    repo = str(tmp_path / "clone")
    git.ensure_ready(repo)
    os.makedirs(os.path.join(repo, ".cc"), exist_ok=True)
    runs = tmp_path / "runs.txt"
    flag = tmp_path / "red"
    flag.write_text("1")
    with open(os.path.join(repo, ".cc", "ok.cjs"), "w") as fh:
        fh.write(f"require('node:fs').appendFileSync({str(runs)!r}, 'o')\n")
    with open(os.path.join(repo, ".cc", "flaky.cjs"), "w") as fh:
        fh.write(f"require('node:fs').appendFileSync({str(runs)!r}, 'f'); "
                 f"process.exit(require('node:fs').existsSync({str(flag)!r}) ? 1 : 0)\n")
    checks = [{"id": "ok", "command": "node .cc/ok.cjs"}, {"id": "flaky", "command": "node .cc/flaky.cjs"}]
    with open(os.path.join(repo, ".cc", "checks.json"), "w") as fh:
        json.dump(checks, fh)
    first = run_measure(workdir=repo, label="round 3")
    assert first["allGreen"] is False and sorted(runs.read_text()) == sorted("off")  # flaky failed, ran alone again
    flag.unlink()
    runs.write_text("")
    same = run_measure(workdir=repo, label="round 4")  # nothing changed, nothing granted
    assert same["tree"] == first["tree"] and same["allGreen"] is False and runs.read_text() == ""  # nothing ran
    assert [r["note"] for r in same["results"] if r["id"] == "flaky"][0].startswith("failed on this same tree")
    # A permission granted on the run since: what the red check depends on may have changed, so it runs again.
    import time
    from common import blackboard as bb
    time.sleep(0.05)
    bb.post_fact("test-wf-id", "human:approver", "permission_decision", {"id": "p1", "kind": "network", "decision": "grant"})
    again = run_measure(workdir=repo, label="round 5")
    assert again["tree"] == first["tree"] and again["allGreen"] is True
    assert runs.read_text() == "f"  # only the red one ran
    assert [r["note"] for r in again["results"] if r["id"] == "ok"] == ["passed on this same tree in the last measurement"]
    # A changed tree keeps both passes: neither check nor its own files changed (build, test once, then targeted).
    with open(os.path.join(repo, "app.txt"), "w") as fh:
        fh.write("change\n")
    runs.write_text("")
    changed = run_measure(workdir=repo, label="round 6")
    assert changed["tree"] != first["tree"] and runs.read_text() == "" and changed["allGreen"] is True


def test_after_the_build_a_round_re_tests_only_what_it_targets_and_delivery_runs_nothing_again(run_measure, tmp_path, fake_task_input):
    """Build, test everything once, then targeted fixes (the person's rule, 2026-11-30): run 506ffa5f re-ran all 177
    checks at each delivery attempt (541 s, 622 s) after rounds that changed a few files."""
    repo = str(tmp_path / "clone")
    git.ensure_ready(repo)
    os.makedirs(os.path.join(repo, ".cc"), exist_ok=True)
    runs, flag = tmp_path / "runs.txt", tmp_path / "red"
    flag.write_text("1")
    with open(os.path.join(repo, ".cc", "ok.cjs"), "w") as fh:
        fh.write(f"require('node:fs').appendFileSync({str(runs)!r}, 'o')\n")
    with open(os.path.join(repo, ".cc", "fix.cjs"), "w") as fh:
        fh.write(f"require('node:fs').appendFileSync({str(runs)!r}, 'f'); "
                 f"process.exit(require('node:fs').existsSync({str(flag)!r}) ? 1 : 0)\n")
    with open(os.path.join(repo, ".cc", "checks.json"), "w") as fh:
        json.dump([{"id": "ok", "command": "node .cc/ok.cjs"}, {"id": "fix", "command": "node .cc/fix.cjs"}], fh)
    one = run_measure(workdir=repo, label="round 1", incremental=True)
    assert one["allGreen"] is False and "o" in runs.read_text()
    with open(os.path.join(repo, "app.txt"), "w") as fh:  # round 2 fixes the broken one
        fh.write("fix\n")
    flag.unlink()
    runs.write_text("")
    two = run_measure(workdir=repo, label="round 2", incremental=True, previous=one)
    assert two["tree"] != one["tree"] and runs.read_text() == "f"  # only the red one: the pass is kept
    assert two["allGreen"] is True and [r["id"] for r in two["results"] if r.get("carried")] == ["ok"]
    runs.write_text("")
    done = {"structured": {"delivered": True, "items": []}}
    final = run_measure(workdir=repo, label="review", previous=two, evaluation=done)
    assert runs.read_text() == "" and final["allGreen"] is True  # delivery runs nothing again


def test_a_fix_run_of_a_qa_run_plans_its_work_and_is_handed_where_qa_ended(tmp_path, monkeypatch, fake_task_input):
    """Every continuation names the run it continues (console prepare_continuation); only a build resumes from it."""
    import json
    import os
    from common import conductor_config, context_pack, git
    from swarm import tasks
    repo = str(tmp_path / "repo")
    git.ensure_ready(repo)
    os.makedirs(os.path.join(repo, ".cc"))
    open(os.path.join(repo, ".cc", "checks.json"), "w").write(json.dumps([{"id": "a", "command": "node a.mjs"}]))
    git.git(repo, "add", "-A")
    git.git(repo, "commit", "-qm", "checks")
    head = git.head(repo)
    prior = {"workflowName": "qa", "status": "COMPLETED", "tasks": [],
             "output": {"verdict": "DEFECTS", "assessment": "QA confirmed 3 defects: the server dies on a bad path.",
                        "sourceHandoff": {"commit": head}}}
    monkeypatch.setattr(conductor_config, "api", lambda method, path, body=None, **k: prior)
    out = tasks.swarm_setup(fake_task_input(repoPath=repo, description="Fix what QA run qa-1 found", runId="fix-0001",
                                            continueFrom="qa-1")).output_data
    assert out["resume"] == "new" and out["resumeNote"] == ""
    pack = context_pack.build(out["workdir"])
    assert "## Since the earlier run (qa qa-1, DEFECTS)" in pack and "the server dies on a bad path" in pack
    assert "Nothing has changed since it ended" in pack


def test_red_checks_the_lead_left_untouched_are_handed_out_and_never_end_the_run(tmp_path, monkeypatch, fake_task_input):
    """Build e9d57ac4's lead saw a round measurement of carried passes, handed out nothing, and the delivery measurement
    found 18 red checks: the run ended INCOMPLETE with six rounds and $64 left. Rule #1: the harness hands them out."""
    import json as _json
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import measure_plan
    from swarm.tasks import swarm_round
    work = tmp_path / "w"
    (work / ".cc-cache").mkdir(parents=True)
    (work / measure_plan.LAST_MEASUREMENT).write_text(_json.dumps({"tree": "t", "results": [
        {"id": "schedule-targets", "command": "bash a.sh", "exitCode": 1, "output": "does not implement seam.Ingress"},
        {"id": "qa-drain-null", "command": "bash b.sh", "exitCode": 1, "output": "drain is not a field"},
        {"id": "qa-push-key", "command": "bash c.sh", "exitCode": 69, "output": "wrong type for method"},
        {"id": "platform-smoke", "command": "node d.mjs", "exitCode": 0, "output": "PASS"}]}))
    out = swarm_round(fake_task_input(runId="red-1", allGreen=False, workdir=str(work), evaluation={"structured": {
        "delivered": True, "assessment": "nothing in the measurement failed", "items": []}})).output_data
    assert out["stop"] is False and out["delivered"] is False
    assert [(x["id"], x["title"]) for x in out["items"]] == [
        ("red-qa", "Make the 2 red qa check(s) pass"), ("red-schedule", "Make the 1 red schedule check(s) pass")]
    assert "drain is not a field" in out["items"][0]["brief"] and "platform-smoke" not in json_dump(out["items"])
    assert out["items"][0]["fixes"] == ["qa-drain-null", "qa-push-key"]


def test_a_check_the_lead_rules_invalid_is_retired_and_no_longer_stands_in_the_way(tmp_path, monkeypatch, fake_task_input):
    """Run f48b91dc's lead ruled two QA tests invalid, retired neither, and the run ended INCOMPLETE."""
    import json as _json
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm import spec
    from swarm.tasks import swarm_round
    work = tmp_path / "w"
    (work / ".cc").mkdir(parents=True)
    (work / spec.CHECKS_FILE).write_text(_json.dumps([{"id": "qa-wrong", "command": "x"}, {"id": "keep", "command": "y"}]))
    out = swarm_round(fake_task_input(runId="retire-1", allGreen=False, workdir=str(work), evaluation={"structured": {
        "delivered": False, "assessment": "qa-wrong tests a route the design removed", "items": [],
        "retireChecks": ["qa-wrong", "no-such-check"]}})).output_data
    assert [c["id"] for c in spec.read_checks(str(work))] == ["keep"]
    # A retired check is no longer a check: with nothing else red and no more work named, the run is delivered in that
    # round (run 5a80e3ac asked an approver for "rounds" twice with 117 of 118 checks green and the 118th retired).
    assert out["delivered"] is True


def json_dump(value) -> str:
    import json as _json
    return _json.dumps(value)



def test_an_item_never_waits_on_one_that_can_only_start_after_it():
    """Run 71e837ff: json-api-core was held waiting for json-api-routes, which was queued until json-api-core landed."""
    from swarm.tasks import _depends_on
    deps = {"json-api-routes": ["json-api-core", "core-skeleton"], "web-api": ["json-api-routes"], "json-api-core": ["core-skeleton"]}
    assert _depends_on(deps, "json-api-routes", "json-api-core")
    assert _depends_on(deps, "web-api", "json-api-core")  # through another item
    assert not _depends_on(deps, "json-api-core", "json-api-routes")
    assert not _depends_on(deps, "core-skeleton", "json-api-core")


def test_a_seed_item_is_asked_for_on_a_products_first_build_only(tmp_path):
    """Run 879209df, continuing delivered build 71e837ff with nothing to do, had to rebuild `store-sample` because the
    plan gate asked every build for a seed item."""
    from common import git
    from swarm import tasks
    work = str(tmp_path / "app")
    git.ensure_ready(work)
    os.makedirs(os.path.join(work, tasks.MOCKS_DIR))
    os.makedirs(os.path.join(work, "product", "ux", "data"))
    with open(os.path.join(work, tasks.MOCKS_DIR, "01-list.html"), "w") as fh:
        fh.write('<html data-journey="J1"></html>')
    plan = {"items": [], "checks": [{"id": tasks.SCREENS_CHECK}],
            "screens": [{"mock": "01-list.html", "route": "/list"}]}
    assert any("seeds the app" in p for p in tasks.screen_problems(work, plan))  # the first build
    os.makedirs(os.path.join(work, ".cc"), exist_ok=True)
    with open(os.path.join(work, tasks.SCREENS_FILE), "w") as fh:
        fh.write('[{"mock": "01-list.html", "route": "/list"}]')
    git.git(work, "add", "-A")
    git.git(work, "commit", "-qm", "first build planned the screens and seeded the app")
    assert not any("seeds the app" in p for p in tasks.screen_problems(work, plan))  # a later run on that tree


def test_the_app_is_built_once_for_every_check_and_not_again_on_the_same_tree(tmp_path):
    """Run 3bf9ae76's checks each built the same Next.js tree: eight builds per measurement."""
    import sys
    from common import check_execution
    from swarm import tasks as st
    (tmp_path / ".cc").mkdir()
    builds = tmp_path / "builds.txt"
    script = tmp_path / "build.py"
    script.write_text(f"open({str(builds)!r}, 'a').write('built\\n')\n")
    (tmp_path / ".cc" / "build.json").write_text(json.dumps(
        {"command": f"{sys.executable} {script}", "env": {"NEXT_DIST_DIR": ".cc-cache/next-build"}}))
    env = check_execution.inherited_environment()
    built, outcome = st._shared_build(str(tmp_path), "tree-a", env, check_execution)
    assert built == {"NEXT_DIST_DIR": ".cc-cache/next-build", "APP_BUILT": "1"} and outcome["ok"]
    built, outcome = st._shared_build(str(tmp_path), "tree-a", env, check_execution)
    assert outcome["kept"] and builds.read_text().count("built") == 1  # the same tree is not built again
    st._shared_build(str(tmp_path), "tree-b", env, check_execution)
    assert builds.read_text().count("built") == 2  # a new tree is


def test_a_failed_shared_build_leaves_each_check_to_build_for_itself(tmp_path):
    import sys
    from common import check_execution
    from swarm import tasks as st
    (tmp_path / ".cc").mkdir()
    (tmp_path / ".cc" / "build.json").write_text(json.dumps(
        {"command": f"{sys.executable} -c raise_SystemExit_3".replace("raise_SystemExit_3", "'raise SystemExit(3)'"),
         "env": {"X": "1"}}))
    built, outcome = st._shared_build(str(tmp_path), "tree-a", check_execution.inherited_environment(), check_execution)
    assert built == {} and outcome["ok"] is False and outcome["exitCode"] == 3
    assert st._shared_build(str(tmp_path / "none"), "t", {}, check_execution) == ({}, None)  # no build.json


def test_a_round_whose_planned_items_never_ran_is_measured_incrementally(monkeypatch):
    """Run 3bf9ae76's ninth round planned eleven items, none ran, and its measurement re-ran all 122 checks. After the
    run was retried its items were round 14 while the measurement was `measure__15`: the round is the board's."""
    import types
    from common import blackboard as bb
    from swarm import tasks as st
    reports = {9: [], 10: [{"item": "page", "kind": "ui"}], 11: [{"item": "f", "kind": "fix"}],
               14: [{"item": "page", "kind": "ui"}]}
    dispatched: list[int] = []
    monkeypatch.setattr(st, "_round_facts", lambda run, rnd, kind: reports.get(rnd, []) if kind == st.REPORT_KIND else [])
    monkeypatch.setattr(bb, "read_facts", lambda run, kind=None: [{"data": {"round": r}} for r in dispatched])
    from swarm import measure
    for rnd, expected in ((9, False), (10, True), (11, False)):
        dispatched.append(rnd)
        assert measure.built_this_round("run", rnd, "") is expected, rnd
    dispatched += [12, 13, 14, 14]  # the retry dispatched round 14 again, as loop iteration 15
    assert measure.built_this_round("run", 15, "") is True


def test_a_screen_the_lead_retires_is_no_longer_compared_or_handed_out(tmp_path):
    """`retireChecks` dropped `screen:<id>` silently (they are not checks in checks.json): run ede70998's lead retired 55
    screens in round 8 and rounds 9 to 11 handed the same screens out again, each closed with no page change."""
    from common import screen_match
    from swarm import tasks as st
    (tmp_path / ".cc").mkdir()
    (tmp_path / ".cc" / "checks.json").write_text(json.dumps([{"id": "unit", "command": "true"}]))
    rows = [{"mock": "05-dashboard.html", "route": "/"}, {"mock": "62a-sso.html", "route": "/sso"},
            {"mock": "07-people.html", "route": "/people"}]
    (tmp_path / ".cc" / "screens.json").write_text(json.dumps(rows))
    gone = st._retire_checks(str(tmp_path), "", 8, {"retireChecks": ["screen:05", "screen:62a-sso", "screen:99"],
                                                    "assessment": "seed wins; stale mock copy"})
    assert gone == ["screen:05-dashboard", "screen:62a-sso"]
    saved = json.loads((tmp_path / ".cc" / "screens.json").read_text())
    assert [bool(r.get("retired")) for r in saved] == [True, True, False]
    assert saved[0]["route"] == "/"  # still in the table: screens-render still opens it
    mocks = tmp_path / "product" / "ux" / "screens"
    mocks.mkdir(parents=True)
    for r in saved:
        (mocks / r["mock"].replace(".html", ".contract.json")).write_text("{}")
    ids = [r["id"] for r in screen_match.results(str(tmp_path), saved, mocks_dir="product/ux/screens",
                                                 shots_dir=".cc-cache/screens")]
    assert ids == ["screen:07-people"]  # only the screen still in play is compared


def test_a_hold_lifts_when_what_it_waited_for_is_done_and_the_lead_sees_every_open_planned_item(tmp_path, monkeypatch):
    """Run 100c919e: 42 items stayed "held" behind four items the architect had since completed, and the round's review
    saw only that round's items, so 104 planned items stood still while each round handed out two to four repairs."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import team_board as tb
    from swarm import tasks as st
    run = "run-held"
    for iid, deps in (("core", []), ("a", ["core"]), ("b", ["core", "other"]), ("other", []), ("c", [])):
        tb.post_item(run, "architect", {"id": iid, "title": iid, "dependsOn": deps})
    tb.set_state(run, "harness", "a", tb.BLOCKED, reason="held: it waits for core, which its review did not accept")
    tb.set_state(run, "harness", "b", tb.BLOCKED, reason="held: it waits for core, which its review did not accept")
    tb.set_state(run, "harness", "c", tb.BACKLOG, reason="waits for a free slot")
    assert st.release_held(run, tb.fold_board(run)["items"]) == []          # core is not done yet: the holds stand
    tb.set_state(run, "architect", "core", tb.DONE, reason="the architect completed it in review")
    assert sorted(st.release_held(run, tb.fold_board(run)["items"])) == ["a", "b"]
    items = tb.fold_board(run)["items"]
    assert items["a"]["state"] == tb.BACKLOG and items["a"]["reason"].startswith("ready: core")
    assert items["b"]["reason"] == "core is done now; it still waits for other"
    rows = st.still_open(items, reported={"c"})
    assert sorted(r["item"] for r in rows) == ["a", "b", "other"] and all(r["earlierRound"] for r in rows)


def test_every_open_planned_item_of_an_earlier_round_joins_the_round_with_its_dependencies_and_a_replaced_one_is_closed(
        tmp_path, monkeypatch):
    """Run 100c919e's round 9 ran 2 items in a width of 10 for over an hour while 61 planned items waited, and run
    9ba7a2cf's round 5 ran 2 while ten waited, some held for good (2026-12-03): only ready items joined, and only as
    many as the round had free slots. Now every open one joins, waiting or held, and the round's graph orders them."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, team_board as tb
    from swarm import tasks as st
    run = "run-carry"
    plan = [{"id": "core", "brief": "core"}, {"id": "api", "brief": "build the api", "dependsOn": ["core"]},
            {"id": "ui", "brief": "build the ui", "dependsOn": ["api"]}, {"id": "old", "brief": "superseded"},
            {"id": "docs", "brief": "write docs"}, {"id": "held-one", "brief": "held"},
            {"id": "journey-j3", "brief": "walk the journey", "fixes": ["journey-j3"]}]   # QA's: it fixes a journey check
    bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 1, "items": plan})
    # sample-data-seed lists itself in `replaces` when handed out again (run 9ba7a2cf): it is not replaced by itself.
    bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 2, "items": [
        {"id": "fix-old", "replaces": ["old"]}, {"id": "sample-data-seed", "brief": "seed", "replaces": ["sample-data-seed"]}]})
    for x in plan + [{"id": "sample-data-seed"}]:
        tb.post_item(run, "architect", {"id": x["id"], "title": x["id"], "dependsOn": x.get("dependsOn", [])})
        tb.set_state(run, "harness", x["id"], tb.BACKLOG, reason="waits for a free slot")
    tb.set_state(run, "architect", "core", tb.DONE, reason="the architect accepted it")
    tb.set_state(run, "harness", "held-one", tb.BLOCKED, reason="held: it waits for core, which its review did not accept")
    got = {x["id"]: x for x in st.open_planned(run, 3, exclude={"docs"})}
    assert sorted(got) == ["api", "held-one", "sample-data-seed", "ui"]   # waiting, held and self-listed, not only ready
    assert got["api"]["brief"] == "build the api" and got["api"]["dependsOn"] == ["core"] and got["ui"]["dependsOn"] == ["api"]
    board = tb.fold_board(run)["items"]
    assert board["old"]["state"] == tb.DONE and board["old"]["reason"].startswith("replaced: fix-old does this work")
    assert board["sample-data-seed"]["state"] == tb.BACKLOG
    assert board["journey-j3"]["state"] == tb.BACKLOG and board["journey-j3"]["reason"].startswith("QA's")   # not built
    # In the round's graph a dependency on a done item is met and dropped: api starts at once, ui after it.
    deps, loosened = st._graph(list(got.values()), board)
    assert deps["api"] == [] and deps["ui"] == ["api"] and "api" not in loosened


def test_a_rounds_graph_holds_the_leads_items_and_every_open_planned_item_never_nested_in_running_ones(
        tmp_path, monkeypatch, round_graph):
    """Started inside running items, run 100c919e's planned items nested 89 runs ten deep and the round could not end
    for three hours (2026-12-03): they are the round's own items, in its one graph."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, team_board as tb
    from swarm import tasks as st
    run = "run-topup"
    plan = [{"id": f"p{n}", "brief": f"planned {n}"} for n in range(6)]
    bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 1, "items": plan})
    for x in plan:
        tb.post_item(run, "architect", {"id": x["id"], "title": x["id"]})
        tb.set_state(run, "harness", x["id"], tb.BACKLOG, reason="waits for a free slot")
    monkeypatch.setattr(st, "_affordable", lambda run, rnd, ceiling, roots: (roots, [], 0))
    out, _ = st._dispatch({"runId": run, "maxWidth": 4, "workdir": str(tmp_path)}, [{"id": "fix-a", "brief": "fix it"}], 2,
                          protect=False)
    before, _ = round_graph(out)
    refs = sorted(before)
    assert refs == sorted(["item_fix-a_r2"] + [f"item_p{n}_r2" for n in range(6)])   # every one, past the width
    graph = (st._round_facts(run, 2, st.ROUND_KIND) or [{}])[-1]
    assert len(graph["items"]) == 7 and graph["compiled"] is True   # reported, measured and reviewed with the round
    assert sorted(c["item"] for c in st._round_facts(run, 2, st.CLAIM_KIND)) == sorted(["fix-a"] + [f"p{n}" for n in range(6)])


def test_a_follow_ups_first_review_is_told_the_earlier_runs_open_planned_items_and_no_qa_repairs(tmp_path, monkeypatch):
    """Run 9ba7a2cf's first round rebuilt 100c919e's journey and load repairs and never saw its 63 open planned items."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import team_board as tb
    from swarm import tasks as st
    prior = "run-prior"
    for iid, state in (("api-store", tb.BACKLOG), ("ui-list", tb.REOPENED), ("journey-j5", tb.BACKLOG), ("done-one", tb.DONE)):
        tb.post_item(prior, "architect", {"id": iid, "title": iid})
        tb.set_state(prior, "harness", iid, state, reason=tb.QA_HANDOFF + " a journey" if iid == "journey-j5" else "x")
    decide = {"items": [{"id": "repair-j6-registration-500", "title": "Repair J6"},
                        {"id": "repair-tree", "title": "Repair the execution tree", "fixes": ["conductor-execution-tree"]},
                        {"id": "fix-load", "title": "Load", "fixes": ["load-10k"]}]}
    brief = st.resume_brief(prior, {"input": {}}, decide, [{"id": "journey-j5", "exitCode": 1, "output": "x"},
                                                            {"id": "server-smoke", "exitCode": 0}])
    assert "repair-tree" in brief and "repair-j6" not in brief and "fix-load" not in brief
    assert "api-store (backlog)" in brief and "ui-list (reopened)" in brief and "journey-j5" not in brief and "done-one" not in brief
    monkeypatch.setattr(st, "brief_of_run", lambda run: "NEW BRIEF")
    from common import conductor_config
    monkeypatch.setattr(conductor_config, "api", lambda m, p, b=None: {"input": {"continueFrom": prior}})
    assert st.fresh_resume_note("run-new", "OLD NOTE").endswith("NEW BRIEF")
    assert st.fresh_resume_note("run-new", "") == ""                    # not a continuation: no note


def test_qa_work_is_never_built_and_a_follow_up_starts_from_the_earlier_runs_open_plan(tmp_path, monkeypatch):
    """Run 9ba7a2cf's lead handed out journey repairs again and its board never held 100c919e's 63 open items."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, team_board as tb
    from swarm import tasks as st
    assert st.qa_only_item({"id": "repair-j5", "fixes": ["journey-j5"]})
    # Never by its id alone: a build item named for screens or a journey is build work (2026-12-04).
    assert not any(st.qa_only_item({"id": i}) for i in ("load-tuning", "android-screens-home", "j2-lead-api"))
    assert not st.qa_only_item({"id": "repair-tree", "fixes": ["conductor-execution-tree", "journey-j7"]})
    prior, run = "run-a", "run-b"
    plan = [{"id": "core"}, {"id": "api", "dependsOn": ["core"]}, {"id": "ui", "dependsOn": ["api"]},
            {"id": "journey-j3", "fixes": ["journey-j3"]}, {"id": "repair-j6", "fixes": ["journey-j6"]}]
    bb.post_fact(prior, "harness", st.ROUND_KIND, {"round": 1, "items": plan})
    for x in plan:
        tb.post_item(prior, "architect", {"id": x["id"], "title": x["id"], "dependsOn": x.get("dependsOn", [])})
        tb.set_state(prior, "harness", x["id"], tb.BACKLOG, reason="x")
    tb.set_state(prior, "architect", "core", tb.DONE, reason="accepted")
    assert sorted(st.seed_from(prior, run)) == ["api", "ui"]          # QA's work left out; core is done
    items = tb.fold_board(run)["items"]
    assert items["api"]["dependsOn"] == [] and items["ui"]["dependsOn"] == ["api"]   # done dependencies dropped
    assert {x["id"]: x["dependsOn"] for x in st.open_planned(run, 1, set())} == {"api": [], "ui": ["api"]}
    assert st.seed_from(prior, run) == []                              # once


def test_go_modules_live_in_the_tree_and_come_first_from_the_hosts_cache(tmp_path, monkeypatch):
    """Run 9ba7a2cf's agents could not `go build`: Go wrote module lookups to ~/go/pkg/mod, which the sandbox refuses."""
    from common import stacks
    host = tmp_path / "host-mod"
    (host / "cache" / "download").mkdir(parents=True)
    monkeypatch.setattr(stacks, "_HOST_GOMODCACHE", [str(host)])
    monkeypatch.delenv("GOPROXY", raising=False)
    monkeypatch.delenv("GOFLAGS", raising=False)
    env = stacks.cache_env(str(tmp_path / "cache"), ["go"])
    assert env["GOMODCACHE"] == str(tmp_path / "cache" / "go-mod") and os.path.isdir(env["GOMODCACHE"])
    assert env["GOPROXY"] == f"file://{host}/cache/download,https://proxy.golang.org,direct"
    assert env["GOFLAGS"] == "-modcacherw"


def test_an_item_the_money_does_not_pay_for_waits_in_its_round_asks_at_once_and_starts_when_money_comes(tmp_path, monkeypatch):
    """The person's rule (2026-12-04): nobody is ever stuck because of funding. Run 0dbf51c8 left 13 items waiting
    until its round ended, with $75 its person had added during the round unused. Sessions cost what this run's
    sessions really cost (run 9ba7a2cf: $3 to $5 on a $1 floor, 17 of 94 out of their cap)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from conductor.client.http.models.task import Task
    from common import blackboard as bb, permissions, team_board as tb, budget_gate
    from swarm import tasks as st
    run = "run-floor"
    for cost in (3.0, 4.0, 5.0):
        bb.post_fact(run, "harness", st.REPORT_KIND, {"round": 1, "item": f"i{cost}", "status": "success", "costUsd": cost})
    assert st.run_session_floor(run) == 6.0 and st._session_floor(run, {"id": "x", "rung": 0}) == 6.0
    for iid in ("x", "y"):
        tb.post_item(run, "architect", {"id": iid, "title": iid})
    # The round: x and y, and z behind y (not started either): what is asked for covers all three.
    bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 2, "items": [{"id": "x", "rung": 0}, {"id": "y", "rung": 0},
                                                                       {"id": "z", "rung": 0}]})
    room = {"usd": 5.0}
    monkeypatch.setattr(st, "_room", lambda run, rnd, ceiling: room["usd"])
    monkeypatch.setattr(budget_gate, "read_spend", lambda run: {"usd": 95.0})
    gate = st._budget_gate(run, 2, 100.0, {"id": "x", "rung": 0})
    assert gate == {"state": "wait", "need": 6.0, "room": 5.0}               # $6 implementer > $5 left (no review: the lead's)

    def task(prev=None):
        return Task(input_data={}, task_id="t-x", workflow_instance_id="wf", worker_id="w", task_def_name="swarm_item_prep",
                    output_data=prev or {})
    first = st._wait_for_budget(task(), run, 2, {"ceilingUsd": 100}, {"id": "x"}, gate, 100.0)
    assert first.status.name == "IN_PROGRESS" and first.callback_after_seconds == st.BUDGET_RECHECK_S
    assert tb.fold_board(run)["items"]["x"]["state"] == tb.BUDGET
    st._wait_for_budget(task(first.output_data), run, 2, {"ceilingUsd": 100}, {"id": "y"},
                        st._budget_gate(run, 2, 100.0, {"id": "y", "rung": 0}), 100.0)
    reqs = [r for r in permissions.pending(run) if r["kind"] == "budget"]
    # Asked at once, once per ceiling, for what the round's three unstarted items lack (3 x $6 - $5), naming the two
    # that wait; the second item's look brought the request up to date.
    assert len(reqs) == 1 and reqs[0]["needUsd"] == 13.0 and "x" in reqs[0]["why"] and "y" in reqs[0]["why"]
    assert "(3 in all) they need about $13 more" in reqs[0]["why"]
    room["usd"] = 50.0                                                         # money came: the next look starts it
    assert st._budget_gate(run, 2, 100.0, {"id": "x", "rung": 0})["state"] == "go"
    permissions.decide(run, reqs[0]["id"], "deny", by="human:test")
    assert st._budget_gate(run, 2, 100.0, {"id": "x", "rung": 0})["state"] == "no"   # a no: nothing more starts


def test_work_that_waits_only_for_money_running_work_holds_asks_nobody(tmp_path, monkeypatch):
    """Run 12723ae4's design round: $0.28 of $15 spent, three running attempts held $12.40 (two caps each), and three
    designers needing $2.60 each waited. Its person was asked for $6 at 14 s; the holds came back as each attempt
    finished having spent about $0.55, and the designers started on their own."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from conductor.client.http.models.task import Task
    from common import blackboard as bb, permissions, team_board as tb, budget_gate
    from swarm import tasks as st
    run = "run-held"
    designers = [{"id": d, "rung": 0} for d in ("design-queue", "design-decider", "design-store")]
    for d in designers:
        tb.post_item(run, "architect", {"id": d["id"], "title": d["id"]})
    bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 0, "items": designers})
    spent = {"usd": 0.28}
    monkeypatch.setattr(st, "_room", lambda run, rnd, ceiling: 2.32)
    monkeypatch.setattr(st, "_session_need", lambda run, it: 2.60)
    monkeypatch.setattr(budget_gate, "read_spend", lambda run: {"usd": spent["usd"]})
    gate = {"state": "wait", "need": 2.60, "room": 2.32}
    task = Task(input_data={}, task_id="t-q", workflow_instance_id="wf", worker_id="w", task_def_name="swarm_item_prep",
                output_data={})
    out = st._wait_for_budget(task, run, 0, {"ceilingUsd": 15}, designers[0], gate, 15.0)
    assert out.status.name == "IN_PROGRESS" and out.callback_after_seconds == st.BUDGET_RECHECK_S
    assert not [r for r in permissions.pending(run) if r["kind"] == "budget"]
    assert "the work running now holds the rest" in tb.fold_board(run)["items"]["design-queue"]["reason"]
    spent["usd"] = 13.0          # what is not yet spent no longer pays for the three: now a person is asked
    st._wait_for_budget(task, run, 0, {"ceilingUsd": 15}, designers[0], gate, 15.0)
    (req,) = [r for r in permissions.pending(run) if r["kind"] == "budget"]
    assert req["needUsd"] == 6.0   # 3 x $2.60 - $2.00 unspent = $5.80, asked in whole dollars


def test_a_budget_request_no_work_waits_on_is_withdrawn_so_the_run_does_not_wait_for_it(tmp_path, monkeypatch):
    """The permissions step waits for every pending request between rounds (swarm/approval.py): a request whose waiting
    items started on money that finished items gave back would have held the run there."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import permissions
    run = "run-withdraw"
    req = permissions.ask_budget(run, 1, spent=50.0, limit=60.0, why="2 item(s) wait", need_usd=8.2)
    assert req["needUsd"] == 9.0 and permissions.pending(run)
    permissions.withdraw_budget(run, note="no work waits for money")
    assert permissions.pending(run) == [] and permissions.decisions(run)[req["id"]]["decision"] == "answered"
    assert permissions.ceiling(run, 60) == 60.0 and not permissions.budget_denied(run, 60.0)


def test_an_item_reopened_in_an_earlier_round_joins_the_round_with_what_its_review_said(tmp_path, monkeypatch):
    """Seven of run 9ba7a2cf's items sat reopened while two ran (2026-12-03); one rejected in this round is the lead's."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import blackboard as bb, team_board as tb
    from swarm import tasks as st
    run = "run-reopen"
    bb.post_fact(run, "harness", st.ROUND_KIND, {"round": 3, "items": [{"id": "cp-envelope", "brief": "build the envelope"},
                                                                      {"id": "fresh-reject", "brief": "b"}]})
    for iid in ("cp-envelope", "fresh-reject"):
        tb.post_item(run, "architect", {"id": iid, "title": iid})
        tb.set_state(run, "harness", iid, tb.REOPENED, attempt=2, reason="not accepted by its review: the lease is never renewed")
    bb.post_fact(run, "harness", st.CLAIM_KIND, {"round": 4, "item": "fresh-reject"})   # rejected in this round: the lead's
    got = st.open_planned(run, 4, set())
    assert [x["id"] for x in got] == ["cp-envelope"] and got[0]["attempt"] == 3
    assert "YOUR LAST ATTEMPT WAS NOT ACCEPTED: not accepted by its review: the lease is never renewed" in got[0]["brief"]


def test_an_item_agents_permission_needs_reach_the_permission_system_when_its_report_comes_in():
    from swarm import tasks as st
    src = open(st.__file__).read()
    assert 'perm_mod.submit(run, rnd, asked, workdir=work or ".",' in src and 'by=f"implementer:{it[\'id\']}"' in src


def test_work_that_waits_again_after_a_withdrawn_request_asks_again(tmp_path, monkeypatch):
    """Proof run fe472614: web-api waited, money an item gave back started it, and the request was withdrawn. Its five
    dependents would wait next at the same ceiling: given the withdrawn request back, nobody would have been asked."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from common import permissions
    run = "run-again"
    first = permissions.ask_budget(run, 1, spent=6.8, limit=12.0, why="web-api waits", need_usd=1)
    permissions.withdraw_budget(run, note="the money came")
    second = permissions.ask_budget(run, 1, spent=9.5, limit=12.0, why="5 items wait", need_usd=10)
    assert second["id"] != first["id"] and [r["id"] for r in permissions.pending(run)] == [second["id"]]
    assert permissions.ask_budget(run, 1, spent=9.6, limit=12.0, why="again", need_usd=10)["id"] == second["id"]
    permissions.decide(run, second["id"], "deny", by="human:test")
    assert permissions.budget_denied(run, 12.0) and permissions.ask_budget(run, 1, spent=9.6, limit=12.0, why="x")["id"] == second["id"]

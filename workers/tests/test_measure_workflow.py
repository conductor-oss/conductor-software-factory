"""The ``measure`` workflow (swarm/measure.py, workflows/measure.json): a round's measurement with each check a Conductor
task of its own. The rules are the planner's (common/measure_plan.py, model-checked); these tests show the tasks keep
them: what runs, what is kept, what runs alone, and the output the swarm reads."""
from __future__ import annotations

import itertools
import json
import os
import time

from conftest import measure_fork
from common import git
from swarm import measure as m

_ids = itertools.count(1)


def measure(work: str, *, run: str = "test-wf-id", **inputs) -> dict:
    """The workflow, step by step, through the same functions its tasks call (workflows/measure.json): each forked group
    one task, each chain its tasks one after another. ``_tasks`` is every check_run task that ran, in order: the first
    fork, the checks run alone after it, the held checks, the ones of those run alone."""
    me = f"measurement-{next(_ids)}"
    ran: list[str] = []
    prep = m.prepare({"workdir": work, **inputs}, run=run, measurement=me)
    m.build(work, me)
    first = measure_fork(m, work, me, prep["firstTasks"], prep["firstInputs"], ran)
    alone_first = m.alone_step(work, me, "first", first)
    settled = m.settle(work, me, first,
                       alone=measure_fork(m, work, me, alone_first["aloneTasks"], alone_first["aloneInputs"], ran))
    held = measure_fork(m, work, me, settled["laterTasks"], settled["laterInputs"], ran)
    alone_later = m.alone_step(work, me, "later", held)
    out = m.finish(work, me, held,
                   alone=measure_fork(m, work, me, alone_later["aloneTasks"], alone_later["aloneInputs"], ran))
    out["_tasks"] = ran
    return out


def _tree(tmp_path, checks: dict) -> str:
    work = str(tmp_path / "w")
    git.ensure_ready(work)
    os.makedirs(os.path.join(work, ".cc", "checks"), exist_ok=True)
    for name, body in checks.items():
        open(os.path.join(work, ".cc", "checks", name), "w").write(body)
    open(os.path.join(work, ".cc", "checks.json"), "w").write(json.dumps(
        [{"id": n.split(".")[0], "command": f"sh .cc/checks/{n}"} for n in checks]))
    open(os.path.join(work, "app.txt"), "w").write("v1\n")
    return work


def test_each_check_is_a_task_of_its_own_and_the_tree_is_committed_and_reused_until_it_changes(tmp_path):
    count = tmp_path / "ran"
    work = _tree(tmp_path, {"good.sh": f"echo x >> {count}\n", "other.sh": "echo fine\n"})
    first = measure(work, label="swarm round 1")
    assert first["allGreen"] is True and first["reused"] is False and count.read_text().count("x") == 1
    assert sorted(first["_tasks"]) == ["check_good", "check_other"]                 # one task per check
    assert git.git(work, "status", "--porcelain").stdout.strip() == ""           # the round's work is committed
    assert ".cc/checks.json" in first["changes"] and [r["id"] for r in first["results"]] == ["good", "other"]
    again = measure(work, label="review", previous=first)
    assert again["reused"] is True and again["tree"] == first["tree"] and count.read_text().count("x") == 1
    assert again["_tasks"] == []                                                   # nothing forked: nothing ran
    states = os.listdir(os.path.join(work, m.STATE_DIR))
    m.prune_states(work, now=time.time() + m.STATE_KEEP_S + 1)
    assert states and not os.listdir(os.path.join(work, m.STATE_DIR))              # kept a day for a retry, then gone


def test_a_check_that_fails_only_beside_others_passes_alone_and_a_real_failure_stays_one(tmp_path):
    lock = f"L={tmp_path}/busy; if ! mkdir \"$L\" 2>/dev/null; then echo 'port in use'; exit 1; fi; sleep 1; rmdir \"$L\"\n"
    work = _tree(tmp_path, {"a.sh": lock, "b.sh": lock, "c.sh": lock, "broken.sh": "echo no; exit 3\n"})
    # The workflow forks the groups at once; here they run side by side the same way, on threads.
    me = "side-by-side"
    prep = m.prepare({"workdir": work, "label": "r1"}, run="test-wf-id", measurement=me)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        refs = [t["taskReferenceName"] for t in prep["firstTasks"]]
        outs = list(pool.map(lambda r: m.run_group(work, me, prep["firstInputs"][r]["group"]), refs))
    first = {r: {"results": o} for r, o in zip(refs, outs)}
    # What failed beside the others runs again alone, one after another: a chain of check_run tasks (measure_alone).
    alone = m.alone_step(work, me, "first", first)
    assert all(t["type"] == "SUB_WORKFLOW" for t in alone["aloneTasks"]) and len(alone["aloneTasks"]) <= 1
    assert "broken" in alone["alone"]
    m.settle(work, me, first, alone=measure_fork(m, work, me, alone["aloneTasks"], alone["aloneInputs"]))
    later = m.alone_step(work, me, "later", {})
    out = m.finish(work, me, {}, alone=measure_fork(m, work, me, later["aloneTasks"], later["aloneInputs"]))
    by = {r["id"]: r for r in out["results"]}
    assert by["broken"]["exitCode"] == 3
    assert all(by[x]["exitCode"] == 0 for x in "abc")
    assert any(by[x].get("note") == "it failed when run beside other checks and passed alone" for x in "abc")
    # Learned: next time the one that clashed runs alone at once, not forked beside the others.
    known = json.load(open(os.path.join(work, ".cc-cache", "checks-run-alone.json")))
    assert known and all(k.split("|")[0] in "abc" for k in known)


def test_after_a_review_that_changed_only_checks_a_passing_check_is_not_run_again(tmp_path):
    count = tmp_path / "ran"
    work = _tree(tmp_path, {"good.sh": f"echo x >> {count}\n", "bad.sh": "exit 1\n"})
    first = measure(work, label="measure")
    open(os.path.join(work, ".cc", "checks", "bad.sh"), "w").write("exit 0\n")
    second = measure(work, label="remeasure", previous=first)
    by = {r["id"]: r for r in second["results"]}
    assert count.read_text().count("x") == 1 and second["_tasks"] == ["check_bad"]
    assert by["good"]["exitCode"] == 0 and "changed no product file" in by["good"]["note"] and second["allGreen"]


def test_a_failure_on_the_same_tree_is_kept_until_a_permission_is_granted(tmp_path):
    runs, flag = tmp_path / "runs.txt", tmp_path / "red"
    flag.write_text("1")
    work = _tree(tmp_path, {"ok.sh": f"printf o >> {runs}\n", "flaky.sh": f"printf f >> {runs}; test ! -e {flag}\n"})
    first = measure(work, label="round 3")
    assert first["allGreen"] is False
    flag.unlink()
    runs.write_text("")
    same = measure(work, label="round 4")
    assert same["allGreen"] is False and runs.read_text() == "" and same["_tasks"] == []
    from common import blackboard as bb
    time.sleep(0.05)
    bb.post_fact("test-wf-id", "human:approver", "permission_decision", {"id": "p1", "kind": "network", "decision": "grant"})
    again = measure(work, label="round 5")
    assert again["allGreen"] is True and runs.read_text() == "f" and again["_tasks"] == ["check_flaky"]


def test_a_round_of_repair_items_re_tests_only_what_failed_like_a_round_of_fixes(tmp_path, monkeypatch):
    """Run 100c919e's seventh round was two repair items (the harness's, for reds) and its measurement ran all 15
    checks, as after a round that built something (2026-12-02)."""
    from swarm import tasks as st
    reports = {7: [{"item": "repair-a", "kind": "repair"}, {"item": "fix-b", "kind": "fix"}], 8: [{"item": "page", "kind": "ui"}]}
    monkeypatch.setattr(st, "_round_facts", lambda run, rnd, kind: reports.get(rnd, []))
    from common import blackboard as bb
    monkeypatch.setattr(bb, "read_facts", lambda run, kind=None, **k: [])
    assert m.built_this_round("run", 7, "") is False
    assert m.built_this_round("run", 8, "") is True


def test_after_a_review_that_names_more_work_nothing_runs_and_the_next_round_measures(tmp_path):
    work = _tree(tmp_path, {"good.sh": "exit 0\n"})
    out = measure(work, label="review", evaluation={"structured": {"delivered": False, "items": [{"id": "x"}]}})
    assert out["skipped"] is True and out["results"] is None and out["_tasks"] == []


def test_the_baseline_runs_no_check(tmp_path):
    count = tmp_path / "ran"
    work = _tree(tmp_path, {"good.sh": f"echo x >> {count}\n"})
    out = measure(work, label="baseline", stage="baseline")
    assert not count.exists() and out["_tasks"] == [] and out["results"][0].get("unmeasured")


def test_a_build_tools_checks_are_a_chain_of_tasks_one_after_another_and_the_slowest_check_is_forked_first(tmp_path):
    """Run cc377912's six Gradle checks clobbered one test-results folder side by side, so a build tool's checks run one
    after another. They were one task looping over its checks: six checks with one status and one retry for all six
    (2026-12-03). Now the lane is a chain (``measure_lane_chain``), one check_run task per check."""
    work = str(tmp_path)
    os.makedirs(os.path.join(work, ".cc", "checks"))
    for name, body in (("unit", "./gradlew :server:test"), ("lint", "gradle spotlessCheck"), ("py", "python3 x.py"),
                       ("slow", "echo"), ("quick", "echo")):
        open(os.path.join(work, ".cc", "checks", f"{name}.sh"), "w").write(f"#!/bin/sh\n{body}\n")
    os.makedirs(os.path.join(work, ".cc-cache"))
    json.dump({"slow|bash .cc/checks/slow.sh": [90.0], "quick|bash .cc/checks/quick.sh": [2.0], "py|bash .cc/checks/py.sh": [10.0]},
              open(os.path.join(work, ".cc-cache", "check-pass-times.json"), "w"))
    checks = [{"id": n, "command": f"bash .cc/checks/{n}.sh"} for n in ("unit", "lint", "py", "slow", "quick")]
    grouped, alone = m.groups(work, checks, spec=True, prefix="check")
    assert [g["ref"] for g in grouped] == ["check_slow", "check_py", "check_quick", "check_gradle_lane", "check_spec"]
    lane = next(g for g in grouped if g["ref"] == "check_gradle_lane")
    assert [c["id"] for c in lane["checks"]] == ["unit", "lint"] and lane["alone"] is True and alone == []
    tasks, inputs = m.fork_inputs(work, "me", grouped)
    assert tasks[0] == {"name": "check_run", "taskReferenceName": "check_slow", "type": "SIMPLE"}
    assert [t["taskReferenceName"] for t in tasks] == ["check_slow", "check_py", "check_quick", "check_gradle_lane_chain",
                                                       "check_spec"]
    lane_task = tasks[3]
    assert lane_task["type"] == "SUB_WORKFLOW" and lane_task["name"] == "measure_lane_chain"
    wf = lane_task["subWorkflowParam"]["workflowDefinition"]
    assert lane_task["subWorkflowParam"]["name"] == wf["name"] == "measure_lane_chain" and wf["version"] == 1
    assert [(t["name"], t["type"], t["taskReferenceName"]) for t in wf["tasks"]] == [
        ("check_run", "SIMPLE", "check_gradle_lane_1_unit"), ("check_run", "SIMPLE", "check_gradle_lane_2_lint")]
    assert wf["tasks"][1]["inputParameters"]["group"] == "${workflow.input.e1.group}"
    assert wf["outputParameters"] == {"check_gradle_lane_1_unit": "${check_gradle_lane_1_unit.output}",
                                      "check_gradle_lane_2_lint": "${check_gradle_lane_2_lint.output}"}
    env = inputs["check_gradle_lane_chain"]
    assert [env[e]["checks"] for e in ("e0", "e1")] == [["unit"], ["lint"]] and set(env) == {"e0", "e1"}
    assert env["e0"]["group"] == {"ref": "check_gradle_lane_1_unit", "checks": [lane["checks"][0]], "alone": True}
    assert env["e1"]["measurement"] == "me" and env["e1"]["workdir"] == work
    assert inputs["check_spec"]["checks"] == ["spec"] and "check_gradle_lane" not in inputs


def test_the_checks_held_until_the_doubtful_ones_pass_run_only_then(tmp_path, monkeypatch):
    """Rule 6: in the delivery measurement what is in doubt runs first, and the checks that passed before run only if all
    of it passed (common/measure_plan.py first/later/settle)."""
    from common import measure_plan
    count = tmp_path / "ran"
    work = _tree(tmp_path, {"doubt.sh": "exit 0\n", "passed.sh": f"echo x >> {count}\n"})
    real = measure_plan.plan

    def plan(checks, **kw):
        out = real(checks, **kw)
        for cid, d in out["decisions"].items():
            d["action"], d["later"] = measure_plan.RUN, cid == "passed"
        return out
    monkeypatch.setattr(measure_plan, "plan", plan)
    out = measure(work, label="r")
    assert out["_tasks"] == ["check_doubt", "later_passed"] and count.read_text().count("x") == 1 and out["allGreen"]
    open(os.path.join(work, ".cc", "checks", "doubt.sh"), "w").write("exit 1\n")
    out = measure(work, label="r2")
    # held: not run while doubt fails; doubt itself, failing beside nothing it could clash with, runs once more alone
    assert out["_tasks"] == ["check_doubt", "alone_first_doubt"] and count.read_text().count("x") == 1
    assert [r["id"] for r in out["results"]] == ["doubt", "passed"]


def test_the_workflow_forks_check_run_tasks_and_swarm_measures_through_it_everywhere():
    here = os.path.join(os.path.dirname(__file__), "..", "workflows")
    wf = json.load(open(os.path.join(here, "measure.json")))
    assert wf["version"] == 1 and [t["taskReferenceName"] for t in wf["tasks"]] == [
        "prepare", "build", "checks", "checks_join", "alone_first", "alone_first_run", "alone_first_join", "settle",
        "held", "held_join", "alone_later", "alone_later_run", "alone_later_join", "finish"]
    steps = {t["taskReferenceName"]: t for t in wf["tasks"]}
    # What runs alone is its own step and its own fork of tasks, after each fork; settle and finish only read it.
    assert steps["alone_first"]["name"] == steps["alone_later"]["name"] == "measure_alone"
    assert steps["alone_first"]["inputParameters"]["joined"] == "${checks_join.output}"
    assert steps["alone_later"]["inputParameters"]["joined"] == "${held_join.output}"
    assert steps["alone_first_run"]["inputParameters"] == {"dynamicTasks": "${alone_first.output.aloneTasks}",
                                                           "dynamicTasksInput": "${alone_first.output.aloneInputs}"}
    assert steps["settle"]["inputParameters"]["alone"] == "${alone_first_join.output}"
    assert steps["finish"]["inputParameters"]["alone"] == "${alone_later_join.output}"
    assert wf["outputParameters"]["results"] == "${finish.output.results}"
    swarm = json.dumps(json.load(open(os.path.join(here, "swarm.json"))))
    assert '"swarm_measure"' not in swarm and swarm.count('"subWorkflowParam": {"name": "measure"}') == 3


def test_a_retried_step_answers_as_it_did_and_runs_nothing_again(tmp_path):
    count = tmp_path / "ran"
    work = _tree(tmp_path, {"good.sh": f"echo x >> {count}\n"})
    prep = m.prepare({"workdir": work, "label": "r"}, run="test-wf-id", measurement="retry")
    head = git.head(work)
    open(os.path.join(work, "app.txt"), "w").write("changed after the plan\n")
    assert m.prepare({"workdir": work, "label": "r"}, run="test-wf-id", measurement="retry") == prep  # the same plan
    assert git.head(work) == head                                                    # nothing committed twice
    first = {"check_good": {"results": m.run_group(work, "retry", prep["firstInputs"]["check_good"]["group"])}}
    assert m.alone_step(work, "retry", "first", first)["aloneTasks"] == []          # it passed: nothing runs alone
    m.settle(work, "retry", first, alone={})
    assert m.alone_step(work, "retry", "later", {})["aloneTasks"] == []
    out = m.finish(work, "retry", {}, alone={})
    assert m.finish(work, "retry", {}, alone={}) == out and count.read_text().count("x") == 1
    assert m.alone_step(work, "retry", "first", first) == {"aloneTasks": [], "aloneInputs": {}}   # the measurement is over


def test_a_check_failing_the_same_way_as_last_time_is_not_run_again_alone(tmp_path):
    """Run 9ba7a2cf's measure__3 re-ran two stack checks alone after they failed exactly as before: 6.2 more minutes."""
    runs = tmp_path / "runs"
    work = _tree(tmp_path, {"stack.sh": f"printf x >> {runs}; echo 'stack did not become healthy'; exit 1\n"})
    measure(work, label="r1")
    first = runs.read_text().count("x")
    open(os.path.join(work, "app.txt"), "w").write("v2\n")          # the product changed: the red check runs again
    out = measure(work, label="r2")
    assert out["results"][0]["exitCode"] == 1 and runs.read_text().count("x") == first + 1   # once, not again alone


def _state(work: str, measurement: str, checks: list[dict], **extra) -> None:
    """A measurement's state as measure_prepare leaves it, for the steps after the first fork."""
    m.write_state(work, measurement, {"done": False, "tree": "", "kind": "none", "first": checks, "later": [],
                                      "firstAlone": [], "redBefore": [], "greenBefore": [], "redTails": {}, "kept": [],
                                      "decided": {}, **extra})


def test_which_checks_run_alone_and_how_is_decided_once_after_each_fork():
    """A check known to need it, or not run at all, runs alone (and once more when it fails after passing last time);
    one that failed beside others runs alone unless its failure cannot be a clash (it hung, failed alone, or ended on
    the same last line as last time: run 9ba7a2cf's measure__3 doubled two stack checks' 3.7 minutes); a check that
    passed last time and failed alone now runs once more as its answer (run 506ffa5f's platform-server)."""
    from swarm import tasks as st
    checks = [{"id": x, "command": f"sh {x}.sh"} for x in ("known", "unrun", "clash", "same", "green", "flaky", "hung")]
    ran = {3: {"exitCode": 1, "output": "port in use", "alone": False},
           4: {"exitCode": 1, "output": "waiting\nstack did not become healthy", "alone": False},
           5: {"exitCode": 0, "alone": False},
           6: {"exitCode": 1, "output": "boom", "alone": True},
           7: {"exitCode": 1, "stalled": True, "alone": False}}
    grouped = m.alone_groups(checks, ran, [1], set(), {("known", "sh known.sh"), ("flaky", "sh flaky.sh")},
                             prefix="alone_first", red_tails={"same": "stack did not become healthy"})
    by = {g["checks"][0]["id"]: g for g in grouped}
    assert [g["ref"] for g in grouped] == ["alone_first_known", "alone_first_unrun", "alone_first_clash", "alone_first_flaky"]
    assert (by["known"]["mode"], by["known"]["confirm"]) == ("alone", True)
    assert (by["unrun"]["mode"], by["unrun"]["confirm"]) == ("alone", False)
    assert by["clash"]["mode"] == "beside"
    assert by["flaky"]["mode"] == "recheck" and by["flaky"]["firstFailure"] == st._check_output("boom", True, 1500)
    assert all(g["alone"] is True and [c["n"] for c in g["checks"]] == [checks.index({k: v for k, v in g["checks"][0].items()
                                                                                       if k != "n"}) + 1]
               for g in grouped)


def _fake_runs(monkeypatch, exits: list[int]):
    """``run_one`` answering each call with the next exit code, recording each call's ``alone``."""
    calls = []

    def run_one(work, tree, env, c, *, alone, stop_if=None):
        code = exits[len(calls)]
        calls.append(alone)
        return {"id": c.get("id"), "command": c.get("command"), "exitCode": code, "output": f"run {len(calls)}",
                "alone": alone}
    monkeypatch.setattr(m, "run_one", run_one)
    return calls


def test_a_check_run_alone_that_failed_after_passing_last_time_runs_once_more_and_a_pass_is_intermittent(
        tmp_path, monkeypatch):
    c = {"n": 2, "id": "api", "command": "sh api.sh"}
    calls = _fake_runs(monkeypatch, [1, 0])
    r = m.run_alone(str(tmp_path), "", {}, {"ref": "x", "checks": [c], "alone": True, "mode": "alone", "confirm": True})
    assert calls == [True, True] and r["exitCode"] == 0 and r["intermittent"] is True and r["n"] == 2
    assert r["note"] == "INTERMITTENT: it failed once and passed when run again alone" and "run 1" in r["firstFailure"]
    # Not green last time: its failure is its answer, run once.
    calls = _fake_runs(monkeypatch, [1, 0])
    r = m.run_alone(str(tmp_path), "", {}, {"ref": "x", "checks": [c], "alone": True, "mode": "alone", "confirm": False})
    assert calls == [True] and r["exitCode"] == 1 and not r.get("intermittent")


def test_a_check_that_failed_beside_others_and_passes_alone_is_learned_to_run_alone(tmp_path, monkeypatch):
    """273 double runs in 669 measurements: a check that clashes once runs alone from then on."""
    from swarm import tasks as st
    work = str(tmp_path)
    c = {"n": 1, "id": "db", "command": "sh db.sh"}
    calls = _fake_runs(monkeypatch, [0])
    r = m.run_alone(work, "", {}, {"ref": "x", "checks": [c], "alone": True, "mode": "beside"})
    assert calls == [True] and r["note"] == "it failed when run beside other checks and passed alone"
    assert json.load(open(os.path.join(work, st.RUNS_ALONE))) == ["db|sh db.sh"]
    grouped, alone = m.groups(work, [{"id": "db", "command": "sh db.sh"}, {"id": "ui", "command": "sh ui.sh"}],
                              spec=False, prefix="check")
    assert alone == [1] and [g["ref"] for g in grouped] == ["check_ui"]          # not forked beside the others again
    # Failing alone too, it is the code's failure: nothing is learned.
    _fake_runs(monkeypatch, [1])
    r = m.run_alone(work, "", {}, {"ref": "y", "checks": [{"n": 2, "id": "ui", "command": "sh ui.sh"}], "alone": True,
                                   "mode": "beside"})
    assert r["exitCode"] == 1 and "note" not in r
    assert json.load(open(os.path.join(work, st.RUNS_ALONE))) == ["db|sh db.sh"]


def test_a_check_that_passed_last_time_and_failed_now_runs_once_more_alone_as_its_answer(tmp_path, monkeypatch):
    c = {"n": 3, "id": "server", "command": "sh server.sh"}
    calls = _fake_runs(monkeypatch, [0])
    r = m.run_alone(str(tmp_path), "", {}, {"ref": "x", "checks": [c], "alone": True, "mode": "recheck",
                                            "firstFailure": "timeout on :8080"})
    assert calls == [True] and r["intermittent"] is True and r["firstFailure"] == "timeout on :8080" and r["n"] == 3
    calls = _fake_runs(monkeypatch, [2])
    r = m.run_alone(str(tmp_path), "", {}, {"ref": "x", "checks": [c], "alone": True, "mode": "recheck",
                                            "firstFailure": "timeout on :8080"})
    assert calls == [True] and r["exitCode"] == 2 and not r.get("intermittent")   # failed twice: red


def test_the_checks_that_run_alone_are_one_chain_of_tasks_and_a_retried_measure_alone_answers_the_same(
        tmp_path, fake_task_input):
    """The re-runs alone ran inside measure_settle and measure_finish, one after another out of Conductor's sight
    (round 6 of run 9ba7a2cf: 40 s in one task, 2026-12-03). They are a chain of check_run tasks, each its own status,
    time and retry, decided once: a retried measure_alone answers as it did and starts nothing new."""
    work = str(tmp_path)
    checks = [{"id": "clash", "command": "sh clash.sh"}, {"id": "ok", "command": "sh ok.sh"}]
    _state(work, "test-wf-id", checks)
    joined = {"check_clash": {"results": [{"n": 1, "id": "clash", "command": "sh clash.sh", "exitCode": 1,
                                           "output": "port in use", "alone": False}]},
              "check_ok": {"results": [{"n": 2, "id": "ok", "command": "sh ok.sh", "exitCode": 0, "alone": False}]}}
    out = m.measure_alone(fake_task_input(workdir=work, phase="first", joined=joined)).output_data
    (task,) = out["aloneTasks"]
    assert task["taskReferenceName"] == "alone_first_chain" and task["type"] == "SUB_WORKFLOW" and out["alone"] == ["clash"]
    wf = task["subWorkflowParam"]["workflowDefinition"]
    assert wf["name"] == "measure_alone_chain" and [t["taskReferenceName"] for t in wf["tasks"]] == ["alone_first_clash"]
    group = out["aloneInputs"]["alone_first_chain"]["e0"]["group"]
    assert group["mode"] == "beside" and group["checks"][0]["id"] == "clash" and group["checks"][0]["n"] == 1
    # Retried, even with a different join in hand: the same answer.
    again = m.measure_alone(fake_task_input(workdir=work, phase="first", joined={})).output_data
    assert again == out
    # The fold runs nothing: what the chain ran stands, and a check it never reached is not run, only named.
    folded = m.settle(work, "test-wf-id", joined, alone={"alone_first_chain": {"alone_first_clash": {"results": [
        {"n": 1, "id": "clash", "command": "sh clash.sh", "exitCode": 0, "alone": True,
         "note": "it failed when run beside other checks and passed alone"}]}}})
    assert folded["green"] is True
    results = {r["id"]: r for r in m.read_state(work, "test-wf-id")["firstResults"]}
    assert results["clash"]["exitCode"] == 0 and results["clash"]["alone"] is True and "n" not in results["clash"]
    assert m.merged(checks, {}, {})[0]["output"] == "not run: the measurement ended before it"


def test_the_results_of_a_fork_are_read_from_its_tasks_and_from_inside_its_chains():
    """A JOIN gathers each forked task's output under its reference; a chain's output is each of its tasks' outputs by
    reference, one level down (``chain``'s outputParameters). Both are read the same way."""
    joined = {"check_slow": {"results": [{"n": 4, "id": "slow", "exitCode": 0}], "passed": True},
              "check_gradle_lane_chain": {"check_gradle_lane_1_unit": {"results": [{"n": 1, "id": "unit", "exitCode": 1}],
                                                                       "passed": False},
                                          "check_gradle_lane_2_lint": {"results": [{"n": 2, "id": "lint", "exitCode": 0}],
                                                                       "passed": True}},
              "check_spec": {"results": [{"id": "spec-tlc", "exitCode": 0}], "passed": True},
              "check_lost": None}
    by_n, spec = m.ran_in(joined)
    assert {n: r["id"] for n, r in by_n.items()} == {4: "slow", 1: "unit", 2: "lint"}
    assert [r["id"] for r in spec] == ["spec-tlc"]
    assert m.ran_in(None) == ({}, []) and m.ran_in({}) == ({}, [])

def test_old_scaffold_failures_are_discarded_and_a_project_smoke_can_still_fail(tmp_path):
    from pathlib import Path
    work = _tree(tmp_path, {"app-launch.sh": "exit 3"})
    manifest = Path(work) / ".cc/checks.json"
    old_smoke = {"id": "app-starts", "command": "python3 .cc/checks/app_starts.py"}
    manifest.write_text(json.dumps(json.loads(manifest.read_text()) + [old_smoke]))
    first = measure(work)
    assert [(r["id"], r["exitCode"]) for r in first["results"]] == [("app-launch", 3)]
    assert not first["allGreen"]
    old = {**first, "results": [*first["results"], {**old_smoke, "exitCode": 1}]}
    second = measure(work, previous=old)
    assert [(r["id"], r["exitCode"]) for r in second["results"]] == [("app-launch", 3)]
    assert not second["allGreen"] and not second["_tasks"]


def test_cached_template_packaging_failure_uses_the_current_layout_on_the_same_tree(tmp_path):
    from pathlib import Path
    work = _tree(tmp_path, {"api.sh": "echo healthy"})
    manifest = Path(work) / ".app-template/template.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({"id": "service", "layout": {"Dockerfile": "image", "app.txt": "product"}}))
    first = measure(work)
    assert first["allGreen"]
    old = {**first, "allGreen": False, "results": [
        {**r, "exitCode": 1, "output": "missing Dockerfile"} if r["id"] == "template-conforms" else r
        for r in first["results"]]}
    replay = measure(work, previous=old)
    assert replay["allGreen"] and replay["_tasks"] == []
    assert {r["id"] for r in replay["results"]} == {"template-conforms", "api"}
    assert "missing Dockerfile" not in replay["summary"]

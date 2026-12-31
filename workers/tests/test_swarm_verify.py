"""The verification gate's guards against noise: only what the harness reproduces and what quotes the
request, spec or seams can block; one finding per requirement; nothing ruled is raised again; the lead
rules, a fix becomes a frozen check, and the gate runs once (swarm/verify.py)."""
from __future__ import annotations

import json
import os
import sys

import pytest

from common import git
from swarm import verify
from swarm.tasks import (GATE_KIND, swarm_gate, swarm_gate_apply, swarm_gate_plan, swarm_gate_reproduce,
                         swarm_round, swarm_verify_fork)

REQUEST = "Add an adder: add(a, b) must return the sum of a and b, and add must reject non-numbers."
PY = sys.executable


def _write(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def _work(tmp_path):
    """A delivered tree: a correct adder, a weak check (only 0+0), and the seams."""
    work = str(tmp_path / "repo" / ".cc-worktrees" / "swarm-run")
    git.ensure_ready(work)
    _write(work, "app.py", "def add(a, b):\n    return a + b\n")
    _write(work, ".cc/design.md", "# Seams\nThe adder lives in app.py as add(a, b).\n")
    _write(work, ".cc/checks/add.py", "import sys; sys.path.insert(0, '.'); from app import add; sys.exit(0 if add(0, 0) == 0 else 1)\n")
    _write(work, ".cc/checks.json", json.dumps([{"id": "add", "file": ".cc/checks/add.py",
                                                 "command": f"{PY} .cc/checks/add.py", "scenario": "0+0", "covers": []}]))
    git.git(work, "add", "-A")
    git.git(work, "commit", "-q", "-m", "delivered")
    return work


def _finding(copy, name, requirement, code, **extra):
    script = f".cc/checks/verify-{name}.py"
    _write(copy, script, code)
    return {"requirement": requirement, "source": "request", "expected": "e", "observed": "o",
            "file": script, "command": f"{PY} {script}", **extra}


FAILS = "import sys; sys.path.insert(0, '.'); from app import add\ntry:\n    add('x', 'y')\nexcept TypeError:\n    sys.exit(0)\nsys.exit(1)\n"
PASSES = "import sys; sys.exit(0)\n"
STRONG = "import sys; sys.path.insert(0, '.'); from app import add; sys.exit(0 if add(2, 3) == 5 else 1)\n"
MUTATION = """--- a/app.py
+++ b/app.py
@@ -1,2 +1,2 @@
 def add(a, b):
-    return a + b
+    return a * b
"""


def test_which_verifiers_run():
    assert verify.plan_focuses("auto", ["seams", "bogus", "seams"]) == []
    gap = {"focus": "data", "requirement": "Retain updates", "gap": "Concurrent writers", "coveredBy": "writers"}
    assert verify.plan_focuses("auto", ["seams"], verify.risks([gap])) == ["data"]
    assert not verify.risks([gap], passed={"writers"})
    assert verify.plan_focuses("auto", []) == [] and verify.plan_focuses(0, ["fidelity"]) == []
    assert verify.plan_focuses(3, ["security"]) == ["security", "fidelity", "seams"]
    assert len(verify.plan_focuses(9, list(verify.FOCUSES))) == verify.MAX_VERIFIERS


def test_overlapping_quotes_are_one_requirement():
    assert verify.same_requirement("POST /api/users -> 201 created user",
                                   "POST /api/users -> `201` created user. Required: a nonblank id")
    assert verify.same_requirement("add must reject", "add must reject non-numbers and floats")
    assert not verify.same_requirement("add", "add must reject non-numbers")  # too short to count
    assert not verify.same_requirement("list prints items", "remove deletes an item")


def test_a_quote_must_be_real_and_long_enough():
    sources = {"request": verify._norm(REQUEST), "spec": "", "seams": verify._norm("The `adder` lives in app.py")}
    assert verify.quoted_in("add must  reject non-numbers", sources) == "request"
    assert verify.quoted_in("the adder lives in app.py", sources) == "seams"
    assert verify.quoted_in("add", sources) == ""  # too short to quote anything
    assert verify.quoted_in("add must be fast", sources) == ""


def _gate(tmp_path, fake_task_input, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = _work(tmp_path)
    run = "run-gate-1"
    verify.write_ledger(work, [{"key": verify.key("the adder lives in app.py as add(a, b)"), "ruling": "reject",
                                "reason": "settled last run"}])
    git.git(work, "add", "-A")
    git.git(work, "commit", "-q", "-m", "an earlier run's ruling")
    fid = verify.copy_tree(work, str(tmp_path / "copy-fidelity"))
    chk = verify.copy_tree(work, str(tmp_path / "copy-checks"))
    flood = verify.copy_tree(work, str(tmp_path / "copy-flood"))
    reject = "add must reject non-numbers"
    findings_fid = [
        # reproduces: stands; a stray mutation from a verifier other than `checks` does not make it a check finding
        _finding(fid, "reject", reject, FAILS, mutation=MUTATION, check="add"),
        _finding(fid, "sum", "add(a, b) must return the sum of a and b", PASSES),  # passes: not reproduced
        _finding(fid, "fast", "add must be fast enough for a billion calls", FAILS),  # quotes nothing: follow-up
        _finding(fid, "seam", "The adder lives in app.py as add(a, b)", FAILS),    # already ruled
        {**_finding(fid, "badpath", reject, FAILS), "file": "tests/x.py"},       # unusable reproduction
    ]
    findings_chk = [
        _finding(chk, "reject2", "add must reject non-numbers.", FAILS),  # the same requirement quoted again: merged
        {**_finding(chk, "content", "add(a, b) must return the sum of a and b", FAILS), "file": FAILS},  # content, not a path
        _finding(chk, "strong", "add(a, b) must return the sum of a and b", STRONG, mutation=MUTATION, check="add"),
    ]
    findings_flood = [_finding(flood, f"n{n}", f"flood finding number {n} here", PASSES) for n in range(7)]
    fork = {"copies": {"verify_fidelity": {"focus": "fidelity", "path": fid}, "verify_checks": {"focus": "checks", "path": chk},
                       "verify_data": {"focus": "data", "path": flood}, "verify_seams": {"focus": "seams", "path": str(tmp_path / "gone")}},
            "focuses": ["fidelity", "checks", "data", "seams"]}
    # As the join reports them inside the round loop: `<ref>__<iteration>`.
    results = {"verify_fidelity__1": {"structured": {"summary": "s", "findings": findings_fid, "notes": ["n1", "n2", "n3", "n4"]}},
               "verify_checks__1": {"structured": {"summary": "s", "findings": findings_chk, "notes": []}},
               "verify_data__1": {"structured": {"summary": "s", "findings": findings_flood, "notes": []}},
               "verify_seams__1": {"status": "failed"}}
    out = _run_gate(fake_task_input, work, run, fork, results)
    return work, run, fork, out


def _run_gate(fake_task_input, work, run, fork, results):
    """The gate as swarm.json runs it: swarm_gate_plan sorts the findings and hands out the reproductions as one chain
    of swarm_gate_reproduce tasks (run here one after another, each with the input its step names), and swarm_gate folds
    what they found. Inside the round loop the join names the chain `reproductions_chain__<iteration>`."""
    plan = swarm_gate_plan(fake_task_input(workdir=work, runId=run, description=REQUEST, fork=fork,
                                           results=results)).output_data
    reproduced = {}
    for t in plan["dynamicTasks"]:
        chain = t["subWorkflowParam"]["workflowDefinition"]
        env = plan["dynamicTasksInput"][t["taskReferenceName"]]
        outs = {}
        for step in chain["tasks"]:
            assert step["name"] == "swarm_gate_reproduce" and step["type"] == "SIMPLE"
            args = {k: env[v[len("${workflow.input."):-1]] for k, v in step["inputParameters"].items()}
            outs[step["taskReferenceName"]] = swarm_gate_reproduce(fake_task_input(**args)).output_data
        reproduced[f"{t['taskReferenceName']}__1"] = {name: outs[expr[2:-len(".output}")]]
                                                      for name, expr in chain["outputParameters"].items()}
    plan_in = {k: plan[k] for k in ("todo", "notes", "followUps", "dropped", "timedOut")}
    return swarm_gate(fake_task_input(runId=run, plan=plan_in, reproduced=reproduced)).output_data


def test_only_reproduced_quoted_new_findings_block(tmp_path, fake_task_input, monkeypatch):
    work, run, fork, out = _gate(tmp_path, fake_task_input, monkeypatch)
    blocking = {b["requirement"]: b for b in out["blocking"]}
    assert set(blocking) == {"add must reject non-numbers", "add(a, b) must return the sum of a and b"}
    merged = blocking["add must reject non-numbers"]
    assert merged["focuses"] == ["checks", "fidelity"] and merged["reproduction"]["runs"]["tree"]["exitCode"] == 1
    weak = blocking["add(a, b) must return the sum of a and b"]
    runs = weak["reproduction"]["runs"]
    assert runs["tree"]["exitCode"] == 0 and runs["mutant"]["exitCode"] != 0 and runs["existing"]["exitCode"] == 0
    assert [f["requirement"] for f in out["followUps"]] == ["add must be fast enough for a billion calls"]
    why = " | ".join(d["why"] for d in out["dropped"])
    assert "not reproduced" in why and "already ruled (reject)" in why and "unusable reproduction" in why
    assert "holds a script's content" in why
    assert "over 5 findings from one verifier" in why
    assert merged["mutation"] == ""  # the fidelity verifier's stray mutation does not make it a check finding
    assert len([n for n in out["notes"] if n.startswith("[fidelity]")]) == verify.MAX_NOTES
    assert out["timedOut"] == ["seams"] and out["hasBlocking"] == "rule"
    assert "The harness ran it" in out["table"] and "weak check" in out["table"]
    assert git.git(work, "status", "--porcelain").stdout.strip() == ""  # reproductions never touch the run's tree


def test_each_reproduction_is_a_task_of_its_own_and_one_that_did_not_finish_is_dropped_never_blocking(
        tmp_path, fake_task_input, monkeypatch):
    """Up to twelve reproductions ran one after another inside swarm_gate, 13.8 minutes in the longest of 22 gates,
    with one status and one retry for all (2026-12-03). Each is now a swarm_gate_reproduce task in one chain, and the
    fold runs nothing: a reproduction whose task never answered is unresolved."""
    work, run, fork, out = _gate(tmp_path, fake_task_input, monkeypatch)
    results = {"verify_fidelity__1": {"structured": {"summary": "s", "notes": [], "findings": [
        _finding(fork["copies"]["verify_fidelity"]["path"], "again", "add must reject non-numbers", FAILS)]}}}
    plan = swarm_gate_plan(fake_task_input(workdir=work, runId=run, description=REQUEST,
                                           fork={"copies": {"verify_fidelity": fork["copies"]["verify_fidelity"]}},
                                           results=results)).output_data
    (chain,) = plan["dynamicTasks"]
    assert chain["taskReferenceName"] == "reproductions_chain" and chain["type"] == "SUB_WORKFLOW"
    steps = chain["subWorkflowParam"]["workflowDefinition"]["tasks"]
    assert [t["taskReferenceName"] for t in steps] == [f"reproduce_{g['id']}" for g in plan["todo"]] == ["reproduce_v1"]
    assert plan["dynamicTasksInput"]["reproductions_chain"]["v1"] == plan["todo"][0]
    plan_in = {k: plan[k] for k in ("todo", "notes", "followUps", "dropped", "timedOut")}
    folded = swarm_gate(fake_task_input(runId=run, plan=plan_in, reproduced={})).output_data
    assert folded["blocking"] == [] and folded["unresolved"][0]["why"] == "its reproduction did not finish"
    # Nothing to reproduce: no chain at all.
    empty = swarm_gate_plan(fake_task_input(workdir=work, runId=run, description=REQUEST, fork={"copies": {}},
                                            results={})).output_data
    assert empty["dynamicTasks"] == [] and empty["todo"] == []


def test_the_lead_rules_fixes_become_checks_and_the_run_reopens_once(tmp_path, fake_task_input, monkeypatch):
    work, run, fork, out = _gate(tmp_path, fake_task_input, monkeypatch)
    ids = {b["requirement"]: b["id"] for b in out["blocking"]}
    rule = {"structured": {"assessment": "two real gaps", "rulings": [
        {"id": ids["add must reject non-numbers"], "ruling": "fix", "reason": "the request says so"},
        {"id": ids["add(a, b) must return the sum of a and b"], "ruling": "fix", "reason": "weak check"}],
        "items": [{"id": "reject-input", "title": "t", "brief": "b", "kind": "api", "rung": 0, "dependsOn": []}]}}
    applied = swarm_gate_apply(fake_task_input(workdir=work, runId=run, repoPath=work, gate=out, rule=rule, fork=fork,
                                               assessment="delivered", ceilingUsd=0)).output_data
    assert applied["reopen"] is True and applied["delivered"] is False and applied["items"][0]["id"] == "reject-input"
    checks = json.load(open(os.path.join(work, ".cc/checks.json")))
    assert len(checks) == 3 and all(os.path.isfile(os.path.join(work, c["file"])) for c in checks)
    ledger = {e.get("requirement"): e["ruling"] for e in verify.read_ledger(work)}
    assert ledger["add must reject non-numbers"] == "fix" and ledger["add must be fast enough for a billion calls"] == "followup"
    assert "verification" in git.git(work, "log", "-1", "--format=%s").stdout
    assert not os.path.exists(str(tmp_path / "copy-fidelity"))  # the copies are gone
    assert "Follow-ups" in applied["assessment"] and applied["verification"]["adoptedChecks"]
    from common import blackboard as bb
    from common import rung_policy
    verdicts = [f["data"] for f in bb.read_facts(rung_policy.OUTCOME_RUN, kind=rung_policy.OUTCOME_KIND)
                if f["data"].get("role") == "verify"]
    assert {(v["kind"], v["ok"]) for v in verdicts} >= {("fidelity", True), ("checks", True)}


def test_no_ruling_is_a_follow_up_and_a_weak_check_alone_does_not_reopen(tmp_path, fake_task_input, monkeypatch):
    work, run, fork, out = _gate(tmp_path, fake_task_input, monkeypatch)
    ids = {b["requirement"]: b["id"] for b in out["blocking"]}
    rule = {"structured": {"assessment": "", "items": [], "rulings": [
        {"id": ids["add(a, b) must return the sum of a and b"], "ruling": "fix", "reason": "weak check"}]}}
    applied = swarm_gate_apply(fake_task_input(workdir=work, runId=run, repoPath=work, gate=out, rule=rule, fork=fork,
                                               assessment="", ceilingUsd=0)).output_data
    assert applied["reopen"] is False and applied["delivered"] is True
    assert any(f["why"] == "the lead gave no ruling" for f in applied["followUps"])


def test_only_a_green_round_records_its_public_change_note(tmp_path, fake_task_input):
    from common.pr_description import delivered_change_note
    note = {'kind': 'Fix', 'title': 'Keep the basket after sign-in',
            'description': 'Signing in no longer discards items added as a guest.'}
    def decide(green):
        return swarm_round(fake_task_input(runId='basket', repoPath=str(tmp_path), round=1,
            allGreen=green, ceilingUsd=0, verifiers='0', evaluation={'structured': {
                'delivered': True, 'assessment': 'done', 'items': [], 'changeNote': note}}))
    decide(False)
    assert delivered_change_note('basket') is None
    decide(True)
    assert delivered_change_note('basket') == note


def test_the_gate_runs_once_and_only_on_a_green_delivery(tmp_path, fake_task_input, monkeypatch):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work = _work(tmp_path)
    run = "run-once"

    def decide(**kw):
        base = dict(runId=run, round=1, repoPath=work, allGreen=True, ceilingUsd=0, verifiers="auto",
                    verification={"risks": [{"focus": "fidelity", "requirement": "Export data", "gap": "Empty input"},
                                            {"focus": "seams", "requirement": "Sync changes", "gap": "Reconnect"}]},
                    evaluation={"structured": {"delivered": True, "assessment": "done", "items": []}})
        return swarm_round(fake_task_input(**{**base, **kw})).output_data

    assert decide()["gate"] == "verify" and decide()["focuses"] == ["fidelity", "seams"]
    assert decide(allGreen=False)["gate"] == "skip"
    assert decide(verifiers="0")["gate"] == "skip"
    assert decide(verification={"focuses": [], "why": "small"})["gate"] == "skip"
    from common import retrospective
    seen = []
    def per_focus(repo, tree, roles, tasks, **_):
        seen.extend(tasks)
        return [{"verifier": {"text": task, "given": {"role": "verifier", "ids": [f"L{n:06x}"]}}}
                for n, task in enumerate(tasks)]
    monkeypatch.setattr(retrospective, "handouts", per_focus)
    fork = swarm_verify_fork(fake_task_input(workdir=work, runId=run, round=1, description=REQUEST,
                                             focuses=["fidelity", "seams", "checks"], measurement="all green")).output_data
    assert decide()["gate"] == "skip"  # never twice
    from common import blackboard as bb
    assert bb.read_facts(run, kind=GATE_KIND)
    blind, seams = fork["copies"]["verify_fidelity"]["path"], fork["copies"]["verify_seams"]["path"]
    assert not os.path.exists(os.path.join(blind, ".cc", "design.md")) and not os.path.exists(os.path.join(blind, ".git"))
    assert os.path.isfile(os.path.join(seams, ".cc", "design.md"))
    inp = fork["dynamicTasksInput"]["verify_fidelity"]
    assert inp["modelRole"] == "judge" and "feedbackRunId" not in inp and inp["sharedTree"] is False
    from common import prompt_files
    _, ctx = prompt_files.load(inp["promptPath"])
    assert ctx["measurement"] == "" and ctx["focus"] == "fidelity"
    _, seams_ctx = prompt_files.load(fork["dynamicTasksInput"]["verify_seams"]["promptPath"])
    assert "all green" in seams_ctx["measurement"]
    assert ctx["learnings"] == "" and verify.FOCUSES["seams"] in seams_ctx["learnings"]
    # The blind verifier is handed none; the others declare what they were handed, as the verifier.
    assert inp["learningsGiven"] == {}
    assert fork["dynamicTasksInput"]["verify_seams"]["learningsGiven"] == {"role": "verifier", "ids": ["L000000"]}
    assert fork["dynamicTasksInput"]["verify_checks"]["learningsGiven"]["ids"] == ["L000001"]
    assert seen == [f"{REQUEST}\n{verify.FOCUSES[f]}" for f in ("seams", "checks")]


def test_the_workflow_wires_the_gate_once_per_run():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    w = json.load(open(os.path.join(here, "workflows", "swarm.json")))
    assert w["inputTemplate"]["architects"] == "auto" and w["inputTemplate"]["verifiers"] == "auto"
    rounds = next(t for t in w["tasks"] if t["taskReferenceName"] == "rounds")
    sw = next(t for t in rounds["loopOver"] if t["taskReferenceName"] == "gate_switch")
    assert [t["taskReferenceName"] for t in sw["decisionCases"]["verify"]] == [
        "verify_fork", "verifiers", "verifiers_join", "gate_plan", "reproductions", "reproductions_join", "gate",
        "rule_switch", "gate_apply", "next_gate"]
    assert [t["taskReferenceName"] for t in sw["defaultCase"]] == ["next"]
    rule_switch = next(t for t in sw["decisionCases"]["verify"] if t["taskReferenceName"] == "rule_switch")
    from common.coding_agent import _is_write_surface
    assert not _is_write_surface(rule_switch["decisionCases"]["rule"][0]["inputParameters"]["tools"])
    # The loop ends on the round rules' stop or an approver's no, never on a round count (common/round_rules.py).
    assert "gate_apply" in rounds["loopCondition"] and "iteration'] <" not in rounds["loopCondition"]
    item = json.load(open(os.path.join(here, "workflows", "swarm_item.json")))
    attempts = next(t for t in item["tasks"] if t["taskReferenceName"] == "attempts")   # the item's build-review loop
    start = next(t for t in attempts["loopOver"] if t["taskReferenceName"] == "start_switch")   # not given a build
    work = next(t for t in start["defaultCase"] if t["taskReferenceName"] == "work")
    assert work["inputParameters"]["modelRole"] == "${prep.output.modelRole}"
    assert work["inputParameters"]["allowedWriteRoots"] == "${prep.output.writeRoots}"


def _go_module_cache(root):
    """A tree as a Go build leaves it: the module cache's directories and files are read-only."""
    mod = os.path.join(root, ".cc-cache", "modcache", "k8s.io", "api@v0.37.2")
    os.makedirs(mod)
    with open(os.path.join(mod, "doc.go"), "w") as fh:
        fh.write("package api\n")
    os.chmod(os.path.join(mod, "doc.go"), 0o444)
    for d in (mod, os.path.dirname(mod), os.path.dirname(os.path.dirname(mod))):
        os.chmod(d, 0o555)


def test_a_copy_replaces_one_that_holds_a_read_only_module_cache(tmp_path):
    """Go's module cache is read-only, and a delete that ignored its errors left the old copy in place: the
    next copy landed one level down inside it, then failed with ``[Errno 17] File exists`` (run R150:
    ``swarm_gate`` failed four times and the run ended FAILED)."""
    from common import fs
    work = tmp_path / "work"
    work.mkdir()
    (work / "main.go").write_text("package main\n")
    _go_module_cache(str(work))
    dst = str(tmp_path / "scratch" / "clean")
    for _ in range(3):
        assert verify.copy_tree(str(work), dst) == dst
        assert sorted(os.listdir(dst)) == [".cc-cache", "main.go"]      # the tree itself, not a copy inside the old one
    fs.remove_tree(str(tmp_path / "scratch"))
    assert not os.path.exists(tmp_path / "scratch")
    fs.remove_tree(str(work))
    assert not work.exists()
    fs.remove_tree(str(work))            # nothing there: nothing to do


def test_a_reproduction_leaves_nothing_behind_and_the_next_one_runs(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / ".cc" / "checks").mkdir(parents=True)
    script = tmp_path / "verify-x.sh"
    script.write_text("exit 1\n")
    _go_module_cache(str(work))
    scratch = str(tmp_path / "verify-run-repro")
    finding = {"file": ".cc/checks/verify-x.sh", "command": "sh .cc/checks/verify-x.sh", "focus": "seams"}
    for _ in range(2):
        out = verify.reproduce(str(work), finding, str(script), scratch, dict(os.environ), {})
        assert out["ok"] is True and out["runs"]["tree"]["exitCode"] == 1
        assert not os.path.exists(scratch)
    from common import fs
    fs.remove_tree(str(work))


def test_check_strength_replays_a_literal_variable_and_a_trailing_blank_context_line(tmp_path, fake_task_input):
    work = _work(tmp_path)
    _write(work, "base.txt", "base=good\nFROM ${BASE_IMAGE}\n\n")
    git.git(work, "add", "base.txt")
    git.git(work, "commit", "-qm", "seed base")
    copy = verify.copy_tree(work, str(tmp_path / "review"))
    patch = "--- a/base.txt\n+++ b/base.txt\n@@ -1,3 +1,3 @@\n-base=good\n+base=bad\n FROM ${BASE_IMAGE}\n \n"
    script = "from pathlib import Path\nassert Path('base.txt').read_text().startswith('base=good')\n"
    finding = _finding(copy, "base", REQUEST, script, mutation=patch, check="add")
    fork = {"copies": {"verify_checks": {"focus": "checks", "path": copy}}}
    results = {"verify_checks": {"structured": {"findings": [finding]}}}
    result = _run_gate(fake_task_input, work, "literal", fork, results)
    standing, = result["blocking"]
    assert standing["mutation"] == patch
    assert {k: r["exitCode"] for k, r in standing["reproduction"]["runs"].items()} == {
        "tree": 0, "mutant": 1, "existing": 0}
    assert "${" not in json.dumps(verify.transport_group({"candidates": [finding]}))


def test_a_targeted_gate_corrects_independent_probes_and_keeps_an_unresolved_result(tmp_path, fake_task_input, monkeypatch):
    from swarm import fix_targets
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"])
    work = _work(tmp_path)
    marker = tmp_path / "repo/.cc-worktrees/swarm-run" / fix_targets.REPAIR_MARKER
    marker.parent.mkdir(exist_ok=True)
    marker.touch()
    copy = verify.copy_tree(work, str(tmp_path / "verifier"))
    quote = "add must reject non-numbers"
    one = _finding(copy, "string", quote, FAILS, expected="reject a string")
    two = _finding(copy, "list", quote, FAILS, expected="reject a list")
    fork = {"copies": {"verify_fidelity": {"focus": "fidelity", "path": copy}},
            "dynamicTasksInput": {"verify_fidelity": {"worktreePath": copy, "maxBudgetUsd": 3}}}
    result = {"verify_fidelity": {"structured": {"findings": [one, two]}, "costUsd": 1}}
    plan = swarm_gate_plan(fake_task_input(workdir=work, runId="", description=REQUEST, fork=fork,
                                           results=result)).output_data
    chain = plan["dynamicTasks"][0]["subWorkflowParam"]["workflowDefinition"]
    correction, *probes = chain["tasks"]
    assert correction["name"] == "coding_agent" and "maxBudgetUsd" not in correction["inputParameters"]
    assert len(probes) == len(plan["todo"]) == 2
    _write(copy, one["file"], "def test_string():\n    assert False, 'accepted a string'\n")
    fixed = {"probes": [{"id": "v1", "file": one["file"], "command": f"pytest {one['file']}::test_string"}]}
    outputs = {step["taskReferenceName"]: swarm_gate_reproduce(fake_task_input(
        group=group, workdir=work, runId="", correction=fixed, correctedFocus="fidelity")).output_data
        for step, group in zip(probes, plan["todo"])}
    assert [v["kind"] for v in outputs.values()] == ["blocking", "unresolved"]
    folded = swarm_gate(fake_task_input(runId="", plan=plan, reproduced={"chain": outputs}))
    # The probe that could not be run ends nothing and blocks nothing: the lead rules on the one that ran.
    assert folded.status == "COMPLETED" and folded.output_data["hasBlocking"] == "rule"
    assert folded.output_data["unresolved"][0]["id"] == "v2" and folded.output_data["counts"]["unresolved"] == 1
    assert folded.output_data["blocking"][0]["reproduction"]["runs"]["tree"]["exitCode"] == 1
    assert "### v1 (fidelity; defect)" in folded.output_data["table"] and "v2" not in folded.output_data["table"]


def test_a_missing_probe_dependency_is_unresolved_instead_of_a_product_defect(tmp_path):
    work = _work(tmp_path)
    copy = verify.copy_tree(work, str(tmp_path / "verifier"))
    finding = _finding(copy, "helper", "add must reject non-numbers", "import missing_verifier_module")
    out = verify.reproduce(work, finding, os.path.join(copy, finding["file"]), str(tmp_path / "scratch"),
                           os.environ.copy(), {})
    assert not out["ok"] and out["unresolved"] and "ModuleNotFoundError" in out["why"]



def _apply(tmp_path, fake_task_input, gate):
    work = _work(tmp_path)
    out = swarm_gate_apply(fake_task_input(
        workdir=work, runId="", repoPath=work, assessment="All green.", ceilingUsd=0, fork={"focuses": ["fidelity"]},
        gate=gate, rule={}))
    assert out.status == "COMPLETED", out.reason_for_incompletion
    return work, out.output_data


def test_a_probe_whose_runner_this_host_lacks_never_ends_the_run(tmp_path, fake_task_input, monkeypatch):
    """Run R163: every check green, the lead ready to deliver, and one verifier finding whose corrected probe
    was `pytest ...` on a host with no pytest. The reproduction exited 127, the fold failed the run, and since the
    fold runs nothing, eight resumptions failed the same way. Only a reproduction blocks delivery: a finding nothing
    could run is reported as a follow-up with the reason it did not run, and the run is delivered."""
    plan = {"todo": [{"id": "v1", "key": "k1", "candidates": [
        {"focus": "fidelity", "requirement": "Preserve existing workflows.", "source": "", "expected": "kept",
         "observed": "lost after a restart", "file": ".cc/checks/verify-preserve.py",
         "command": "pytest .cc/checks/verify-preserve.py::test_kept"}]}],
        "notes": [], "followUps": [], "dropped": [], "timedOut": []}
    reproduced = {"chain": {"reproduce_v1": {"id": "v1", "kind": "unresolved", "entry": {
        "id": "v1", "requirement": "Preserve existing workflows.",
        "why": "probe failed to execute: pytest: not found on PATH\n"}}}}
    folded = swarm_gate(fake_task_input(runId="", plan=plan, reproduced=reproduced))
    assert folded.status == "COMPLETED"
    gate = folded.output_data
    assert gate["hasBlocking"] == "none" and gate["table"] == "" and gate["counts"]["unresolved"] == 1
    work, out = _apply(tmp_path, fake_task_input, gate)
    assert out["delivered"] is True and out["reopen"] is False and out["items"] == []
    (follow_up,) = out["followUps"]
    assert follow_up["requirement"] == "Preserve existing workflows."
    assert "could not run its reproduction" in follow_up["why"] and "pytest: not found on PATH" in follow_up["why"]
    assert follow_up["focus"] == "fidelity" and follow_up["observed"] == "lost after a restart"
    assert out["verification"]["unresolved"] == [{"id": "v1", "requirement": "Preserve existing workflows.",
                                                  "why": "probe failed to execute: pytest: not found on PATH"}]
    assert "1 the harness could not run" in out["assessment"]
    # Nobody judged it, so it is not kept as ruled: a later run's verifier may raise it and have it reproduced.
    assert verify.read_ledger(work) == []
    # A quote of the request changes nothing: the verifier's word alone never blocks delivery.
    plan["todo"][0]["candidates"][0]["source"] = "request"
    quoted = swarm_gate(fake_task_input(runId="", plan=plan, reproduced=reproduced)).output_data
    assert quoted["hasBlocking"] == "none" and quoted["blocking"] == [] and quoted["counts"]["unresolved"] == 1


class _Reporter:
    """Stands in for the progress reporter: no thread, no server, and it keeps what the step said."""
    said: list[str] = []

    def __init__(self, task, heartbeat_s=30.0):
        type(self).said = []

    def start(self):
        return self

    def update(self, output):
        type(self).said.append(output.get("progress"))

    def ended(self):
        return False

    def stop(self):
        pass


@pytest.fixture
def no_pytest(tmp_path, fake_task_input, monkeypatch):
    """A gate whose one finding's probe runs with pytest, on a host that has none until the test says so. ``go(run)``
    runs the reproduction step; ``on_pause(n)`` is called at each wait between two looks at the host."""
    from common import progress, tools
    from swarm import approval, fix_targets
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"])
    monkeypatch.delenv("TOOL_INSTALL", raising=False)
    state = {"has": False, "pauses": 0, "on_pause": lambda n: None, "installs": [], "now": 0.0}
    real = tools.on_path
    monkeypatch.setattr(tools, "on_path", lambda tool: real(tool) if tool != "pytest" or state["has"] else "")

    def install(tool, runner=None):
        state["installs"].append(tool)
        state["has"] = True
        return True, f"installed {tool}"

    def pause(seconds):
        assert seconds == approval.POLL_S   # a pause between two looks, never a spin
        state["pauses"] += 1
        state["now"] += seconds
        state["on_pause"](state["pauses"])
    monkeypatch.setattr(tools, "install", install)
    monkeypatch.setattr(progress, "ProgressReporter", _Reporter)
    # The step's own clock only (each pause moves it on): the probe it runs afterwards sleeps for real
    # (check_execution).
    import types
    monkeypatch.setattr(approval, "time", types.SimpleNamespace(sleep=pause, monotonic=lambda: state["now"]))
    work = _work(tmp_path)
    marker = tmp_path / "repo/.cc-worktrees/swarm-run" / fix_targets.REPAIR_MARKER
    marker.parent.mkdir(exist_ok=True)
    marker.touch()
    copy = verify.copy_tree(work, str(tmp_path / "verifier"))
    one = _finding(copy, "string", "add must reject non-numbers", FAILS, expected="reject a string")
    fork = {"copies": {"verify_fidelity": {"focus": "fidelity", "path": copy}},
            "dynamicTasksInput": {"verify_fidelity": {"worktreePath": copy, "maxBudgetUsd": 3}}}
    plan = swarm_gate_plan(fake_task_input(
        workdir=work, runId="", description=REQUEST, fork=fork, repoPath=work, target=None, waitMinutes=0,
        results={"verify_fidelity": {"structured": {"findings": [one]}, "costUsd": 1}})).output_data
    _write(copy, one["file"], "def test_string():\n    assert False, 'accepted a string'\n")
    fixed = {"probes": [{"id": "v1", "file": one["file"], "command": f"pytest {one['file']}::test_string"}]}
    state.update(plan=plan, work=work, go=lambda run, wait_minutes=0: swarm_gate_reproduce(fake_task_input(
        group=plan["todo"][0], workdir=work, runId=run, repoKey=work, waitMinutes=wait_minutes, correction=fixed,
        correctedFocus="fidelity")).output_data)
    return state


def test_a_probe_whose_runner_this_host_lacks_waits_until_someone_installs_it(no_pytest):
    """Run R163's probe was `pytest ...` on a host with no pytest. Nobody was asked: the probe exited 127 and the
    run ended FAILED. Its person installed pytest the next morning and nothing could use it, because the reproduction
    had already answered. A command the work needs and the host lacks is a `tool` request: asked once, the step waits
    and looks at the host, and the probe runs when the tool is there, with no click needed."""
    from common import permissions
    state = no_pytest
    state["on_pause"] = lambda n: state.update(has=n >= 2)   # someone installs pytest during the second wait
    out = state["go"]("gate-run")
    assert out["kind"] == "blocking" and out["entry"]["reproduction"]["runs"]["tree"]["exitCode"] == 1
    assert state["pauses"] == 2 and state["installs"] == []
    (request,) = permissions.requests("gate-run").values()
    assert (request["kind"], request["target"], request["by"]) == ("tool", "pytest", "harness:gate")
    assert "finding v1" in request["why"]
    assert permissions.decisions("gate-run")[request["id"]]["decision"] == "answered"
    assert permissions.pending("gate-run") == []
    assert all("waiting for `pytest`: install it on this host, or grant" in said for said in _Reporter.said)
    # The chain gives each reproduction what the wait needs: the repository's key for standing grants, and how long
    # a permission may be waited for.
    chain = state["plan"]["dynamicTasks"][0]["subWorkflowParam"]["workflowDefinition"]["tasks"]
    assert chain[-1]["inputParameters"]["repoKey"] == "${workflow.input.repoKey}"
    assert chain[-1]["inputParameters"]["waitMinutes"] == "${workflow.input.waitMinutes}"
    given = state["plan"]["dynamicTasksInput"]["reproductions_chain"]
    assert given["repoKey"] == state["work"] and given["waitMinutes"] == 0


def test_a_grant_has_the_harness_install_the_runner_and_the_probe_runs(no_pytest):
    from common import permissions
    state = no_pytest
    state["on_pause"] = lambda n: permissions.decide("gate-run", next(iter(permissions.requests("gate-run"))), "grant",
                                                     by="approver") if n == 1 else None
    out = state["go"]("gate-run")
    assert state["installs"] == ["pytest"] and state["pauses"] == 1
    assert out["kind"] == "blocking"


def test_a_refused_runner_leaves_the_probe_unrun_and_the_finding_reported(no_pytest, fake_task_input, monkeypatch):
    """Denied, the probe is not started (it could only exit 127): the finding is unresolved by its mechanism, and the
    fold reports it instead of ending the run."""
    from common import permissions
    state = no_pytest
    state["on_pause"] = lambda n: permissions.decide("gate-run", next(iter(permissions.requests("gate-run"))), "deny",
                                                     by="approver") if n == 1 else None
    monkeypatch.setattr(verify, "reproduce", lambda *a: pytest.fail("ran a probe whose runner was refused"))
    out = state["go"]("gate-run")
    assert out["kind"] == "unresolved" and state["installs"] == []
    assert out["entry"]["why"] == ("its runner `pytest` is not installed on this host "
                                   "(an approver denied installing it)")
    plan_in = {k: state["plan"][k] for k in ("todo", "notes", "followUps", "dropped", "timedOut")}
    folded = swarm_gate(fake_task_input(runId="", plan=plan_in, reproduced={"chain": {"reproduce_v1": out}}))
    assert folded.status == "COMPLETED" and folded.output_data["hasBlocking"] == "none"
    assert folded.output_data["unresolved"][0]["why"] == out["entry"]["why"]


def test_a_run_that_bounds_its_waits_reports_the_probe_when_nobody_answers_in_time(no_pytest, monkeypatch):
    """`permissionWaitMinutes` bounds every permission wait of a run (docs/PERMISSIONS.md); 0 waits until answered.
    When it runs out the probe is not started, and the finding says nobody decided."""
    from common import permissions
    state = no_pytest
    monkeypatch.setattr(verify, "reproduce", lambda *a: pytest.fail("ran a probe whose runner is not on this host"))
    out = state["go"]("gate-run", wait_minutes=0.2)   # 12 s: three looks, 5 s apart
    assert state["pauses"] == 3 and state["installs"] == []
    assert out["kind"] == "unresolved"
    assert out["entry"]["why"] == ("its runner `pytest` is not installed on this host "
                                   "(nobody decided the request to install it)")
    assert [r["target"] for r in permissions.pending("gate-run")] == ["pytest"]   # still there for a later answer


def test_a_python_with_no_pytest_module_is_a_probe_that_did_not_run_not_a_defect():
    """`python3 -m pytest <file>` on a Python without pytest exits 1 like a failed test, and the exit code alone read
    as the defect reproduced."""
    out = {"exitCode": 1, "stalled": False, "output": "/usr/bin/python3: No module named pytest\n"}
    assert verify.probe_error(out, "python3 -m pytest .cc/checks/verify-x.py::test_x")
    assert not verify.probe_error({"exitCode": 1, "stalled": False, "output": "1 failed in 0.02s"},
                                  "python3 -m pytest .cc/checks/verify-x.py::test_x")

"""Exercise item continuation, real checks, local handoff and board transitions in a disposable repo.

The agent reports are scripted so the same sequence of budget misses can be replayed.
No worker, domain, remote Git repository or operator ledger is used.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workers"))


def exercise(home):
    from common import team_board, measure_plan, check_outcomes
    from conductor.client.http.models.task import Task
    from swarm import tasks, measure, fix_targets
    run = str(uuid.uuid4())
    repo, tree = home / "repo", home / "work"

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tree), *args], text=True).strip()

    tree.mkdir()
    git("init", "-qb", "repair")
    subprocess.run(["git", "init", "-qb", "main", str(repo)], check=True)
    git("config", "user.name", "Evaluation")
    git("config", "user.email", "eval@example.org")
    base = dict(runId=run, workdir=str(tree), repoPath=str(repo), branch="repair", round=1, maxRounds=5)

    def step(fn, **inputs):
        task = Task(workflow_instance_id=run, task_id=str(uuid.uuid4()), task_type=fn.__name__,
                    input_data={**base, **inputs})
        result = fn(task)
        assert "FAILED" not in str(result.status), (fn.__name__, result.reason_for_incompletion)
        return result.output_data

    def board(item):
        return team_board.fold_board(run)["items"][item["id"]]

    cache = tree / ".cc-cache"
    cache.mkdir()
    checks_dir = tree / ".cc/checks"
    checks_dir.mkdir(parents=True)
    checks = []
    for name in ("api-import", "cli-import"):
        script = f".cc/checks/{name}.sh"
        (tree/script).write_text("python3 -B -c 'import shared_dependency, product; assert product.value == 10'\n")
        checks.append(dict(id=name, file=script, command=f"bash {script}", level="integration"))
    (tree/".cc/checks.json").write_text(json.dumps(checks))
    (tree/".gitignore").write_text(".cc-cache/\n")
    git("add", ".")
    git("commit", "-qm", "Checks")

    def measure_tree():
        selected = fix_targets.for_items(str(tree), [dict(id="repair", fixes=[c["id"] for c in checks])], run)
        rows = [measure.run_one(str(tree), "", {}, c, alone=True) for c in selected]
        assert len(rows) == 2, rows
        record = dict(tree=git("rev-parse", "HEAD^{tree}"), results=rows)
        (tree / measure_plan.LAST_MEASUREMENT).write_text(json.dumps(record))
        return rows

    rows = measure_tree()
    assert all(r["outcome"] == "DEPENDENCY_BLOCKED" for r in rows), rows
    verdict = dict(structured=dict(items=[], assessment="Missing import"))
    first = step(tasks.swarm_round, evaluation=verdict, allGreen=False)
    print(run, "shared prerequisite", [i["id"] for i in first["items"]], flush=True)
    assert not first["delivered"] and len(first["items"]) == 1, first
    item = first["items"][0]
    assert set(item["fixes"]) == {c["id"] for c in checks}
    item = check_outcomes.recovery_item(item, rows, checks)
    assert item["verificationOnly"] and set(item["owns"]) == {c["file"] for c in checks}
    # Restore the missing dependency independently. Only the resulting assertion
    # failure authorizes an implementation fix.
    (tree / "shared_dependency.py").write_text("# installed dependency\n")
    target = tree / "product.py"
    target.write_text("value = 0\n")
    git("add", ".")
    git("commit", "-qm", "Restore prerequisites")
    rows = measure_tree()
    assert all(r["outcome"] == "ASSERTION_FAILED" for r in rows), rows
    base["round"] = 2
    decision = step(tasks.swarm_round, evaluation=verdict, allGreen=False)
    assert len(decision["items"]) == 1 and decision["items"][0]["id"] != item["id"]
    item = decision["items"][0]
    assert set(item["fixes"]) == {c["id"] for c in checks}
    base["round"] = 3
    team_board.post_item(run, "lead", item)
    contract = dict(requiredChecks=[c["id"] for c in checks])
    assert not step(tasks.swarm_finish, delivered=True, contract=contract)["delivered"]
    for attempt in range(1, 11):
        prep = step(tasks.swarm_item_prep, item=item)
        assert prep["prepared"] and board(item)["state"] == "in_progress"
        target.write_text(f"value = {attempt}\n")
        git("add", target.name)
        git("commit", "-qm", f"Revision {attempt}")
        rows = measure_tree()
        joined = {"check": {"results": [dict(r, n=n) for n, r in enumerate(rows, 1)]}}
        final = attempt == 10
        work = dict(status="error_max_budget_usd" if attempt == 1 else "success",
                    fileChanges=[dict(path=target.name, status="M")],
                    structured=None if attempt == 1 else dict(done=final, blockers=[] if final else ["cap_reached"]))
        args = dict(item=item, itemId=item["id"], work=work, ownChecks=joined)
        reviewing = step(tasks.swarm_item_reviewing, **args)
        result = step(tasks.swarm_item_release, **args, reviewing=reviewing["review"],
                      review=dict(structured=dict(accepted=final)))
        print("attempt", attempt, board(item)["state"], board(item).get("waitingFor"), flush=True)
        assert result["again"] == (not final) and result["accepted"] == final
        if not final:
            assert board(item)["waitingFor"] == "assignment"
            item = result["next"]
    assert board(item)["state"] == "done" and not board(item)["waitingFor"]
    settled = step(tasks.swarm_round, evaluation=dict(structured=dict(items=[], delivered=True)), allGreen=True)
    assert settled["delivered"], settled
    handoff = step(tasks.swarm_finish, delivered=settled["delivered"], contract=contract)
    assert handoff["delivered"] and handoff["passedChecks"] == sorted(contract["requiredChecks"]), handoff
    assert subprocess.check_output(["git", "-C", str(repo), "show", "repair:product.py"],
                                   text=True).strip() == "value = 10"
    print("handoff", handoff["verdict"], handoff["passedChecks"], flush=True)
    for name, cause in (("no-change", "architect"), ("permission", "permission"), ("stopped", "architect")):
        item = dict(id=name, kind="impl", title=name)
        team_board.post_item(run, "lead", item)
        for n in range(2):
            work = dict(status="interrupted" if name == "stopped" else "success", structured=dict(done=False))
            if name == "permission":
                work["structured"]["permissions"] = [dict(kind="network",target="example.invalid")]
            result = step(tasks.swarm_item_release, item=item, work=work)
            if not result["again"]:
                break
            item = result["next"]
        assert n == int(name == "no-change") and not result["again"] and board(item)["waitingFor"] == cause
        print(name, board(item)["waitingFor"])
    for flow in ("product", "qa", "deploy"):
        item = dict(id=f"{flow}-work", flow=flow, kind="impl", title="Complete draft")
        team_board.post_item(run, "lead", item)
        draft = tree / f"{flow}.md"
        for version in range(1, 4):
            draft.write_text(f"Evidence for section {version}\n")
            work = dict(status="error_max_budget_usd", fileChanges=[dict(path=draft.name, status="M")])
            result = step(tasks.swarm_item_release, item=item, work=work)
            assert result["again"] and board(item)["waitingFor"] == "assignment"
            item = result["next"]
        print(flow, "continued to attempt", item["attempt"])

    item = dict(id="unfunded", kind="impl", title="Budget")
    team_board.post_item(run, "lead", item)
    from common import budget_gate
    step(tasks.swarm_item_prep, item=item, ceilingUsd=0.01)
    assert board(item)["state"] != "budget"
    budget_gate.record_spend(run, "other", usd=0.01)
    step(tasks.swarm_item_prep, item=item, ceilingUsd=0.01)
    assert board(item)["state"] == "budget" and board(item)["waitingFor"] == "budget"
    print("unfunded", board(item)["state"])

    # cf186a0a sent an item reviewer to rebuild packages before the only
    # measurement that can check the spec. Exercise both workflow switches.
    from common import blackboard, git as git_ops
    from swarm import verify
    run = str(uuid.uuid4())
    base.update(runId=run, round=1)
    item = dict(id="recover-proof", title="Recover verification", kind="fix", fixes=["spec-conformance"])
    team_board.post_item(run, "lead", item)
    blackboard.post_fact(run, "harness", tasks.ROUND_KIND, dict(round=1, items=[item], compiled=True))
    args = dict(item=item, itemId=item["id"], work=dict(status="success", structured=dict(
        done=True, files=["product.py"], tried=["Ran both import checks on the repaired tree."])))
    decision = step(tasks.swarm_item_reviewing, **args)
    print(run, "spec-only item review", decision["review"], flush=True)
    assert decision["review"] == "skip" and "round review" in decision["why"]
    release = step(tasks.swarm_item_release, **args, reviewing=decision["review"])
    report = tasks._round_facts(run, 1, tasks.REPORT_KIND)[-1]
    assert release["accepted"] and report["reviewBy"] == "lead" and report["reviewAccepted"] is None
    context = dict(run=run, round=1, planned=[c["id"] for c in checks])
    measured = dict(allGreen=True, tree=git_ops.working_tree(str(tree)), results=measure_tree())
    reason = verify.review_reason(str(tree), context, measured)
    print(run, "integration review", reason, flush=True)
    assert "still needs a review decision" in reason, reason
    assert verify.review_reason(str(tree), context, {**measured, "allGreen": False})
    for change in (dict(attempt=2), dict(flow="qa"), dict(flow="product"), dict(flow="deploy"),
                   dict(checks=["cli-import"]), dict(fixes=["api-import", "spec-conformance"])):
        candidate = {**item, **change}
        result = step(tasks.swarm_item_reviewing, **{**args, "item": candidate}, ownChecks=joined)
        assert result["review"] == "run", (change, result)
    required = {"review": [{"name": "security-review", "required": True}]}
    assert step(tasks.swarm_item_reviewing, **args, skills=required)["review"] == "run"
    print(run, "mixed, retry, required skill, QA, product and deploy still select item review")



if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(CSF_HOME=home, STATE_DIR=home + "/state", FACTORY_STORAGE="sqlite",
                          CONDUCTOR_SERVER_URL="http://127.0.0.1:1/api")
        exercise(Path(home).resolve())

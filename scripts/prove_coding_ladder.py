"""Run real workstream dispatch, isolated tests and release on the current Conductor fleet."""
import json
from pathlib import Path
import tempfile
from uuid import uuid4

from prove_workstream_recovery import finish, git, start, worker_domain
from common.model_policy import resolve_model_policy, select_role_tier
from swarm.coder import _simple
from swarm.measure import _task_inputs


def exercise(root):
    work = str(root)
    run = str(uuid4())
    (root / ".cc").mkdir()
    check = dict(id="value", file="verify.py", command="python3 verify.py", level="unit", n=1)
    checks = [check, {**check, "id": "second-value", "n": 2}]
    (root / ".cc/checks.json").write_text(json.dumps(checks))
    (root / "verify.py").write_text("from value import value\nassert value == 5, value\n")
    (root / "value.py").write_text("value = 0\n")
    git.ensure_ready(work, preserve_worktree=True)
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Fixture with a failing assertion")
    paths = ["value.py", "verify.py"]
    base = git.working_tree(work)
    resolution = resolve_model_policy({"modelProfile": "standard"})
    # Two parallel failures in a pass and replaying a red receipt cannot skip a tier.
    # The invalid import is an environment failure and the unchanged tree reuses its receipt.
    cases = [("value = 1", 0, "ASSERTION_FAILED"), ("import missing_ladder_fixture", 1, "DEPENDENCY_BLOCKED"),
             ("value = 2", 1, "ASSERTION_FAILED"), ("value = 2", 2, "ASSERTION_FAILED"),
             ("value = 3", 2, "ASSERTION_FAILED"), ("value = 4", 3, "ASSERTION_FAILED"),
             ("value = -1", 4, "ASSERTION_FAILED"), ("value = 5", 4, "PASS")]
    for n, (source, rung, expected) in enumerate(cases, 1):
        (root / "value.py").write_text(source + "\n")
        item = dict(id="value", kind="implement", title="Value", brief="Set value to five.", owns=paths, dependsOn=[],
                    checks=[c["id"] for c in checks], coderSinglePass=True, ownerTests=True, passNumber=n, rung=99)
        if n > 1:
            item["reviewCorrection"] = {"paths": []}
        common = dict(workdir=work, repoPath=work, runId=run, item=item, round=n, modelResolution=resolution,
                      ceilingUsd=2, branch="main", description=item["brief"])
        prep = _simple("swarm_item_prep", "issue", dict(common, binding=dict(baseTree=base, inputPaths=paths)))
        groups = [dict(ref=f"verify_{idx}", run=run, workstream=item, checks=[c], baseTree=base, inputPaths=paths)
                  for idx, c in enumerate(checks)]
        steps, parameters = _task_inputs(work, f"coding-ladder-{n}", groups)
        fork = dict(name="parallel", type="FORK_JOIN", taskReferenceName="both",
                    forkTasks=[[dict(step, inputParameters=parameters[step["taskReferenceName"]])] for step in steps])
        join = dict(name="join", type="JOIN", taskReferenceName="tested", joinOn=list(parameters))
        report = dict(status="success", structured=dict(done=True, files=["value.py"], summary="Prepared fixture."),
                      claim="${issue.output.claim}")
        release = _simple("swarm_item_release", "release", dict(common, item="${issue.output.issuedItem}",
                          work=report, rung="${issue.output.rung}", claim="${issue.output.claim}",
                          review={"structured": {"accepted": True}}, ownChecks={key: "${" + key + ".output}" for key in parameters}))
        wf = finish(start(dict(name="csf_verify_coding_ladder", version=1, schemaVersion=2, tasks=[prep, fork, join, release]),
                          {}, worker_domain.local()))
        rows = {t["referenceTaskName"]: t["outputData"] for t in wf["tasks"]}
        issued, finished = rows["issue"], rows["release"]
        actual = [rows[key]["results"][0]["outcome"] for key in parameters]
        assert actual == [expected, expected] and issued["rung"] == rung, (actual, expected, issued["rung"], rung)
        assert finished["accepted"] == (expected == "PASS"), finished
        tier, _ = select_role_tier(dict(modelTier=rung, modelResolution=resolution), role="coding_loop")
        assert issued["modelRole"] == "coding_loop"
        assert all(issued["codingTier"][key] == tier[key] for key in ("agent", "model", "effort"))
        print(f"  {tier['model']} / {tier['effort']}, {actual}", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="csf-coding-ladder-") as folder:
        exercise(Path(folder))

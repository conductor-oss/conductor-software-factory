"""Exercise the coding agent's test interface with real Git changes and a failing process."""
import argparse
import json
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from prove_workstream_recovery import finish, git, start, worker_domain
from swarm import owner_tests


def request(data):
    # Start a fresh process for every call. Only the durable runner records survive.
    raw = subprocess.check_output([sys.executable, __file__, "--request", json.dumps(data)], text=True)
    return json.loads(raw)


def exercise(root):
    work, run = str(root), str(uuid.uuid4())
    check = dict(id="distance", level="unit", n=1, command="python3 verify.py")
    item = dict(id="distance", title="Convert distance", brief="Return six for three.", checks=["distance"],
                owns=["distance.py", "verify.py"], dependsOn=[], kind="implement", coderSinglePass=True, ownerTests=True)
    (root / ".cc").mkdir()
    (root / ".cc/checks.json").write_text(json.dumps([check]))
    code = root / "distance.py"
    code.write_text("def double(x): return x\n")
    # A unique marker written by each real invocation distinguishes execution from replay.
    (root / "verify.py").write_text("from distance import double\nfrom uuid import uuid4\n"
                                     "print(uuid4(), flush=True)\nassert double(3) == 6\n")
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    git.git(work, "add", ".")
    git.git(work, "commit", "-qm", "Supply a failing implementation")
    binding = dict(baseTree=git.working_tree(work), inputPaths=item["owns"])
    inputs = dict(workdir=work, repoPath=work, runId=run, item=item, round=1, binding=binding,
                  modelResolution={"roles": {"code": {"tiers": [{"agent": "claude", "model": "claude-sonnet-5"}]}}},
                  ceilingUsd=2, description=item["brief"])
    step = dict(name="swarm_item_prep", type="SIMPLE", taskReferenceName="issue", inputParameters=inputs)
    workflow = finish(start(dict(name="csf_verify_owner_coding_loop", version=1, schemaVersion=2, tasks=[step]),
                            {}, worker_domain.local()))
    claim = workflow["tasks"][0]["outputData"]["claim"]
    group = dict(workstream=item, checks=[check], run=run, **binding)
    data = dict(work=work, claim=claim, group=group)
    completion = dict(worktreePath=work, spendRunId=run, claim=claim)
    def pending():
        return owner_tests.outstanding(completion, {"distance": group})

    assert pending() == ["distance"]
    first = request(data)
    assert first["outcome"] == "ASSERTION_FAILED" and not first.get("reused"), first
    (root / "unrelated.txt").write_text("independent work")
    same = request(data)
    assert same["repairRequired"] and same["output"] == first["output"] and pending() == ["distance"]
    code.write_text("def double(x): return x+1\n")
    different = request(data)
    assert different["outcome"] == "ASSERTION_FAILED" and different["output"] != first["output"]
    code.write_text("def double(x): return x\n")
    reverted = request(data)
    assert reverted["repairRequired"] and reverted["output"] == first["output"]
    code.write_text("def double(x): return 2*x\n")
    passed = request(data)
    assert passed["outcome"] == "PASS" and not pending()
    code.write_text("def double(x): return 0\n")
    assert pending() == ["distance"]
    print("Recorded failure, unchanged retry, sibling edit, different failure, reverted failure, "
          "passing fix and stale pass verified.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request")
    args = parser.parse_args()
    if args.request:
        data = json.loads(args.request)
        watcher = owner_tests.OwnerTests("", "distance", worktree=data["work"])
        watcher.configure({}, data["work"], data["claim"])
        print(json.dumps(watcher.run_check(data["group"])))
    else:
        with tempfile.TemporaryDirectory(prefix="csf-coding-loop-") as folder:
            exercise(Path(folder))

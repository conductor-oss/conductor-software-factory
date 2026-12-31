"""Replay the conflicting launch modes of 7de14f90 through setup and actual script execution.

The transport captures launch payloads locally. No build is submitted or published.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "workers"), str(root / "console")]


def replay(home):
    from console import app
    from common import blackboard as bb
    from conductor.client.http.models.task import Task
    from swarm import tasks, measure, fix_targets
    source = str(uuid.uuid4())
    repo = home / "repo"
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()
    git("init", "-q", "-b", "main")
    (repo / "product").mkdir()
    (repo / "product/roadmap.md").write_text("# Roadmap\n## 1. Import\nAccept text.\n## 2. Export\nSave text.\n")
    git("add", "product")
    git("-c", "user.email=proof@example.org", "-c", "user.name=Proof", "commit", "-qm", "Product")
    handoff = dict(branch="main", commit=git("rev-parse", "HEAD"), sourceRepoPath=str(repo))
    prior = dict(workflowName="product", workflowId=source, status="COMPLETED",
                 input=dict(review=True), output=dict(sourceHandoff=handoff))
    bb.post_fact(source, "lead", "product_round", {"review":{"topThree":[{"title":"Fix import","why":"Lost text"}]}})
    starts = []
    def capture(req):
        if req.get_method()=="POST":
            assert req.full_url.endswith("/workflow")
            starts.append(json.loads(req.data)["input"])
            return io.BytesIO(str(uuid.uuid4()).encode())
        return io.BytesIO(json.dumps(prior).encode())
    # An interpreter binary can contain a build command as data. Only the
    # actual build scripts here need to serialize their output directories.
    (repo/"artifact").write_bytes(b"\0 mvn gradle ")
    (repo/"a.sh").write_text("mvn --version\n")
    (repo/"b.sh").write_text("gradle --version\n")
    independent=[dict(id=f"python{i}", command=f"{sys.executable} parse.py artifact") for i in range(3)]
    jvm=[dict(id=f"{a}{n}", command=f"bash {a}.sh") for a in "ab" for n in range(2)]
    grouped, alone = measure.groups(str(repo), independent+jvm, spec=False, prefix="check")
    scheduled, _ = measure.fork_inputs(str(repo), source, grouped)
    assert not alone and sum(t["type"]=="SIMPLE" for t in scheduled)==3
    assert {t["taskReferenceName"] for t in scheduled if t["type"]=="SUB_WORKFLOW"} == {
        "check_maven_lane_chain", "check_gradle_lane_chain"}
    for mode in ("whole","chain","review"):
        payload = dict(workflow="swarm_coder", continueFrom=source, buildAgain=True, values=dict(repoPath=str(repo)))
        if mode=="whole":
            payload["wholeRoadmap"] = dict(product=source,step=1)
        if mode=="chain":
            payload["allSteps"] = True
        result = app.launch(payload, author="human:proof@example.org", opener=capture, skill_defaults={})
        assert result.get("ok"),result
        body, run = starts[-1], result["run"]
        task = Task(task_id=str(uuid.uuid4()),workflow_instance_id=run,task_type="swarm_setup",
                    input_data={**body,"runId":run})
        setup = tasks.swarm_setup(task)
        assert setup.output_data.get("workdir"),str(setup.output_data)[:320]
        tree = Path(setup.output_data["workdir"])
        folder = tree/".cc/checks"
        folder.mkdir(parents=True, exist_ok=True)
        (folder/"import.sh").write_text("echo checked > ran\n")
        (folder/"unrelated.sh").write_text("touch unrelated\nexit 1\n")
        checks = [dict(id=name,command=f"bash .cc/checks/{name}.sh",file=f".cc/checks/{name}.sh",
                       scenario="Verify text import", level="integration") for name in ("import","unrelated")]
        (tree/".cc/checks.json").write_text(json.dumps(checks))
        selected = fix_targets.for_items(str(tree),[{"id":"import","fixes":["import"]}],run)
        row=measure.run_one(str(tree),"",{},selected[0],alone=True)
        print(mode,run,"repair",body.get("repair",False),row.get("outcome"),row.get("command"),flush=True)
        assert not (tree/"unrelated").exists()
        if mode=="review":
            assert body.get("repair") and not (tree/"ran").exists() and row["outcome"]=="INVALID_CHECK"
        else:
            assert not body.get("repair") and (tree/"ran").exists() and row["outcome"]=="PASS",str(row)[:360]


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(CSF_HOME=tmp, STATE_DIR=tmp+"/state", FACTORY_STORAGE="sqlite",
                          WORKER_DOMAINS="off", CONDUCTOR_SERVER_URL="http://127.0.0.1:1/api")
        replay(Path(tmp).resolve())

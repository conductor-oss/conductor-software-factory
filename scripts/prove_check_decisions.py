"""Exercise decision routing through an isolated board, permission gate and architect context."""
import os
from pathlib import Path
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))


def exercise(home):
    from common import blackboard as bb, permissions
    from conductor.client.http.models.task import Task
    from swarm import approval, tasks

    assignment = dict(id="repair-api", fixes=["route-parser", "route-search"])
    author = "implementer:" + assignment["id"]
    requests = [
        dict(kind="decision", target="repair-api.fixes entry `route-parser`",
             why="The work item has no registered check in .cc/checks.json."),
        dict(kind="decision", target="Remove route-search from repair-api.fixes and close the item",
             why="Only the architect owns the acceptance checks."),
        dict(kind="decision", target=".cc/checks.json route-parser", why="Review the selector."),
    ]
    for stage in ("submit", "resubmit", "requeue"):
        run = str(uuid.uuid4())
        bb.post_fact(run, "harness", "swarm_round", dict(round=2, compiled=True, items=[assignment]))
        if stage != "submit":
            for req in requests:
                rid = permissions.request_id(req["kind"], req["target"])
                bb.post_fact(run, author, permissions.REQUEST_KIND, dict(req, id=rid, by=author, round=2))
        if stage != "requeue":
            result = permissions.submit(run, 2, requests, by=author, workdir=home, repo_key=home)
            assert not result["pending"]
        else:
            permissions.settle_lead(run)
        assert not permissions.pending(run)
        task = Task(task_type="swarm_permissions", task_id=str(uuid.uuid4()), workflow_instance_id=run,
                    input_data=dict(runId=run, round=2, workdir=home, repoPath=home))
        gate = approval.swarm_permissions(task).output_data
        assert not gate["pending"] and not gate["stop"] and not gate["waitedSeconds"]
        context = tasks._granted(run)
        assert all(req["target"] in context["permissions"] for req in requests)
        assert not permissions.settle_lead(run)
        assert len(bb.read_facts(run, kind=permissions.DECISION_KIND)) == len(requests)
        assert all(d["decision"] == "noted" and d["by"] == "policy:lead"
                   for d in permissions.decisions(run).values())
        assert not permissions.grants(run)["writableRoots"] and not permissions.grants(run)["allowedDomains"]
        assert bb.read_facts(run, kind="swarm_round")[-1]["data"]["items"] == [assignment]
        print(run, stage, "passed through to architect without grants")

    # No decision on unrelated access, even when a protected file occurs in the explanation.
    controls = [dict(kind=k, target=t, why="Related to .cc/checks.json") for k, t in (
        ("network", "restricted.example.org"), ("write", ".claude/settings.json"),
        ("decision", "Publish changes to the repository"), ("deploy", "staging"),
        ("decision", "unknown.fixes entry route-search"), ("decision", "Change the role for repair-api.fixes"),
    )]
    permissions.submit(run, 2, controls, by=author, workdir=home, repo_key=home)
    permissions.submit(run, 3, [dict(kind="decision", target="repair-api.fixes entry route-parser")],
                       by=author, workdir=home, repo_key=home)
    assert not permissions.settle_lead(run)
    assert len(permissions.pending(run)) == len(controls) + 1
    print(run, "unrelated access, wrong round and unknown assignments remain pending")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        os.environ.update(CSF_HOME=folder, FACTORY_STORAGE="sqlite", STATE_DIR=folder + "/state",
                          CONDUCTOR_SERVER_URL="http://127.0.0.1:1/api")
        exercise(folder)

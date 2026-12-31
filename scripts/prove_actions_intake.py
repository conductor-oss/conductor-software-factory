"""Replay a failed GitHub PR run through intake and read-only CI observation on a scratch server.

Use a disposable Conductor server and an open PR with settled, failing checks.
Run with workers/.venv/bin/python scripts/prove_actions_intake.py RUN_URL PR_NUMBER.
Only the disposable bare repository accepts pushes. GitHub is queried read-only.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workers"))
from common import conductor_config, git, links
from conductor.client.http.api.task_resource_api import TaskResourceApi
from conductor.client.http.api_client import ApiClient
from swarm import link


def main(url, number):
    ref = links.parse(url)
    assert ref.kind == "ci_run" and ref.host == "github.com"
    config = conductor_config.configuration_from_env()
    server = urlsplit(config.host)
    if server.hostname not in ("localhost", "127.0.0.1") or server.port in (None, 8080):
        raise SystemExit("Use a disposable local Conductor server on a separate port")
    api = TaskResourceApi(ApiClient(configuration=config))
    call = conductor_config.api
    workers = {"swarm_intake": link.swarm_intake, "swarm_publish": link.swarm_publish, "swarm_ci": link.swarm_ci}
    workflow = json.loads((ROOT / "workers/workflows/swarm.json").read_text())
    intake, publish, ci = [t for t in workflow["tasks"] if t["name"] in workers]
    # Hand off the unmodified PR head so CI observes the same revision GitHub actually tested.
    publish["inputParameters"] = {k: v for k, v in publish["inputParameters"].items()
                                  if k in ("target", "publish", "repoPath", "runId")}
    publish["inputParameters"].update(branch="candidate", head="${intake.output.target.headSha}",
                                      delivered=True, publishHarnessFiles=True)
    ci["inputParameters"].update(ready="keep", spentUsd=0)
    name = f"actions_intake_evaluation_{number}"
    domain = uuid.uuid4().hex
    for key in workers:
        api.poll(key, workerid=domain, domain=domain)
    call("PUT", "/metadata/workflow", [dict(name=name, version=1, schemaVersion=2,
         ownerEmail="factory@example.org", tasks=[intake, publish, ci])])
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(FACTORY_STORAGE="files", SWARM_BLACKBOARD_DIR=tmp + "/board", STATE_DIR=tmp + "/state")
        remote = tmp + "/mirror.git"
        git.ensure_ready(tmp)
        git.git(tmp, "init", "--bare", remote)
        link.github.ensure_git_auth()
        git.git(tmp, "remote", "add", "origin", f"https://github.com/{ref.slug}.git")
        git.git(tmp, "fetch", "-q", "--no-tags", "origin", f"refs/pull/{number}/head")
        git.git(tmp, "branch", "-f", "candidate", "FETCH_HEAD")
        git.git(tmp, "checkout", "-q", "candidate")
        for mode, request in [("none", {"description": f"Fix CI\n{url}"}), ("pr", {"link": url})]:
            wid = call("POST", "/workflow", {"name": name, "taskToDomain": {"*": domain},
                       "input": {"repoPath": tmp, "ceilingUsd": 60, **request}})
            print(wid, mode, flush=True)
            while True:
                run = call("GET", "/workflow/" + wid)
                if run["status"] != "RUNNING":
                    break
                for task in run["tasks"]:
                    if task["status"] != "SCHEDULED":
                        continue
                    key = task["taskType"]
                    claimed = api.poll(key, workerid=domain, domain=domain)
                    if claimed and claimed.task_id:
                        assert claimed.workflow_instance_id == wid
                        if key == "swarm_publish":
                            target = claimed.input_data["target"]
                            if target["kind"] != "pull" or target["number"] != number:
                                raise RuntimeError("Unexpected destination")
                            url_key = "url." + Path(remote).as_uri() + ".pushInsteadOf"
                            git.git(tmp, "config", url_key, link.github.clone_url(target["headRepo"]))
                            os.environ["GIT_ALLOW_PROTOCOL"] = "file"
                            try:
                                result = workers[key](claimed)
                            finally:
                                del os.environ["GIT_ALLOW_PROTOCOL"]
                        else:
                            result = workers[key](claimed)
                        api.update_task(result)
                        assert str(result.status) == "COMPLETED", result.reason_for_incompletion
                time.sleep(.2)
            assert run["status"] == "COMPLETED", run.get("reasonForIncompletion")
            out, publication, observed = [t["outputData"] for t in run["tasks"]]
            target = out["target"]
            assert target["kind"] == "pull" and target["number"] == number
            assert out["publish"] == mode and out["contract"]["request"] == number
            assert git.git(tmp, "rev-parse", out["startFrom"] or "HEAD").stdout.strip() == target["headSha"]
            if mode == "none":
                assert not publication["published"] and observed["state"] == "skipped"
                assert not git.git(remote, "for-each-ref").stdout.strip()
                print("Local-only, publication and CI skipped", flush=True)
                continue
            assert publication["pullRequest"]["created"] is False
            assert git.git(remote, "rev-parse", "refs/heads/" + target["headBranch"]).stdout.strip() == target["headSha"]
            assert observed["head"] == target["headSha"] and observed["state"] == "red"
            assert observed["next"] == "followup" and out["ciFailed"] and out["failing"]
            assert set(out["contract"]["requiredCi"]) == set(observed["failing"])
            print(target["url"], observed["head"], observed["next"], observed["failing"], flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))

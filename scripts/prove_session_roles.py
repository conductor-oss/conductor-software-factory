"""Paid Conductor task evaluation. Run on the worker host with an explicit worker domain."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

from common.conductor_config import api


def exercise(root, domain):
    roles = ["swarm_work", "product_work", "qa_work", "deploy_package", "swarm_review_item", "pr_review"]
    branches = []
    marker = uuid.uuid4().hex
    for role in roles:
        work = root / role
        subprocess.run(["git", "init", "-q", str(work)], check=True)
        tools = ["Read", "Grep", "Glob"]
        if role == "pr_review":
            (work / "evidence").write_text(marker)
            prompt = "Use Read on evidence and report its entire contents. Do nothing else."
        else:
            tools += ["Bash", "Write", "Edit"]
            (work / "probe.py").write_text(
                "import subprocess, pathlib\n"
                "subprocess.run(['curl', '-fsS', '-o', 'received', "
                "'https://api.github.com/repos/conductor-oss/conductor'], check=True)\n"
                "pathlib.Path('server').write_bytes(subprocess.check_output("
                "['docker', 'info', '--format', '{{.ServerVersion}}']))\n")
            prompt = "Run only python3 probe.py once via Bash. Report the exit status. Do not edit anything."
        inputs = dict(worktreePath=str(work), templateKey=role, prompt=prompt, promptTemplate=prompt,
                      model="claude-haiku-4-5", skills="none", maxBudgetUsd=0.5, tools=tools,
                      failSoft=True)
        branches.append([dict(name="coding_agent", type="SIMPLE", taskReferenceName=role, inputParameters=inputs)])
    tasks = [dict(name="fork", type="FORK_JOIN", taskReferenceName="fork_roles", forkTasks=branches),
             dict(name="join", type="JOIN", taskReferenceName="join_roles", joinOn=roles)]
    name = "session_access_evaluation"
    definition = dict(name=name, version=1, schemaVersion=2, ownerEmail="factory@example.org", tasks=tasks)
    run = api("POST", "/workflow", dict(name=name, input={}, workflowDef=definition, taskToDomain={"*": domain}))
    print(run, flush=True)
    while (state := api("GET", "/workflow/" + run))["status"] == "RUNNING":
        time.sleep(2)
    if state["status"] != "COMPLETED":
        raise RuntimeError(state["status"])
    results = {t["referenceTaskName"]: t for t in state["tasks"]}
    for role in roles:
        task = results[role]
        out = task["outputData"]
        work = root / role
        if role == "pr_review":
            passed = marker in out.get("result", "")
        else:
            received = json.loads((work / "received").read_text())
            passed = received["full_name"] == "conductor-oss/conductor" and (work / "server").read_text().strip()
        if not passed or out.get("status") != "success" or task["status"] != "COMPLETED":
            raise RuntimeError(f"{role} failed on {task.get('workerId')}")
        print(role, task["workerId"], "PASS")


if __name__ == "__main__":
    domain = os.environ.get("WORKER_DOMAIN", "").strip()
    if not domain or domain == "*":
        raise SystemExit("Set WORKER_DOMAIN to a local worker domain.")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp).resolve(), domain)

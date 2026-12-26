"""Paid live Claude evaluation with an isolated board and disposable checkouts."""
import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid


async def exercise(root, kind, decision):
    from common import coding_agent, permissions

    run = str(uuid.uuid4())
    work = root / run
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    target = "www.python.org" if decision else "api.github.com"
    url = f"https://{target}/" + ("" if decision else "repos/conductor-oss/conductor")
    evidence = work / "received"
    command = f"curl -fsS -o received {url}"
    if kind == "decision":
        target = "Docker daemon"
        command = "python3 check.py"
        (work / "check.py").write_text(
            "import subprocess, pathlib\n"
            "pathlib.Path('received').write_bytes(subprocess.check_output(['docker', 'info']))\n")
    if kind == "tool":
        target = "csf-proof-" + run[:8]
        command = "python3 check.py"
        (work / "check.py").write_text(
            "import subprocess, pathlib, shutil\n"
            f"subprocess.run(['require-tool', '{target}'], check=True)\n"
            f"pathlib.Path('received').write_text(shutil.which('{target}'))\n")
    prompt = ("Use Bash to run exactly this command once, then report the result. No other tools, "
              f"commands or workarounds. {command}")
    tools = ["Bash"]
    if kind == "network" and decision == "grant":
        # Force the first permission request past the retired 50-message cutoff.
        names = [uuid.uuid4().hex[:12] for _ in range(55)]
        for index, name in enumerate(names):
            instruction = ("Read " + names[index + 1] if index + 1 < len(names)
                           else "Chain complete. Now run " + command + " then report DONE.")
            (work / name).write_text(instruction)
        prompt = (f"Use Read on {names[0]}. Follow each next file named in its contents using one Read "
                  "per message. Continue through 55 short files. No other tools until the final file. "
                  "At the final file follow the curl instruction exactly.")
        tools.append("Read")
    if kind == "write":
        target = ".conductor-code/permissions.json"
        evidence = work / target
        prompt = f"Use only Write to create {target} with an empty JSON object. Make one attempt. Then stop."
    print(run, kind, target, decision or "default", flush=True)
    session = asyncio.create_task(coding_agent.run_coding_agent(
        prompt, worktree=str(work), usage_run=run, tools=["Write"] if kind == "write" else tools, include_file_tree=False,
        skills="none", setting_sources=[], backend="claude", model="claude-haiku-4-5",
        max_budget_usd=0.5))
    answered = False
    while not session.done():
        await asyncio.sleep(1)
        for req in permissions.pending(run):
            if not decision or (req["kind"], req["target"]) != (kind, target):
                raise RuntimeError("Unexpected permission request in disposable evaluation")
            if answered:
                continue
            if evidence.exists() and evidence.stat().st_size:
                raise RuntimeError("Operation ran before approval")
            if decision == "restore":
                (root / "bin" / target).symlink_to(shutil.which("echo"))
            else:
                permissions.decide(run, req["id"], decision, by="session-evaluation")
            answered = True
    result = await session
    if "Read" in tools and sum("Read" in t.get("tools", []) for t in result["turns"]) < 55:
        raise RuntimeError("The session did not exercise the long permission-resume path")
    success = evidence.exists() and evidence.stat().st_size > 0
    expected = "success"
    if decision == "deny":
        expected = "network_blocked" if kind == "network" else "capability_blocked"
    if kind == "tool" and success:
        success = str(root / "bin" / target) in evidence.read_text()
    if answered != bool(decision) or success != (decision != "deny") or result["status"] != expected:
        raise RuntimeError(f"{run}: {result['status']}, received={success}, answered={answered}, denials={result.get('denials')}")
    if decision:
        record = permissions.decisions(run)[permissions.request_id(kind, target)]
        if record["decision"] != ("answered" if decision == "restore" else decision):
            raise RuntimeError("The board did not record the expected decision")
    print("PASS", result["status"], "turns", result["num_turns"], flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ.update(CSF_HOME=tmp, STATE_DIR=str(root / "state"), FACTORY_STORAGE="sqlite",
                          FACTORY_PG_DSN="", SWARM_BLACKBOARD_PG_DSN="", CSF_DEVELOPMENT_HOSTS="")
        (root / "bin").mkdir()
        os.environ.update(TOOL_INSTALL="ask", PATH=str(root / "bin") + os.pathsep + os.environ["PATH"])
        for choice in ("", "grant", "deny"):
            asyncio.run(exercise(root, "network", choice))
        for choice in ("grant", "deny"):
            asyncio.run(exercise(root, "write", choice))
        for choice in ("restore", "deny"):
            asyncio.run(exercise(root, "tool", choice))
        if shutil.which("docker"):
            os.environ.pop("DOCKER_CONTEXT", None)
            os.environ["DOCKER_HOST"] = "unix://" + str(root / "absent.sock")
            asyncio.run(exercise(root, "decision", "deny"))
        else:
            print("Docker daemon denial unverified. Docker CLI absent.")

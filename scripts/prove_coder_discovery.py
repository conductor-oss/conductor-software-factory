"""Exercise the shipped SQLite integrations through live Conductor workstream checks."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

from prove_coder_parallel import execute, git, worker_domain
from common import app_templates, check_execution, coding_agent, sandbox_doctor


def prove_discovery_grant(root, domain):
    """Exercise the grant, filtered checkout and commit of an already running revision."""
    from common import permissions
    from swarm import coder
    run_id = str(uuid.uuid4())
    work = str(root)
    target = "src/domain/notes.test.ts"
    check = dict(id="notes", level="unit", file=target, command="npx --no-install vitest run " + target)
    item = dict(id="notes", kind="code", title="Notes", brief="Notes", checks=["notes"],
                owns=[target], dependsOn=[])
    config = root / "vitest.config.ts"
    config.write_text('export default {test: {include: ["test/**/*.test.ts"]}}\n')
    (root / ".cc/checks.json").write_text(json.dumps([check]))
    git.git(work, "add", "vitest.config.ts", ".cc/checks.json")
    git.git(work, "-c", "user.name=Evaluation", "-c", "user.email=evaluation@example.org",
            "commit", "-qm", "Pre-existing discovery rules")

    def live(name, task, inputs):
        step = dict(type="SIMPLE", name=task, taskReferenceName="step", inputParameters=inputs)
        wf = execute(dict(name=name, version=1, schemaVersion=2, tasks=[step]), {}, domain)
        return wf["tasks"][0]["outputData"]

    draft = dict(items=[item], checks=[check], contract="Exercise the registered test")
    route = live("csf_discovery_plan", "swarm_coder_sections", dict(
        workdir=work, runId=run_id, draft=draft, description=draft["contract"], modelResolution={}, specs="none"))
    assert route["jobs"] == {"correct_graph": "graph"}
    # Existing graphs have already passed planning. Reproduce that input.
    compiled = live("csf_discovery_bound", "swarm_coder_graph", dict(
        workdir=work, runId=run_id, round=1, plan=draft, review={"promptContext": {}}))
    payload = compiled["dynamicTasksInput"]["graph"]["check_0_1"]
    result = live("csf_discovery_failed", "check_run", payload)
    assert not result["passed"] and "No test files found" in result["results"][0]["output"]
    assert not coder.granted_files(work, run_id, "notes")
    permissions.submit(run_id, 1, [dict(kind="write", target=path, why="Discovery configuration")
                       for path in ("vite.config.ts", "vitest.config.ts")], workdir=work,
                       repo_key="", by="implementer:notes")
    assert coder.granted_files(work, run_id, "notes") == {"vitest.config.ts"}
    assert not coder.granted_files(work, run_id, "other")
    config.write_text('export default {test: {include: ["test/**/*.test.ts", "src/**/*.test.ts"]}}\n')
    result = live("csf_discovery_repaired", "check_run", payload)
    assert result["passed"] and "vitest.config.ts" in result["results"][0]["inputPaths"]
    assert git.git(work, "show", result["results"][0]["ranOn"] + ":vitest.config.ts").stdout == config.read_text()


def probe_worktree(folder, project):
    """Exercise npm in a real write sandbox with the same path shape as 182286dc."""
    if not sandbox_doctor.codex_bin():
        print("Codex sandbox unverified on this machine")
        return
    path = Path(folder, ".cc-worktrees", "swarm-" + str(uuid.uuid4()))
    path.mkdir(parents=True)
    for name in (".npmrc", "package.json", "package-lock.json"):
        if (project / name).is_file():
            shutil.copyfile(project / name, path / name)
    lock = (path / "package-lock.json").read_bytes()
    env = check_execution.inherited_environment(coding_agent._tool_cache_env(str(path), sandbox=True))
    result = sandbox_doctor.examine(str(path), ["web", "node"], env)
    assert result["ok"] and len(result["checked"]) == 1, result
    assert lock == (path / "package-lock.json").read_bytes() and not (path / "node_modules").exists()
    print("Codex workspace npm probe passed once without changing the project")


def run():
    domain = worker_domain.local()
    assert domain
    branches = []
    with tempfile.TemporaryDirectory(prefix="csf-discovery-") as folder:
        for config in sorted(Path(app_templates.BUNDLED).glob("*/scaffold/vitest.db.config.ts")):
            name = config.parent.parent.name
            path = shutil.copytree(config.parent, Path(folder, name))
            work = str(path)
            # Warm npm's package cache, then leave a cold project like
            # 62106132. No parent node_modules can satisfy a missing import.
            package = json.loads((path / "package.json").read_text())
            deps = {**package["dependencies"], **package["devDependencies"]}
            package["dependencies"] = {k: deps[k] for k in ("vitest", "pg")}
            package.pop("devDependencies", None)
            package["scripts"]["preinstall"] = "exit 1"
            with tempfile.TemporaryDirectory() as staging:
                Path(staging, "package.json").write_text(json.dumps(package))
                subprocess.run(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--prefer-offline"],
                               cwd=staging, check=True)
                for file in ("package.json", "package-lock.json"):
                    shutil.copyfile(Path(staging, file), path / file)
            test, = path.rglob("*.db.test.ts")
            relative = test.relative_to(path)
            check = dict(id="store", level="integration", file=str(relative),
                         command="npx --no-install vitest run " + str(relative.parent))
            (path / ".cc").mkdir(exist_ok=True)
            (path / ".cc/checks.json").write_text(json.dumps([check]))
            git.git(work, "init", "-q")
            git.git(work, "add", ".")
            git.git(work, "-c", "user.name=Evaluation", "-c", "user.email=evaluation@example.org",
                    "commit", "-qm", "Unbound store command")
            item = dict(id="store", checks=["store"], owns=[str(relative)], workstreamChecks=True)
            group = dict(workstream=item, run=str(uuid.uuid4()), checks=[dict(check, n=1)],
                         baseTree=git.working_tree(work), inputPaths=item["owns"])
            if not branches:
                probe_worktree(folder, path)
                # In 230e38bb a different owner changed npm scripts while
                # this owner's check still needed the original manifest.
                package["scripts"]["other-owner"] = "exit 1"
                (path / "package.json").write_text(json.dumps(package))
                (path / "node_modules").mkdir()
            branches.append([dict(name="check_run", type="SIMPLE", taskReferenceName=name.replace("-", "_"),
                                  inputParameters=dict(workdir=work, measurement="discovery", group=group))])
        assert len(branches) >= 3
        refs = [branch[0]["taskReferenceName"] for branch in branches]
        tasks = [dict(type="FORK_JOIN", name="stores", taskReferenceName="stores", forkTasks=branches),
                 dict(type="JOIN", name="all_stores", taskReferenceName="all_stores", joinOn=refs)]
        workflow = execute(dict(name="csf_store_discovery", version=1, schemaVersion=2, tasks=tasks), {}, domain)
        checked = []
        for task in workflow["tasks"]:
            if task["taskType"] != "check_run":
                continue
            row, = task["outputData"]["results"]
            print(task["referenceTaskName"], row["command"], row["exitCode"], flush=True)
            assert row["command"].endswith("--config vitest.db.config.ts")
            assert task["outputData"]["passed"] and re.search(r"Test Files\s+1 passed", row["output"]), row["output"][-900:]
            checked.append(task["referenceTaskName"])
        assert sorted(checked) == sorted(refs)
        for branch in branches:
            work = Path(branch[0]["inputParameters"]["workdir"])
            assert not list((work / "node_modules").glob("*"))
            assert len(list((work / ".git/csf-prepared-v1").glob(".npm-*/.package-lock.json"))) == 1

        # The install index survived a missing executable in 9962c965. Keep
        # that damaged cache intact while a fresh check restores its runner.
        first = branches[0][0]["inputParameters"]
        broken = Path(first["workdir"])
        runner, = (broken / ".git/csf-prepared-v1").glob(".npm-*/.bin/vitest")
        runner.unlink()
        first["group"]["run"] = str(uuid.uuid4())
        retry = execute(dict(name="csf_missing_runner", version=1, schemaVersion=2,
                             tasks=branches[0]), {}, domain)
        out = retry["tasks"][0]["outputData"]
        assert out["passed"] and re.search(r"Test Files\s+1 passed", out["results"][0]["output"])
        assert not runner.exists() and not list((broken / "node_modules").iterdir())
        print("Missing Vitest restored in a private checkout with the shared cache untouched")
        prove_discovery_grant(Path(folder, "webapp-nextjs"), domain)


if __name__ == "__main__":
    run()

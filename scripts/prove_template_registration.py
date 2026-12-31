"""Register disposable copies of shipped app task definitions on the local Conductor server."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlparse
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workers"))

from common.conductor_config import api, session


def prove_registrars(connection, prefix):
    """Run the scaffold CLIs after the last definition disappears, then with real metadata."""
    templates = ROOT / "app-templates"
    env = dict(PATH=os.environ["PATH"], HOME=os.environ["HOME"], CONDUCTOR_SERVER_URL=connection[0])
    with tempfile.TemporaryDirectory(prefix="csf-registrars-") as tmp:
        base = Path(tmp)
        # Only the CLI dependencies are needed, using the template versions.
        names = {"tsx", "class-transformer", "class-validator", "reflect-metadata", "rxjs",
                 "@nestjs/common", "pino", "@io-orkes/conductor-javascript"}
        deps = {}
        for name in ("api-rest-nestjs", "api-rest-fastify", "webapp-nextjs"):
            package = json.loads((templates / name / "scaffold/package.json").read_text())
            for key in ("dependencies", "devDependencies"):
                deps.update({k: v for k, v in package[key].items() if k in names})
        (base / "package.json").write_text(json.dumps({"private": True, "dependencies": deps}))
        subprocess.run(["npm", "install", "--prefer-offline", "--ignore-scripts", "--no-audit", "--no-fund"],
                       check=True, cwd=base, env=env)
        for n, script in enumerate(sorted(templates.glob("*/scaffold/**/register*"))):
            if script.suffix not in (".ts", ".sh", ".py"):
                continue
            name = script.relative_to(templates).parts[0]
            src = templates / name / "scaffold"
            app = shutil.copytree(src, base / name)
            cwd = app / script.parents[3].relative_to(src) if script.name == "register.py" else app
            definitions = cwd / "workflows"
            shutil.rmtree(definitions)
            definitions.mkdir()
            settings = env.copy()
            if script.name == "register_workflows.py":
                cmd = ["uv", "run", "--no-dev", "python", "manage.py", "register_workflows"]
            elif script.suffix == ".py":
                settings["PYTHONPATH"] = str(app / script.parents[2].relative_to(src))
                cmd = [sys.executable, "-c", "from app.workflow.register import main; main()"]
            else:
                cmd = ["sh" if script.suffix == ".sh" else base / "node_modules/.bin/tsx", script.relative_to(src)]
            subprocess.run(cmd, check=True, cwd=cwd, env=settings, stdout=subprocess.DEVNULL)
            # A directory that exists as a regular file must fail loudly.
            (definitions / "tasks").touch()
            invalid = subprocess.run(cmd, cwd=cwd, env=settings, capture_output=True)
            assert invalid.returncode, name
            (definitions / "tasks").unlink()
            task = prefix + "task_" + str(n)
            flow = prefix + "flow_" + str(n)
            (definitions / "tasks").mkdir()
            (definitions / "tasks/task.json").write_text(json.dumps(dict(name=task, retryCount=0)))
            definition = dict(name=flow, version=1, schemaVersion=2,
                              tasks=[dict(name=task, taskReferenceName="step", type="SIMPLE")])
            (definitions / "flow.json").write_text(json.dumps(definition))
            subprocess.run(cmd, check=True, cwd=cwd, env=settings, stdout=subprocess.DEVNULL)
            assert api("GET", "/metadata/taskdefs/" + task, session_=connection)["name"] == task
            registered = api("GET", "/metadata/workflow/" + flow + "?version=1", session_=connection)
            assert registered["tasks"][0]["name"] == task
            print(name, "empty, malformed and populated registration passed", flush=True)


def main():
    connection = session()
    if urlparse(connection[0]).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Use a local Conductor server")
    prefix = "csf_template_" + uuid4().hex[:12] + "_"
    paths = sorted((ROOT / "app-templates").glob("*/scaffold/**/workflows/tasks/*.json"))
    assert paths
    batch = []
    for n, path in enumerate(paths):
        task = json.loads(path.read_text())
        assert task.get("responseTimeoutSeconds") != 0, path
        batch.append({**task, "name": prefix + str(n)})
    try:
        api("POST", "/metadata/taskdefs", batch, session_=connection)
        for path, task in zip(paths, batch):
            stored = api("GET", "/metadata/taskdefs/" + task["name"], session_=connection)
            assert stored["responseTimeoutSeconds"] > 0, path
            for key in ("timeoutSeconds", "retryCount", "timeoutPolicy", "responseTimeoutSeconds"):
                if key in task:
                    assert stored[key] == task[key], (path, key)
        print(f"{len(paths)} definitions registered from {len({p.relative_to(ROOT).parts[1] for p in paths})} templates")
        prove_registrars(connection, prefix)
    finally:
        for stored in api("GET", "/metadata/workflow", session_=connection):
            if stored["name"].startswith(prefix):
                api("DELETE", "/metadata/workflow/" + stored["name"] + "/1", session_=connection)
        for stored in api("GET", "/metadata/taskdefs", session_=connection):
            if stored["name"].startswith(prefix):
                api("DELETE", "/metadata/taskdefs/" + stored["name"], session_=connection)


if __name__ == "__main__":
    main()

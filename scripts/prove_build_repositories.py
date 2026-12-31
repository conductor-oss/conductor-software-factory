"""Exercise actual dependency resolvers in isolated Conductor checks on the existing fleet."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import uuid

import subprocess
import sys


def exercise(root, domain):
    from prove_workstream_recovery import api, coder, finish, git, start

    assert api("GET", "/metadata/taskdefs/check_run")["name"] == "check_run"
    gradle = shutil.which("gradle") or str(
        next(Path.home().glob(".gradle/wrapper/dists/gradle-9*/*/gradle-*/bin/gradle"))
    )
    cases = {
        "gradle": (
            {
                "settings.gradle": "rootProject.name='probe'",
                "build.gradle": """repositories { mavenCentral() }
configurations { probe }
dependencies { probe 'org.slf4j:slf4j-api:2.0.16' }
tasks.register('resolveProbe') { doLast { assert configurations.probe.singleFile.length() > 0 } }""",
            },
            [
                gradle,
                "--no-daemon",
                "--gradle-user-home",
                ".probe",
                "-q",
                "resolveProbe",
            ],
            "*slf4j-api-*.jar",
        ),
        "maven": (
            {
                "pom.xml": "<project><modelVersion>4.0.0</modelVersion><groupId>example</groupId><artifactId>probe</artifactId><version>1</version></project>"
            },
            [
                "mvn",
                "-B",
                "-ntp",
                "-Dmaven.repo.local=.probe",
                "org.apache.maven.plugins:maven-clean-plugin:3.4.0:clean",
            ],
            "maven-clean-plugin-*.jar",
        ),
        "go": (
            {"go.mod": "module example.org/probe\ngo 1.22\n"},
            ["go", "mod", "download", "github.com/google/uuid@v1.6.0"],
            "v1.6.0.zip",
        ),
        "rust": (
            {
                "Cargo.toml": '[package]\nname="probe"\nversion="0.1.0"\nedition="2021"\n[dependencies]\nitoa="=1.0.15"\n',
                "src/lib.rs": "",
            },
            ["cargo", "fetch"],
            "itoa-*.crate",
        ),
        "ruby": (
            {"Gemfile": "source 'https://rubygems.org'"},
            [
                "gem",
                "fetch",
                "rake",
                "-v",
                "13.2.1",
                "--clear-sources",
                "--source",
                "https://rubygems.org",
            ],
            "rake-*.gem",
        ),
        "python": (
            {"requirements.txt": "idna==3.10"},
            [
                "pip3",
                "download",
                "--no-cache-dir",
                "--no-deps",
                "-d",
                ".probe",
                "idna==3.10",
            ],
            "idna-*.whl",
        ),
        "node": (
            {
                "package.json": '{"private":true,"scripts":{"test":"node entry.cjs"},"dependencies":{"uuid":"9.0.1"}}',
                "entry.cjs": "require('uuid').v4()",
            },
            ["npm", "test"],
            "",
        ),
    }
    forks = []
    for name, (files, argv, artifact) in cases.items():
        work = root / name
        (work / ".cc").mkdir(parents=True)
        for file, body in files.items():
            (work / file).parent.mkdir(parents=True, exist_ok=True)
            (work / file).write_text(body)
        (work / "proof.py").write_text(f"""import os,subprocess,pathlib
p=pathlib.Path('.probe').resolve()
assert not p.exists()
os.environ.update(GOMODCACHE=str(p),CARGO_HOME=str(p),GEM_SPEC_CACHE=str(p))
subprocess.run({argv!r},check=True)
assert any(x.stat().st_size for x in pathlib.Path('.').rglob({artifact!r}))
""")
        check = dict(
            id=name,
            file="entry.cjs" if name == "node" else "proof.py",
            command="npm test" if name == "node" else "python3 proof.py",
            level="unit",
        )
        (work / ".cc/checks.json").write_text(json.dumps([check]))
        work = str(work)
        for command in (
            ["init", "-q"],
            ["config", "user.name", "Evaluation"],
            ["config", "user.email", "evaluation@example.org"],
            ["add", "."],
            ["commit", "-qm", "Evaluation"],
        ):
            git.git(work, *command)
        item = dict(
            id=name,
            title=name,
            checks=[name],
            attempt=1,
            kind="build",
            owns=list(files) + ["proof.py"],
            workstreamChecks=True,
            coderSinglePass=True,
            ownerTests=True,
        )
        group = dict(
            run=str(uuid.uuid4()),
            workstream=item,
            checks=[dict(check, n=1)],
            baseTree=git.working_tree(work),
            inputPaths=item["owns"],
        )
        forks.append(
            [
                coder._simple(
                    "check_run",
                    name,
                    dict(workdir=work, measurement="select", group=group),
                )
            ]
        )
    steps = [
        dict(
            name="downloads",
            type="FORK_JOIN",
            taskReferenceName="downloads",
            forkTasks=forks,
        ),
        dict(name="join", type="JOIN", taskReferenceName="join", joinOn=list(cases)),
    ]
    run = finish(
        start(
            dict(name="csf_repository_access", version=1, schemaVersion=2, tasks=steps),
            {},
            domain,
        )
    )
    for t in run["tasks"]:
        if t["taskType"] == "check_run":
            out = t["outputData"]
            print(
                t["referenceTaskName"],
                out.get("passed"),
                "" if out.get("passed") else str(out)[:700],
            )
    assert all(
        t["outputData"].get("passed")
        for t in run["tasks"]
        if t["taskType"] == "check_run"
    )


def permissions_probe():
    """Run in a separate interpreter so no operator permissions can be updated."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ.update(
            CSF_HOME=str(root),
            STATE_DIR=str(root / "state"),
            SWARM_BLACKBOARD_DIR=str(root / "board"),
            FACTORY_STORAGE="sqlite",
            FACTORY_PG_DSN="",
            SWARM_BLACKBOARD_PG_DSN="",
            CSF_DEVELOPMENT_HOSTS="",
            SWARM_BLACKBOARD_S3_BUCKET="",
        )
        from common import capabilities as c, permissions as p
        from swarm import coder

        work = root / "app"
        work.mkdir()
        (work / "package.json").write_text(
            json.dumps({"private": True, "dependencies": {"uuid": "9.0.1"}})
        )
        for tool, host in [
            ("gradle", "plugins.gradle.org"),
            ("mvn", "repo.maven.apache.org"),
            ("go", "proxy.golang.org"),
            ("cargo", "index.crates.io"),
            ("gem", "rubygems.org"),
            ("pip", "pypi.org"),
            ("npm", "registry.npmjs.org"),
        ]:
            p.set_rule("network", host, "ask", by="evaluation")
            for choice in ("deny", "grant"):
                run = str(uuid.uuid4())

                def restore():
                    if tool == "npm":
                        return coder._workspace_packages(work, {}, run)
                    return c.require_repositories(
                        run, str(work), commands=[tool + " install"]
                    )

                for _ in range(2):
                    try:
                        restore()
                    except c.RepositoryPermission as e:
                        assert e.pending and e.host == host, str(e)
                    else:
                        raise AssertionError(host)
                (req,) = p.pending(run)
                assert req["target"] == host and not (work / "node_modules").exists()
                p.decide(run, req["id"], choice, by="evaluation")
                try:
                    restore()
                except c.RepositoryPermission as e:
                    assert not e.pending and choice == "deny"
                else:
                    assert choice == "grant"
                assert not p.pending(run)
            print(tool, "one request, deny and grant passed")
            p.set_rule("network", host, "grant", by="evaluation")
        assert (work / "node_modules/uuid/package.json").is_file()
        print("cold npm uuid installed after grant")


if __name__ == "__main__":
    if sys.argv[1:] == ["--permissions"]:
        permissions_probe()
        sys.exit(0)
    subprocess.run([sys.executable, __file__, "--permissions"], check=True)
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp).resolve(), os.environ["WORKER_DOMAIN"])

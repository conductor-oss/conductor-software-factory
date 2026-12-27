"""Exercise real require-tool clients, durable boards and worker process loss with an isolated installer."""
import argparse
import concurrent.futures
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))


@contextmanager
def storage(postgres):
    if not postgres:
        os.environ.update(FACTORY_STORAGE="sqlite", FACTORY_PG_DSN="", SWARM_BLACKBOARD_PG_DSN="")
        yield
        return
    import psycopg
    from psycopg import sql
    name = "factory_tools_" + uuid.uuid4().hex
    with psycopg.connect("postgresql://127.0.0.1/postgres", autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            dsn = "postgresql://127.0.0.1/" + name
            os.environ.update(FACTORY_STORAGE="postgres", FACTORY_PG_DSN=dsn, SWARM_BLACKBOARD_PG_DSN=dsn)
            yield
        finally:
            db.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def isolate(root):
    os.environ.update(CSF_HOME=str(root), STATE_DIR=str(root / "state"), TOOL_INSTALL="ask",
                      CONDUCTOR_PATH_PREPEND=str(root), PATH=str(root) + os.pathsep + os.environ["PATH"])
    # Only this installer may run. Never accept the suggested package from an error.
    brew = root / "brew"
    brew.write_text("""#!/bin/sh
set -eu
echo "$@" >> "$CSF_HOME/log"
case "$2" in
  csf-fail-*) echo "Did you mean another-package?" >&2; exit 1 ;;
  csf-empty-*) exit 0 ;;
  csf-interrupt-*) if mkdir "$CSF_HOME/first" 2>/dev/null; then [ "$PPID" = "$PROOF_CHILD" ] && kill -KILL "$PROOF_CHILD"; exit 1; fi ;;
  csf-ok-*) ;;
  *) exit 2 ;;
esac
ln -s /bin/echo "$CSF_HOME/$2"
""")
    brew.chmod(0o700)
    from common import tools
    if tools.install_command("csf-ok-probe") != [str(brew), "install", "csf-ok-probe"]:
        raise RuntimeError("Installer isolation failed")


def exercise(root):
    from common import blackboard as bb, capabilities, docker_relay, permissions as p, tools
    run = str(uuid.uuid4())
    marker = uuid.uuid4().hex
    work = root / "work"
    work.mkdir()
    docker_relay.install(str(work))
    print(os.environ["FACTORY_STORAGE"], run, flush=True)
    readiness = capabilities.Readiness(run, str(work), marker)

    def request(case, decision="grant"):
        name = f"csf-{case}-{marker[:8]}"
        req = dict(kind="tool", target=name, why="Executable missing on the worker PATH.")
        rid = p.request_id("tool", name)
        p.submit(run, 1, [req], workdir=str(work), repo_key=marker, by="evaluation")
        if decision:
            p.decide(run, rid, decision, by="evaluation")
        return name, rid

    def invoke(name):
        env = dict(os.environ, DOCKER_BY_HARNESS="1", CONDUCTOR_LAUNCH_ID=marker)
        with subprocess.Popen([work / ".cc-cache/bin/require-tool", name], cwd=work, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as client:
            while client.poll() is None:
                docker_relay.serve(str(work), readiness)
                time.sleep(.03)
            return client.returncode

    def install(rid):
        return subprocess.run([sys.executable, __file__, "--resume", run, rid]).returncode

    def attempts(tool):
        return (root / "log").read_text().splitlines().count("install " + tool)

    for wrapper in tools.SESSION_COMMANDS:
        assert invoke(wrapper) == 0 and tools.install_command(wrapper) is None
    assert not p.requests(run) and not (root / "log").exists()
    good, grant = request("ok")
    bad, failure = request("fail")
    denied, _ = request("deny", "deny")
    bb.post_fact(run, "evaluation", p.INSTALL_KIND,
                 dict(id=grant, tool=good, installed=False, detail="previous provider failed"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        assert not any(pool.map(install, [grant] * 8))
    assert attempts(good) == 1 and attempts(bad) == 0
    assert invoke(good) == 0 and subprocess.check_output([good, "proof"]).strip() == b"proof"
    (root / good).unlink()
    assert invoke(good) == 0 and attempts(good) == 2
    interrupted, rid = request("interrupt")
    assert install(rid) == -9 and not tools.on_path(interrupted)
    assert install(rid) == 0 and invoke(interrupted) == 0 and attempts(interrupted) == 2
    print("PASS concurrent grants, stale records, disappearance, killed installer owner and restart", flush=True)
    # A restart after the installer changed the filesystem but before the
    # result was recorded must not install a second time.
    restored, rid = request("ok-restored")
    (root / restored).symlink_to("/bin/echo")
    assert install(rid) == 0 and invoke(restored) == 0 and attempts(restored) == 0
    empty, _ = request("empty")
    assert invoke(empty) != 0 and invoke(bad) != 0 and invoke(bad) != 0
    assert attempts(empty) == attempts(bad) == 1 and attempts("another-package") == 0
    assert invoke(good) == 0 and readiness.blocked
    inputs = dict(templateKey="swarm_evaluate", completion=False, reuse=dict(kind="lead-review", checks=[dict(exitCode=1)]))
    for data, expected in [(inputs, "success"), (dict(inputs, completion=True), "capability_blocked"),
                           (dict(inputs, reuse=dict(kind="lead-review", checks=[dict(exitCode=0)])), "capability_blocked"),
                           (dict(inputs, templateKey="qa_plan"), "capability_blocked"), ({}, "capability_blocked")]:
        result = dict(ok=True, structured={"repairs": ["preserve the failing check"]}, status="success")
        readiness.finish(result, data)
        assert result["status"] == expected and result["unavailableTools"] == sorted([bad, empty])
        assert bool(result["structured"]) == (expected == "success")
    for tool in (bad, empty):
        (root / tool).symlink_to("/bin/echo")
    p.install_granted(run, only=failure)
    result = dict(ok=True, status="success")
    readiness.finish(result, {})
    assert not readiness.blocked and result["ok"] and attempts(bad) == 1
    assert invoke(denied) != 0 and attempts(denied) == 0 and invoke(good) == 0
    result = dict(ok=True, structured={"repairs": ["proposal"]}, status="success")
    readiness.finish(result, inputs)
    assert result["status"] == "capability_blocked" and result["structured"] is None
    print("PASS installer exit without binary, failed install, structured review, manual restore, denial", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Recovery evaluations require Python assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres", action="store_true")
    parser.add_argument("--resume", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.resume:
        from common import permissions, tools
        os.environ["PROOF_CHILD"] = str(os.getpid())
        assert tools.install_command("csf-ok-probe")[0] == str(Path(os.environ["CSF_HOME"]) / "brew")
        permissions.install_granted(args.resume[0], only=args.resume[1])
    else:
        with tempfile.TemporaryDirectory() as folder, storage(args.postgres):
            path = Path(folder).resolve()
            isolate(path)
            exercise(path)

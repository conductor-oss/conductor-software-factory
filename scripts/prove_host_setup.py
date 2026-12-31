"""Exercise the host task, durable decisions and re-probes without installing software on the host."""
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))


def exercise(home):
    from common import permissions as p, stacks, tools
    from swarm import approval
    from conductor.client.http.models.task import Task
    worker = home / "worker"
    worker.mkdir()
    # A command can be on PATH and still fail its required probe. The isolated
    # installer first reports success without changing that, then supplies the tool.
    ruby, brew = home / "ruby", home / "brew"
    ruby.write_text("#!/bin/sh\nexit 1\n")
    brew.write_text("""#!/bin/sh
set -eu
test "$*" = "install ruby"
echo "$*" >> "$CSF_HOME/log"
if test -e "$CSF_HOME/ready"; then
    printf '#!/bin/sh\\nexit 0\\n' > "$CSF_HOME/ruby"
fi
""")
    ruby.chmod(0o700)
    brew.chmod(0o700)
    if tools.install_command("ruby") != [str(brew), "install", "ruby"]:
        raise RuntimeError("Refusing to run outside the disposable installer")
    gap = stacks.missing_tools(["ruby"])
    assert gap
    run = str(uuid.uuid4())
    print("Host setup", run, flush=True)
    legacy = dict(kind="decision", target="host setup: " + "; ".join(gap))
    req = p.submit(run, 0, [legacy], workdir=str(worker), repo_key=str(worker))["pending"][0]
    p.decide(run, req["id"], "grant", scope="repository", by="evaluation")
    def execute():
        task = Task(task_id=str(uuid.uuid4()), workflow_instance_id=run, task_type="swarm_host_check",
                    input_data=dict(runId=run, workdir=str(worker), repoPath=str(worker), planStacks=["ruby"]))
        result = approval.swarm_host_check(task)
        assert not result.output_data.get("missing"), result.output_data
        return result.output_data
    import concurrent.futures
    def pending(attempt):
        while True:
            rows = p.pending(run)
            if rows:
                assert len(rows)==1 and rows[0]["kind"]=="host", rows
                if rows[0]["attempt"] == attempt:
                    return rows[0]
            if future.done():
                raise AssertionError(future.result())
            time.sleep(.1)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as actor:
        future = actor.submit(execute)
        one = pending(1)
        assert one["formula"] == "ruby" and not (home/"log").exists()
        p.decide(run, one["id"], "grant", scope="repository", by="evaluation")
        two = pending(2)
        assert "still fails" in two["why"] and two["id"]!=one["id"]
        assert p.decisions(run)[one["id"]]["scope"]=="run"
        (home/"ready").touch()
        p.decide(run, two["id"], "grant", by="evaluation")
        result = future.result()
        assert not p.pending(run) and not stacks.missing_tools(["ruby"])
        assert (home/"log").read_text().splitlines()==["install ruby"]*2
        print("PASS",result,flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ.update(CSF_HOME=str(root), STATE_DIR=str(root/"state"), FACTORY_STORAGE="sqlite",
                          TOOL_INSTALL="ask", CONDUCTOR_SERVER_URL="http://127.0.0.1:1/api",
                          CONDUCTOR_PATH_PREPEND=str(root), PATH=str(root)+os.pathsep+os.environ["PATH"])
        exercise(root)

"""Exercise real adapter processes, persistent replay evidence and fresh project clones."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))

ADAPTER = r"""
import { appendFileSync, existsSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { createInterface } from 'node:readline';
const { EVENTS, CASE } = process.env;
for await (const line of createInterface({ input: process.stdin })) {
  const { op, args } = JSON.parse(line);
  if (op === 'reset') { console.log('{"ok":true}'); continue; }
  const n = args[0];
  appendFileSync(EVENTS, n+'\n');
  if (CASE === 'cancel') { await new Promise(r => setTimeout(r, 30000)); }
  if (CASE === 'compile') {
    appendFileSync(EVENTS+'.build', n+'\n');
    const build = spawnSync('make', ['build'], {encoding:'utf8'});
    writeFileSync(EVENTS+'.stderr', build.stderr);
    console.log(JSON.stringify({ok:false, error:'make build exited '+build.status+': '+build.stderr}));
    continue;
  }
  if (CASE === 'dependency') { console.log(JSON.stringify({ok:false, error:'source tree not found at ./vendor'})); continue; }
  if (CASE === 'invalid') { console.log('{}'); continue; }
  if (CASE === 'missing') { console.log('{"ok":true}'); continue; }
  if (CASE === 'timeout' || (CASE === 'race' && !existsSync(EVENTS+'.retry'))) {
    if (CASE === 'race' && n !== 0) {
      await new Promise(r => setTimeout(r, 30000));
    } else {
      const call = spawnSync(process.execPath, ['-e','setTimeout(()=>{}, 3000)'], { timeout: 100 });
      writeFileSync(EVENTS+'.retry', 'retry');
      console.log(JSON.stringify({ok:false,error:call.error.message}));
      continue;
    }
  }
  console.log(JSON.stringify({ok:true, result: n}));
}
"""


def run(root):
    from common import conformance, git
    from swarm import spec_replay, measure, tasks
    from conductor.client.http.models.task import Task
    project = root / "project"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / "adapter.mjs").write_text(ADAPTER)
    (project / "Makefile").write_text("build:\n\t@sleep 2 && cc -c broken.c -o program.o\n")
    (project / "broken.c").write_text("#error deliberate compilation failure\n")
    suite = project / ".cc/conformance/traces.json"
    suite.parent.mkdir(parents=True)
    suite.write_text(json.dumps(dict(adapter="node adapter.mjs", result="n", traces=[
        dict(steps=[dict(action="Build", args=[n], state={"n": n})]) for n in range(4)])))
    subprocess.run(["git", "add", "."], cwd=project, check=True)
    subprocess.run(["git", "-c", "user.name=Evaluator", "-c", "user.email=eval@example.org",
                    "commit", "-qm", "Replay fixture"], cwd=project, check=True)

    def evaluate(case, *, same_repo=True):
        mid = str(uuid.uuid4())
        work = str(root / mid)
        subprocess.run(["git", "clone", "-q", str(project), work], check=True)
        if not same_repo:
            subprocess.run(["git", "remote", "remove", "origin"], cwd=work, check=True)
        path = root / ("events-" + mid)
        env = dict(EVENTS=str(path), CASE="timeout" if case == "compile" else case)
        prep = spec_replay.prepare(work, mid, [], dict(tree="snapshot", replay="replay",
                                                       commit=git.head(work), graph={"replay": "source"}))
        plan = prep["plan"]
        joined = {}
        children = {ref: subprocess.Popen([sys.executable, __file__, json.dumps(item), json.dumps(env)],
                                           stdout=subprocess.PIPE, text=True)
                    for ref, item in prep["inputs"].items()}
        for ref, child in children.items():
            data, _ = child.communicate()
            assert child.returncode == 0, ref
            joined[ref] = json.loads(data.splitlines()[-1])
        env["CASE"] = case
        measure.write_state(work, mid, dict(tree="snapshot", env=env))

        def execute(name, **inputs):
            task = Task(task_type="check_run", workflow_instance_id=mid, output_data={},
                        input_data=dict(group=dict(spec=True, phase=name), workdir=work,
                                        measurement=mid, plan=plan, joined=joined, **inputs))
            output = measure.check_run(task)
            assert output.status == "COMPLETED", output.reason_for_incompletion
            return output.output_data

        if case == "compile":
            # A redelivery during the first compiler invocation must see its
            # checkpoint before deciding whether any work remains.
            from concurrent.futures import ThreadPoolExecutor
            from threading import Barrier
            ready = Barrier(2)

            def redelivery(_):
                ready.wait()
                return execute("recover")

            with ThreadPoolExecutor(2) as duplicate:
                recovery, other = duplicate.map(redelivery, range(2))
            assert other["attempted"] and recovery["attempted"]
        else:
            recovery = execute("recover")
        final = execute("verdict", results=[], recovery=recovery)
        output = tasks.measured_output(final["results"], tree="snapshot", commit="")
        assert final["passed"] == output["allGreen"]
        row = final["results"][0]
        calls = path.read_text().splitlines()
        print(mid, case, plan["width"], len(calls), row["output"][:220], flush=True)
        if case in ("race", "clean"):
            assert final["passed"] and sorted(set(calls)) == list("0123")
            assert bool(recovery["attempted"]) == (case == "race")
            if case == "race":
                assert plan["width"] > 1 and row["intermittent"] and row["firstFailure"]
                assert calls.count("0") == 2
                assert any("replay interrupted" in str(x) or x["checked"] == 0 for x in joined.values())
                again = spec_replay.recover(work, mid, plan, joined, env, lambda: "", None)
                assert not again["checked"] and path.read_text().splitlines() == calls
            else:
                assert len(calls) == 4 and (plan["width"] == 1) == same_repo
        else:
            assert not final["passed"] and "0 diverged" in row["output"]
            if case == "compile":
                assert recovery["attempted"] and row["outcome"] == "UNRESOLVED", row
                assert "deliberate compilation failure" in Path(str(path)+".stderr").read_text()
                assert "make build exited 2" in row["output"]
                # Redelivering recover must consume the recorded refusal to execute.
                execute("recover")
                assert len(Path(str(path)+".build").read_text().splitlines()) == 1
            elif case == "cancel":
                assert not recovery["attempted"] and row["unmeasured"]
            else:
                assert row["outcome"] == ("DEPENDENCY_BLOCKED" if case == "dependency" else "INFRA_FAILURE"), row
                assert bool(recovery["attempted"]) == (case == "timeout")
        return work, env

    evaluate("race")
    evaluate("clean")
    evaluate("clean", same_repo=False)
    evaluate("compile", same_repo=False)
    for case in ("timeout", "invalid", "missing", "dependency", "cancel"):
        work, env = evaluate(case, same_repo=False)
        if case != "cancel":
            direct = conformance.run(work, env=env)
            assert not direct["ok"] and direct["obstruction"] and not direct["mismatches"]
    print("Serial and parallel outcomes, cancellation, recovery and learning verified")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        from swarm import spec_replay
        item, env = map(json.loads, sys.argv[1:])
        def stop():
            return "evaluation cancelled" if env["CASE"] == "cancel" and Path(env["EVENTS"]).exists() else ""
        print(json.dumps(spec_replay.lane(item["workdir"], item["measurement"], item["plan"],
                                          item["group"]["index"], env, stop, None)))
    else:
        with tempfile.TemporaryDirectory() as directory:
            os.environ.update(CSF_HOME=directory, STATE_DIR=directory + "/state", FACTORY_STORAGE="sqlite")
            run(Path(directory).resolve())

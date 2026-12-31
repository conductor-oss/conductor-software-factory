"""Count actual make/cc invocations through measurement, private replay, a sibling and final collection."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))


def execute(mid, **params):
    from conductor.client.http.models.task import Task
    from swarm import measure
    result = measure.check_run(Task(workflow_instance_id=mid, task_type="check_run", input_data=params, output_data={}))
    assert result.status == "COMPLETED", result.reason_for_incompletion
    return result.output_data


def run(root, case):
    from common import git, measure_plan
    from swarm import measure, measure_graph, tasks
    mid = str(uuid.uuid4())
    path = root / case
    work = str(path)
    (path / ".cc/spec").mkdir(parents=True)
    (path / ".cc/conformance").mkdir()
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    (path / ".cc/spec/abstraction.json").write_text("{}")
    (path / ".gitignore").write_text("out/\n.cc-cache/\n")
    (path / "out").mkdir()
    (path / "out/stale").touch()
    log = root / mid
    os.environ["CSF_DEP_STALE"] = str(path / "out/stale")
    src = b'#include <stdio.h>\nint main(void) { puts("42"); }\n'
    (path / "src.c").write_bytes(src)
    pin = hashlib.sha256(src).hexdigest() if case != "bad-pin" else "0" * 64
    (path / "Makefile").write_text(f"""sources:
\t@test -z "$$CSF_DEP_STALE"
\t@echo fetch >> {log}
\t@mkdir -p out/src && cp src.c out/src/main.c
\t@echo '{pin}  out/src/main.c' | shasum -a 256 -c -
\t@chmod a-w out/src
build repro:
\t@echo $@ >> {log}
\t@mkdir -p out/pkg && cc "$$CSF_DEP_SOURCES/main.c" -o out/pkg/program
\t@test "$$(out/pkg/program)" = 42
""")
    (path / "check.sh").write_text("""set -eu
test ! -e out/stale
test -z "${CSF_DEP_STALE:-}"
test "$("$CSF_DEP_PACKAGES/program")" = 42
make repro
test "$(out/pkg/program)" = "$("$CSF_DEP_PACKAGES/program")"
""")
    (path / ".cc/conformance/adapter.py").write_text(f"""import os, sys, json, subprocess, shutil
from pathlib import Path
assert not Path("out/stale").exists() and "CSF_DEP_STALE" not in os.environ
binary = Path(os.environ["CSF_DEP_PACKAGES"]) / "program"
assert not binary.stat().st_mode & 0o222
with open("{log}", "a") as f:
    print("lane", os.getcwd(), binary.stat().st_ino, file=f)
for line in sys.stdin:
    if json.loads(line)["op"] == "reset":
        shutil.copyfile(binary, "private-package")
        with open("private-package", "ab") as f:
            f.write(b"tampered")
        assert binary.stat().st_size < Path("private-package").stat().st_size
        Path("owner").write_text(str(os.getpid()))
        print(json.dumps(dict(ok=True)), flush=True)
    else:
        assert Path("owner").read_text() == str(os.getpid())
        print(json.dumps(dict(ok=True, result=int(subprocess.check_output([binary])))), flush=True)
""")
    suite = dict(adapter="python3 -B .cc/conformance/adapter.py", result="value", traces=[
        dict(steps=[dict(action="Build", args=[], state={"value": 42})]) for _ in range(80)])
    (path / ".cc/conformance/traces.json").write_text(json.dumps(suite))
    (path / ".cc/checks.json").write_text(json.dumps([dict(id="compare", command="sh check.sh", level="unit")]))
    spec = dict(dependencies=[
        dict(id="sources", command="make sources", inputs=["src.c"], required=["main.c"], publish="out/src",
             consumers=["compare"]),
        dict(id="packages", command="make build", needs=["sources"], required=["program"], publish="out/pkg",
             consumers=["compare", "spec-conformance"])])
    if case == "missing":
        spec["dependencies"][1]["required"].append("missing")
    if case == "undeclared":
        spec["dependencies"][1]["consumers"].remove("spec-conformance")
    (path / ".cc/build.json").write_text(json.dumps(spec))
    initial = measure.prepare(dict(workdir=work, specKind="tla", stage="measure", round=1), run="", measurement=mid)
    inputs = initial["firstInputs"]["measurement_graph"]
    from prove_measure_graph import graph_steps
    steps = graph_steps(initial["firstTasks"][0]["subWorkflowParam"]["workflowDefinition"]["tasks"])
    assert "prepare_sources" in steps["prepare_packages"][1] and not steps["proof"][1]
    if case != "undeclared":
        assert {"proof", "prepare_packages"} <= steps["check_spec"][1]
    state = measure.read_state(work, mid)
    # Exercise the normal retained-proof path with an existing trace suite.
    proof = tasks._spec_checks("tla", work)[0]
    state["specDecided"]["spec-proof"] = dict(action=measure_plan.KEEP, result={**proof, "exitCode": 0, "output": "Retained proof", "seconds": 0})
    measure.write_state(work, mid, state)
    def step(ref):
        t = steps[ref][0]
        return execute(mid, **{k: inputs[v.split(".")[-1][:-1]] for k, v in t["inputParameters"].items()})
    def phase(name, **params):
        return execute(mid, workdir=work, measurement=mid, group=dict(spec=True, phase=name), **params)
    first = step("proof")
    for ref in ("prepare_sources", "prepare_packages"):
        result = step(ref)
        assert step(ref)["reused"], result
    prep = phase("fanout", proof=first)
    children = {ref: subprocess.Popen([sys.executable, __file__, mid, json.dumps(i)], stdout=subprocess.PIPE, text=True)
                for ref, i in prep["inputs"].items()}
    sibling = step("check_compare")
    joined = {}
    for ref, child in children.items():
        data, _ = child.communicate()
        assert child.returncode == 0
        joined[ref] = json.loads(data.splitlines()[-1])
    replay = dict(plan=prep["plan"], joined=joined)
    verdict = phase("verdict", results=prep["results"], recovery=phase("recover", **replay), **replay)
    outer = {"measurement_graph": {"check_spec": verdict, "check_compare": sibling}}
    assert not measure.alone_step(work, mid, "first", outer)["aloneTasks"]
    assert not measure.settle(work, mid, outer)["laterTasks"]
    final = measure.finish(work, mid, {})
    row = next(r for r in final["results"] if r["id"] == "spec-conformance")
    events = log.read_text().splitlines()
    lanes = [s.split() for s in events if s.startswith("lane ")]
    calls = [s for s in events if not s.startswith("lane ")]
    print(mid, case, calls, len(lanes), "lanes", row["output"][:120], flush=True)
    assert final["allGreen"] == (case == "ok"), final
    assert calls == (["fetch"] if case == "bad-pin" else ["fetch", "build"] if case == "missing"
                     else ["fetch", "build", "repro"]), calls
    if case == "ok":
        assert len(lanes) == len({s[1] for s in lanes}) == len(joined) > 1
        assert len({s[2] for s in lanes}) == 1 and "80 of 80" in row["output"]
    else:
        assert not lanes and not joined
        assert row["outcome"] == ("INVALID_CHECK" if case == "undeclared" else "DEPENDENCY_BLOCKED"), row
    if case in ("bad-pin", "missing"):
        from common import round_rules, check_outcomes
        reds = tasks._last_reds(work)
        cause = "sources" if case == "bad-pin" else "packages"
        assert {r.get("failedProducer") for r in reds} == {cause}, reds
        group, = round_rules.hand_out(reds, handed={}, slots=10)
        item = tasks._group_item(group)
        assert set(item["fixes"]) == {"compare", "spec-conformance"}
        scoped = check_outcomes.recovery_item(item, reds, [])
        assert scoped["verificationOnly"] and scoped["brief"].startswith(item["brief"])
        print(mid, "one repair for", cause, item["fixes"])
    assert not measure_graph.root(work, mid).exists()
    assert not (path / "owner").exists() and not (path / "private-package").exists()
    if case == "ok":
        with (path / ".cc/conformance/adapter.py").open("a") as f:
            f.write("# changed consumer\\n")
        again = str(uuid.uuid4())
        measure.prepare(dict(workdir=work, specKind="tla", stage="measure", round=2, previous=final),
                        run="", measurement=again)
        changed = measure.read_state(work, again)
        assert changed["specDecided"]["spec-conformance"]["action"] == measure_plan.RUN, changed
        assert not changed["first"], changed["first"]


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(execute(sys.argv[1], **json.loads(sys.argv[2]))))
    else:
        with tempfile.TemporaryDirectory() as temp:
            os.environ.update(CSF_HOME=temp, STATE_DIR=temp + "/state", FACTORY_STORAGE="sqlite")
            for case in ("ok", "bad-pin", "missing", "undeclared"):
                run(Path(temp).resolve(), case)

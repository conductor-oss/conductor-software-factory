"""Exercise preparation, graph edges, failure isolation and delivery on disposable repositories."""
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))


def example(root, case):
    from common import git
    from swarm import measure, measure_graph
    from conductor.client.http.models.task import Task

    path = root / case
    work = str(path)
    mid = str(uuid.uuid4())
    (path / ".cc").mkdir(parents=True)
    git.git(work, "init", "-q")
    git.git(work, "config", "user.name", "Evaluation")
    git.git(work, "config", "user.email", "evaluation@example.org")
    (path / ".gitignore").write_text(".cc-cache/\nout/\n")
    (path / "lock").write_text(mid)
    (path / "prepare.sh").write_text("""set -eu
echo "$1" >> ../invocations
case "$1" in
source) cp lock "$CSF_DEP_OUTPUT/a" ;;
partial) cp lock "$CSF_DEP_OUTPUT/other" ;;
failed) cp lock "$CSF_DEP_OUTPUT/a"; exit 2 ;;
derive) cmp lock "$CSF_DEP_SOURCE/a"; cp "$CSF_DEP_SOURCE/a" "$CSF_DEP_OUTPUT/b" ;;
other) cp lock "$CSF_DEP_OUTPUT/c" ;;
app) cmp lock "$CSF_DEP_DERIVED/b"; mkdir -p out; cp "$CSF_DEP_DERIVED/b" out/app ;;
esac
""")
    (path / "consumer.sh").write_text("""set -eu
echo "$1" >> ../consumed
case "$1" in
simple) test -z "${CSF_DEP_SOURCE:-}" ;;
fast) cmp lock "$CSF_DEP_SOURCE/a"; test ! -w "$CSF_DEP_SOURCE/a" || test "$(id -u)" = 0 ;;
diamond) cmp lock "$CSF_DEP_DERIVED/b"; cmp lock "$CSF_DEP_OTHER/c" ;;
independent) cmp lock "$CSF_DEP_OTHER/c" ;;
smoke) test "$APP_BUILT" = 1; cmp lock out/app ;;
esac
""")
    checks = [dict(id=cid, command="sh consumer.sh " + cid, level="unit")
              for cid in ("simple", "fast", "diamond", "independent", "smoke")]
    first = case if case in ("partial", "failed") else "source"
    spec = dict(command="sh prepare.sh app", needs=["derived"], consumers=["smoke"], dependencies=[
        dict(id="source", command="sh prepare.sh " + first, inputs=["lock"], required=["a"], consumers=["fast"]),
        dict(id="derived", command="sh prepare.sh derive", needs=["source"], consumers=["diamond"]),
        dict(id="other", command="sh prepare.sh other", consumers=["diamond", "independent"])])
    if case == "cycle":
        spec["dependencies"][0]["needs"] = ["derived"]
    (path / ".cc/checks.json").write_text(json.dumps(checks))
    (path / ".cc/build.json").write_text(json.dumps(spec))
    trace, consumed = root / "invocations", root / "consumed"
    trace.write_text("")
    consumed.write_text("")
    initial = measure.prepare(dict(workdir=work, stage="measure", round=1), run="", measurement=mid)
    if case == "cycle":
        assert "Cyclic" in initial["summary"] and not initial["firstTasks"], initial
        print(mid, case, "rejected")
        return
    assert not measure.build(work, mid)["built"]
    state = measure.read_state(work, mid)
    graph = state["graph"]
    assert set(measure_graph.changed(graph, ["lock"], checks)) == {"fast", "diamond", "smoke"}
    definition = initial["firstTasks"][0]["subWorkflowParam"]["workflowDefinition"]
    inputs = initial["firstInputs"]["measurement_graph"]
    branches = definition["tasks"][0]["forkTasks"]
    by_name = {b[-1]["taskReferenceName"]: b for b in branches}
    edges = {name: set(b[0].get("joinOn", [])) for name, b in by_name.items()}
    assert edges == {"prepare_source": set(), "prepare_other": set(), "prepare_derived": {"prepare_source"},
                     "prepare_app": {"prepare_derived"}, "check_simple": set(), "check_fast": {"prepare_source"},
                     "check_diamond": {"prepare_derived", "prepare_other"}, "check_independent": {"prepare_other"},
                     "check_smoke": {"prepare_app"}}, edges
    joined = {}

    def run(ref):
        step = by_name[ref][-1]
        params = {k: inputs[v.split(".")[-1][:-1]] for k, v in step["inputParameters"].items()}
        task = Task(workflow_instance_id=mid, task_type="check_run", input_data=params, output_data={})
        result = measure.check_run(task)
        assert result.status == "COMPLETED", result.reason_for_incompletion
        return result.output_data

    # Replay a legal schedule in which a fast consumer finishes before the second producer starts.
    for ref in ("check_simple", "prepare_source", "check_fast", "prepare_derived", "prepare_app", "check_smoke",
                "prepare_other", "check_independent", "check_diamond"):
        result = run(ref)
        if ref in definition["outputParameters"]:
            joined[ref] = result
        if ref == "prepare_source":
            assert run(ref)["reused"] and trace.read_text().splitlines() == [first]
    green = case == "complete"
    expected = {"simple", "independent"} | ({"fast", "smoke", "diamond"} if green else set())
    assert set(consumed.read_text().splitlines()) == expected, (joined, consumed.read_text())
    assert sorted(trace.read_text().splitlines()) == sorted([first, "other"] + (["derive", "app"] if green else []))
    if green:
        held, _ = measure.groups(work, checks, spec=False, prefix="later")
        later, _ = measure_graph.compile_fork(work, mid, graph, held, [])
        branches = later[0]["subWorkflowParam"]["workflowDefinition"]["tasks"][0]["forkTasks"]
        assert all(len(b) == 1 and b[0]["taskReferenceName"].startswith("later_") for b in branches)
    first_join = {"measurement_graph": joined}
    assert not measure.alone_step(work, mid, "first", first_join)["aloneTasks"]
    assert not measure.settle(work, mid, first_join)["laterTasks"]
    final = measure.finish(work, mid, {})
    assert final["allGreen"] == green, final
    assert not measure_graph.root(work, mid).exists()
    assert measure.finish(work, mid, {})["allGreen"] == green
    if green:
        (path / "lock").write_text("changed")
        changed = str(uuid.uuid4())
        measure.prepare(dict(workdir=work, stage="measure", round=2, previous=final), run="", measurement=changed)
        planned = measure.read_state(work, changed)
        assert {c["id"] for c in planned["first"]} == {"fast", "diamond", "smoke"}, planned["first"]
    rows = {r["id"]: r for r in final["results"]}
    assert all(rows[c]["outcome"] == "DEPENDENCY_BLOCKED" for c in set(graph["users"]) - expected)
    print(mid, case, "green", green, "ran", sorted(expected), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        os.environ.update(CSF_HOME=temp, STATE_DIR=temp + "/state", FACTORY_STORAGE="sqlite")
        for case in ("complete", "partial", "failed", "cycle"):
            example(Path(temp).resolve(), case)

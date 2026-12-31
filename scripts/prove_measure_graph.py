"""Exercise preparation, graph edges, failure isolation and delivery on disposable repositories."""
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))


def graph_steps(sequence, prior=()):
    """Read the actual nested control flow and validate each join against its matching fork."""
    steps, before = {}, set(prior)
    index = 0
    while index < len(sequence):
        task = sequence[index]
        ref = task["taskReferenceName"]
        if task["type"] == "FORK_JOIN":
            branches = task["forkTasks"]
            index += 1
            join = sequence[index]
            assert join["type"] == "JOIN" and join["joinOn"] == [b[-1]["taskReferenceName"] for b in branches]
            peers = {}
            for branch in branches:
                children = graph_steps(branch, before)
                assert peers.keys().isdisjoint(children)
                peers.update(children)
            steps.update(peers)
            before.update(peers)
        else:
            assert task["type"] != "JOIN" and ref not in steps
            steps[ref] = (task, before.copy())
            before.add(ref)
        index += 1
    return steps


def verify_shapes():
    """Enumerate every DAG on five topologically ordered tasks, including crossing dependencies."""
    from itertools import combinations
    from swarm.measure_graph import structured_tasks
    names = list("abcde")
    tasks = {n: {"type": "SIMPLE", "taskReferenceName": n} for n in names}
    pairs = list(combinations(names, 2))
    for mask in range(1 << len(pairs)):
        needs = {name: [] for name in names}
        for bit, (before, after) in enumerate(pairs):
            if mask & (1 << bit):
                needs[after].append(before)
        graph = graph_steps(structured_tasks(tasks, needs))
        assert graph.keys() == tasks.keys()
        assert all(set(needs[n]) <= graph[n][1] for n in names)
    nested = {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"], "e": []}
    graph = graph_steps(structured_tasks(tasks, nested))
    assert {n: deps for n, (_, deps) in graph.items()} == {
        "a": set(), "b": {"a"}, "c": {"a"}, "d": {"a", "b", "c"}, "e": set()}
    print("1024 dependency graphs preserved every edge with paired forks and joins", flush=True)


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
source) cp lock "$CSF_DEP_OUTPUT/a"; ln "$CSF_DEP_OUTPUT/a" "$CSF_DEP_OUTPUT/twin" ;;
external) ln ../invocations "$CSF_DEP_OUTPUT/a" ;;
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
fast) test "$CSF_DEP_SOURCE/a" -ef "$CSF_DEP_SOURCE/twin"; cmp lock "$CSF_DEP_SOURCE/a"; test ! -w "$CSF_DEP_SOURCE/a" || test "$(id -u)" = 0 ;;
diamond) cmp lock "$CSF_DEP_DERIVED/b"; cmp lock "$CSF_DEP_OTHER/c" ;;
independent) cmp lock "$CSF_DEP_OTHER/c" ;;
smoke) test "$APP_BUILT" = 1; cmp lock out/app ;;
esac
""")
    checks = [dict(id=cid, command="sh consumer.sh " + cid, level="unit")
              for cid in ("simple", "fast", "diamond", "independent", "smoke")]
    first = case if case in ("partial", "failed", "external") else "source"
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
    by_name = graph_steps(definition["tasks"])
    required = {"prepare_source": set(), "prepare_other": set(), "prepare_derived": {"prepare_source"},
                "prepare_app": {"prepare_derived"}, "check_simple": set(), "check_fast": {"prepare_source"},
                "check_diamond": {"prepare_derived", "prepare_other"}, "check_independent": {"prepare_other"},
                "check_smoke": {"prepare_app"}}
    assert by_name.keys() == required.keys()
    assert all(req <= by_name[name][1] for name, req in required.items())
    assert not by_name["check_simple"][1]
    joined = {}

    def run(ref):
        step = by_name[ref][0]
        params = {k: inputs[v.split(".")[-1][:-1]] for k, v in step["inputParameters"].items()}
        task = Task(workflow_instance_id=mid, task_type="check_run", input_data=params, output_data={})
        result = measure.check_run(task)
        assert result.status == "COMPLETED", result.reason_for_incompletion
        return result.output_data

    for ref in by_name:
        result = run(ref)
        if ref in definition["outputParameters"]:
            joined[ref] = result
        if ref == "prepare_source":
            assert run(ref)["reused"] and trace.read_text().splitlines().count(first) == 1
    if case == "external":
        assert trace.stat().st_mode & 0o200  # no chmod through a link into the caller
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
    if not green:
        from common import round_rules
        blocked = [r for r in final["results"] if r.get("dependencyBlocked")]
        group, = round_rules.hand_out(blocked, handed={}, slots=10)
        assert {r["id"] for r in group["reds"]} == {"fast", "diamond", "smoke"}
        assert {r["failedProducer"] for r in blocked} == {"source"}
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


def reuse(root):
    """Run full measurements and repair forks across commits with real private build processes."""
    from common import git
    from conductor.client.http.models.task import Task
    from swarm import measure, measure_graph

    path = root / "reuse"
    work = str(path)
    git.ensure_ready(work)
    (path / ".cc").mkdir()
    (path / ".gitignore").write_text(".cc-cache/\n")
    (path / "builder").mkdir()
    lock = path / "builder/lock"
    lock.write_text("v1")
    script = path / "prepare.sh"
    script.write_text("""set -eu
echo "$1" >> ../calls
if test "$1" = derive; then cmp builder/lock "$CSF_DEP_SOURCE/data"; fi
cp builder/lock "$CSF_DEP_OUTPUT/data"
ln "$CSF_DEP_OUTPUT/data" "$CSF_DEP_OUTPUT/twin"
""")
    check = path / "consume.sh"
    check.write_text("""set -eu
for dep in "$CSF_DEP_DERIVED" "$CSF_DEP_SECOND"; do
  cmp builder/lock "$dep/data"
  test "$dep/data" -ef "$dep/twin"
done
echo passed >> ../passes
""")
    (path / ".cc/checks.json").write_text(json.dumps([dict(id="verify", command="sh consume.sh", level="unit")]))
    base = dict(command="sh prepare.sh build", inputs=["builder/", "builder/lock"], required=["data"])
    deps = [dict(base, id="source"), dict(base, id="second", consumers=["verify"]),
            dict(id="derived", needs=["source"], command="sh prepare.sh derive", inputs=["prepare.sh"],
                 required=["data"], consumers=["verify"])]
    (path / ".cc/build.json").write_text(json.dumps(dict(dependencies=deps)))
    previous = {}
    for index, expected in enumerate((set(), {"source", "second", "derived"}, {"source", "derived"}, set(), set()), 1):
        if index == 3:
            output = measure_graph._cache(work) / "second/files/data"
            output.chmod(0o644)
            output.write_text("v0")
            output.chmod(0o444)
        elif index == 4:
            lock.write_text("v2")
        elif index == 5:
            script.write_text(script.read_text() + "# changed producer\n")
        check.write_text(check.read_text() + f"# check revision {index}\n")
        mid = str(uuid.uuid4())
        (root / "calls").write_text("")
        plan = measure.prepare(dict(workdir=work, stage="measure" if index == 1 else "patch",
                                    round=index, previous=previous), run="", measurement=mid)
        inputs = plan["firstInputs"]["measurement_graph"]
        definition = plan["firstTasks"][0]["subWorkflowParam"]["workflowDefinition"]
        results, hits = {}, set()
        for step, _ in graph_steps(definition["tasks"]).values():
            ref = step["taskReferenceName"]
            data = {k: inputs[v.split(".")[-1][:-1]] for k, v in step["inputParameters"].items()}
            result = measure.check_run(Task(task_type="check_run", workflow_instance_id=mid, input_data=data))
            assert result.status == "COMPLETED", result.reason_for_incompletion
            if ref in definition["outputParameters"]:
                results[ref] = result.output_data
            else:
                assert result.output_data["ok"], result.output_data
                if result.output_data.get("reused"):
                    hits.add(ref.removeprefix("prepare_"))
        joined = {"measurement_graph": results}
        measure.settle(work, mid, joined)
        previous = measure.finish(work, mid, {})
        calls = (root / "calls").read_text().splitlines()
        print(mid, "reused", sorted(hits), "commands", calls, "green", previous["allGreen"], flush=True)
        assert previous["allGreen"] and hits == expected and len(calls) == 3 - len(hits)
        assert (root / "passes").read_text().splitlines() == ["passed"] * index


def pruning(root):
    """Exercise the real watcher and command lifecycle, including one independent healthy consumer."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    from conductor.client.http.models.task import Task
    from common import git
    from swarm import measure, measure_graph
    path = root / "prune"
    work = str(path)
    git.ensure_ready(work)
    (path / ".cc").mkdir()
    (path / ".gitignore").write_text(".cc-cache/\n")
    checks = [dict(id=name, command="sh consume.sh " + name, level="unit") for name in ("both", "healthy")]
    (path / ".cc/checks.json").write_text(json.dumps(checks))
    (path / "consume.sh").write_text('set -eu\ntest "$1" = healthy\ntest -s "$CSF_DEP_SHARED/out"\n')
    (path / "produce.sh").write_text("""set -eu
echo "$1" >> ../started
case "$1" in
slow) sleep 45; touch ../wasted ;;
failure) echo "invalid platform"; exit 3 ;;
esac
echo ok > "$CSF_DEP_OUTPUT/out"
""")
    deps = [dict(id=name, command="sh produce.sh " + name, required=["out"],
                 consumers=["both", "healthy"] if name == "shared" else ["both"])
            for name in ("slow", "shared", "failure", "queued")]
    (path / ".cc/build.json").write_text(json.dumps(dict(dependencies=deps)))
    mid = str(uuid.uuid4())
    plan = measure.prepare(dict(workdir=work, round=1), run="", measurement=mid)
    inputs = plan["firstInputs"]["measurement_graph"]
    definition = plan["firstTasks"][0]["subWorkflowParam"]["workflowDefinition"]
    branches = {ref: step for ref, (step, _) in graph_steps(definition["tasks"]).items()}

    def execute(ref):
        data = {k: inputs[v.split(".")[-1][:-1]] for k, v in branches[ref]["inputParameters"].items()}
        out = measure.check_run(Task(task_type="check_run", workflow_instance_id=mid, input_data=data))
        assert out.status == "COMPLETED", out.reason_for_incompletion
        return out.output_data

    started = root / "started"
    with ThreadPoolExecutor(1) as pool:
        slow = pool.submit(execute, "prepare_slow")
        start = time.monotonic()
        while not started.exists():
            assert not slow.done() and time.monotonic() - start < 20
            time.sleep(.05)
        failure = execute("prepare_failure")
        since = time.monotonic()
        assert not failure["ok"]
        cancelled = slow.result()
        seconds = time.monotonic() - since
    assert cancelled["pruned"] and cancelled["failedProducer"] == "failure", cancelled
    assert execute("prepare_queued")["pruned"] and execute("prepare_slow")["reused"]
    assert execute("prepare_shared")["ok"] and not (root / "wasted").exists()
    assert sorted(started.read_text().splitlines()) == ["failure", "shared", "slow"]
    joined = {"measurement_graph": {ref: execute(ref) for ref in definition["outputParameters"]}}
    measure.settle(work, mid, joined)
    final = measure.finish(work, mid, {})
    rows = {r["id"]: r for r in final["results"]}
    assert not final["allGreen"] and rows["healthy"]["exitCode"] == 0
    assert rows["both"]["failedProducer"] == "failure", rows
    print(mid, "running branch pruned in", round(seconds, 2), "s, queued branch skipped, healthy consumer passed")


def repair(root):
    from common import git
    from swarm import measure
    from conductor.client.http.models.task import Task
    run = str(uuid.uuid4())
    path = root / "repair"
    work = str(path)
    git.ensure_ready(work)
    (path / ".cc/checks").mkdir(parents=True)
    (path / ".gitignore").write_text(".cc-cache/\n")
    manifest = path / ".cc/checks.json"
    checks = [dict(id=name, level="unit", command="sh .cc/checks/" + name + ".sh") for name in ("one", "two")]
    manifest.write_text(json.dumps(checks))
    for c in checks:
        (path / c["command"][3:]).write_text("echo " + c["id"] + " >> ../history\n")
    destination = str(root / "handoff")
    git.ensure_ready(destination)
    git.git(work, "checkout", "-b", "checked-candidate")
    initial = str(uuid.uuid4())
    plan = measure.prepare(dict(workdir=work, round=1), run="", measurement=initial)
    def task(fn, **i):
        r = fn(Task(task_type=fn.__name__, workflow_instance_id=run, input_data=i))
        assert r.status == "COMPLETED", r.reason_for_incompletion
        return r.output_data

    def execute(plan):
        return {ref: task(measure.check_run, **data) for ref, data in plan["firstInputs"].items()}
    measure.settle(work, initial, execute(plan))
    prior = measure.finish(work, initial, {})
    assert prior["allGreen"]
    # Restore a historical targeted checkpoint. This disabled all Git invalidation in R121.
    prior["results"][0]["fixTarget"] = True
    from swarm import tasks
    tasks._remember_measurement(work, prior["tree"], prior["results"])
    script = path / ".cc/checks/one.sh"
    script.write_text("echo changed >> ../history\nexit 1\n")
    deferred = task(measure.swarm_patch, workdir=work, patch="edit-1", round=1,
                    evaluation={"structured":{"items":[{"id":"repair","kind":"fix","fixes":["one"]}]}})
    assert deferred["done"] == "yes" and not deferred["firstTasks"]
    assert task(measure.measure_finish, workdir=work, patch="edit-1")["skipped"]
    for rnd, expect in ((2, False), (3, True), (4, True)):
        if rnd == 3:
            script.write_text("echo corrected >> ../history\n")
        args = dict(workdir=work, patch=f"repair-{rnd}", round=rnd)
        plan = task(measure.swarm_patch, **args)
        assert len(plan["firstTasks"]) == int(rnd != 4), plan
        if rnd == 2:
            assert "one" in plan["changedInputs"] and ".cc/checks/one.sh" in plan["moved"]
        joined = execute(plan)
        confirm = task(measure.measure_alone, **args, joined=joined)
        alone = {}
        for chain in confirm["aloneTasks"]:
            name = chain["taskReferenceName"]
            entries = confirm["aloneInputs"][name]
            alone[name] = {ref: task(measure.check_run, **data) for ref, data in entries.items()}
        result = task(measure.measure_finish, **args, joined=joined, alone=alone)
        assert result["allGreen"] == expect and len(result["results"]) == 2, result
        # A caller claiming success cannot deliver red evidence. The corrected branch can hand off.
        handoff = task(tasks.swarm_finish, repoPath=destination, workdir=work, branch="checked-candidate",
                       contract={"requiredChecks": ["one", "two"]}, delivered=True)
        assert handoff["delivered"] == expect, handoff
        assert handoff["head"] == result["commit"]
        assert task(measure.measure_finish, **args, joined=joined, alone=alone)["allGreen"] == expect
    history = (root / "history").read_text().splitlines()
    assert history.count("two") == 1 and history.count("corrected") == 1, history
    print(run, "deferred pending repair, changed script failed, correction passed, retained unrelated pass", history)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        os.environ.update(CSF_HOME=temp, STATE_DIR=temp + "/state", FACTORY_STORAGE="sqlite")
        os.environ.update(CONDUCTOR_SERVER_URL="http://127.0.0.1:1/api", SWARM_MEASUREMENTS_DIR=temp+"/measurements")
        definition = json.loads((Path(__file__).resolve().parents[1] / "workers/workflows/swarm.json").read_text())
        top = [t["taskReferenceName"] for t in definition["tasks"]]
        assert top.index("initial_join") < top.index("measure") < top.index("rounds") < top.index("finish")
        loop = definition["tasks"][top.index("rounds")]["loopOver"]
        assert '"name": "measure"' not in json.dumps(loop)
        verify_shapes()
        reuse(Path(temp).resolve())
        pruning(Path(temp).resolve())
        repair(Path(temp).resolve())
        for case in ("complete", "partial", "failed", "external", "cycle"):
            example(Path(temp).resolve(), case)

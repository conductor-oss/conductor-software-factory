"""Compile the measurement planner's due consumers and their build inputs into a Conductor DAG."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
from graphlib import CycleError, TopologicalSorter
from contextlib import contextmanager

from common import check_execution, fs, measure_plan


def read(work, checks, *, targeted=False):
    """No declarations means the existing shared-build contract. Never infer purity from a command."""
    from swarm import tasks
    path = Path(work, tasks.BUILD_FILE)
    try:
        data = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}
    if not isinstance(data, dict) or not {"dependencies", "consumers"} & data.keys():
        return {}
    names = {c.get("id") for c in checks if isinstance(c.get("id"), str)} | {"spec-conformance"}
    nodes, users = {}, {}

    def strings(obj, key):
        values = obj.get(key, [])
        if not isinstance(values, list) or any(not isinstance(x, str) or not x for x in values):
            raise ValueError(f"{key} must be an array of names")
        return list(dict.fromkeys(values))

    def register(name, spec, command):
        if not isinstance(command, str):
            raise ValueError(f"Missing preparation command for {name}")
        check_execution.check_argv(command)
        required = strings(spec, "required")
        if any(Path(p).is_absolute() or ".." in Path(p).parts for p in required):
            raise ValueError(f"Required paths must be relative to {name}")
        nodes[name] = dict(command=command, needs=strings(spec, "needs"), inputs=strings(spec, "inputs"),
                           required=required)
        for cid in strings(spec, "consumers"):
            if cid not in names:
                raise ValueError(f"Unknown consumer {cid} for {name}")
            users.setdefault(cid, []).append(name)

    if not isinstance(data.get("dependencies", []), list):
        raise ValueError("dependencies must be a list")
    for dep in data.get("dependencies", []):
        name = dep.get("id") if isinstance(dep, dict) else None
        if (not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9_]*", name)
                or name in nodes or name in ("app", "output")):
            raise ValueError(f"Invalid or duplicate dependency {name!r}")
        register(name, dep, dep.get("command"))
    if "command" in data:
        app = tasks._build_plan(work)
        if app.get("error"):
            raise ValueError(app["error"])
        register("app", {**data, "consumers": data.get("consumers", sorted(names))}, app["command"])
        nodes["app"]["env"] = app["env"]
    elif "consumers" in data or "needs" in data:
        raise ValueError("A scoped app build requires a command")
    for name, node in nodes.items():
        for parent in node["needs"]:
            if parent not in nodes or parent == "app":
                raise ValueError(f"Unknown immutable dependency {parent} of {name}")
    try:
        order = list(TopologicalSorter({n: s["needs"] for n, s in nodes.items()}).static_order())
    except CycleError as exc:
        raise ValueError(f"Cyclic measurement dependencies {exc.args[1]}") from exc
    if targeted:
        users = {c: [n for n in deps if n != "app"] for c, deps in users.items()}
    return dict(nodes=nodes, order=order, users=users)


def closure(graph, names):
    due = set(names)
    for name in reversed(graph["order"]):
        if name in due:
            due.update(graph["nodes"][name]["needs"])
    return [name for name in graph["order"] if name in due]


def changed(graph, moved, checks):
    """Tell the existing planner which checks own changed preparation files."""
    if ".cc/build.json" in moved:
        return [c["id"] for c in checks if c["id"] != "spec-proof"]
    if not graph:
        return []

    def touched(node):
        return any(p in node["command"] or any(p == f or p.startswith(f.rstrip("/") + "/")
                                               for f in node["inputs"]) for p in moved)

    return [cid for cid, names in graph["users"].items()
            if any(touched(graph["nodes"][n]) for n in closure(graph, names))]


def root(work, measurement):
    # A sibling, outside the tree copied for replay and outside any project clean target.
    import hashlib
    key = hashlib.sha256((os.path.abspath(work) + ":" + measurement).encode()).hexdigest()
    return Path(work).absolute().parent / (".csf-inputs-" + key)


def record(folder, name):
    try:
        return json.loads((folder / name / "result.json").read_text())
    except (OSError, ValueError):
        return {}


def environment(work, measurement, graph, needs):
    folder = root(work, measurement)
    env = {}
    for name in needs:
        info = record(folder, name)
        if not info.get("ok"):
            return {}, info.get("output") or f"Missing measurement dependency {name}"
        if name == "app":
            env.update(graph["nodes"]["app"]["env"], APP_BUILT="1")
        else:
            path = folder / name / "files"
            if not path.is_dir():
                return {}, f"Missing prepared files for {name}"
            try:
                validate(path, graph["nodes"][name]["required"])
            except (ValueError, OSError) as exc:
                return {}, f"Incomplete dependency {name}: {exc}"
            env["CSF_DEP_" + name.upper()] = str(path)
    return env, ""


def blocked(check, why):
    from common import check_outcomes
    row = measure_plan.unmeasured(check, why)
    row.update(dependencyBlocked=True, stoppedBy=why)
    return check_outcomes.annotate(row)


def validate(folder, required):
    for rel in required:
        path = folder / rel
        if not path.exists() or not path.resolve().is_relative_to(folder.resolve()) or (
                path.is_dir() and not any(path.iterdir())):
            raise ValueError(f"missing or empty required input {rel}")


def seal(folder, stop):
    """Disallow writable entries, links to mutable external state and special files."""
    if folder.is_symlink() or not folder.is_dir() or not any(folder.iterdir()):
        raise ValueError("preparation did not publish files to CSF_DEP_OUTPUT")
    def failed(exc):
        raise exc

    for base, dirs, files in os.walk(folder, topdown=False, onerror=failed):
        if stop():
            raise ValueError(stop())
        for name in [*files, *dirs]:
            p = Path(base, name)
            if p.is_symlink():
                if Path(os.readlink(p)).is_absolute() or not p.resolve(strict=True).is_relative_to(folder.resolve()):
                    raise ValueError(f"external link in immutable input: {name}")
            elif not p.is_dir():
                if not p.is_file() or p.stat().st_nlink != 1:
                    raise ValueError(f"non-private file in immutable input: {name}")
                p.chmod(p.stat().st_mode & 0o555)
        os.chmod(base, 0o555)


def checkout(work, dest, commit):
    """Share only Git's object database. Give every writer a clean index, sources and output tree."""
    from common import exec as commands, git
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("Private builds require a full commit ID")
    commands.run(["git", "clone", "--quiet", "--shared", "--no-checkout", "--", work, dest])
    git.git(dest, "checkout", "--quiet", "--detach", commit)
    for name in ("tmp", "go-build", "npm", "pip", "m2", "gradle"):
        Path(dest, ".cc-cache", name).mkdir(parents=True, exist_ok=True)


@contextmanager
def workspace(work, env, commit):
    if not commit:
        yield work, env
        return
    dest = tempfile.mkdtemp(prefix="csf-measure-", dir=Path(work).absolute().parent)
    try:
        checkout(work, dest, commit)
        isolated = {k: v.replace(work, dest) if isinstance(v, str) else v for k, v in env.items()}
        yield dest, isolated
    finally:
        fs.remove_tree(dest)


def materialize(work, measurement, graph, name, env, stop):
    """One task per producer. A retry uses only an atomically published result of this measurement."""
    from swarm import tasks
    node = graph["nodes"][name]
    folder = root(work, measurement)
    folder.mkdir(mode=0o700, exist_ok=True)
    with (folder / (name + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prior = record(folder, name)
        if prior:
            return {**prior, "reused": True}
        extra, error = environment(work, measurement, graph, node["needs"])
        stage = Path(tempfile.mkdtemp(dir=folder))
        try:
            info = dict(ok=False, command=node["command"], seconds=0)
            if not error and not stop():
                output = stage / "files"
                output.mkdir()
                if name == "app":
                    extra.update(node["env"])
                else:
                    extra["CSF_DEP_OUTPUT"] = str(output)
                try:
                    with workspace(work, env, graph["commit"] if name != "app" else "") as (cwd, isolated):
                        r = check_execution.execute(check_execution.check_argv(node["command"]), cwd=cwd,
                                                    env={**isolated, **extra}, stall_after_s=tasks.STALL_AFTER_S,
                                                    stop_if=stop)
                    info.update(seconds=r.duration_seconds, exitCode=r.exit_code)
                    if r.exit_code != 0 or r.stalled or r.limited:
                        error = check_execution.failure_output(r.stdout + r.stderr, True) or f"exit {r.exit_code}"
                    elif name != "app":
                        validate(output, node["required"])
                        seal(output, stop)
                except (OSError, ValueError, RuntimeError) as exc:
                    error = str(exc)
            if stop():
                raise RuntimeError(stop())
            if error:
                info["output"] = f"Preparation {name} failed: {error}"[:2400]
            else:
                info["ok"] = True
            (stage / "result.json").write_text(json.dumps(info))
            stage.rename(folder / name)
            return info
        finally:
            fs.remove_tree(str(stage))


def compile_fork(work, measurement, graph, grouped, alone):
    """Each FORK_JOIN branch waits only for the producers and writers it actually needs."""
    from swarm import spec_replay, verify
    branches, outputs = [], {}
    values = {"workdir": work, "measurement": measurement}
    shared = {k: "${workflow.input." + k + "}" for k in values}
    users = graph["users"]
    ids = [c["id"] for g in grouped for c in g["checks"]] + [c["id"] for c in alone]
    if any(g.get("spec") for g in grouped):
        ids.append("spec-conformance")
    due = closure(graph, [name for cid in ids for name in users.get(cid, [])])
    folder = root(work, measurement)

    def branch(ref, group, needs, *, result=False, task=None, inputs=None):
        steps = []
        if needs:
            steps.append(dict(name="join", type="JOIN", joinMode="SYNC", taskReferenceName="needs_" + ref,
                              joinOn=needs))
        if task is None:
            key = "e" + str(len(branches))
            values[key] = verify.transport_group(group)
            inputs = {**shared, "group": "${workflow.input." + key + "}"}
            task = dict(name="check_run", type="SIMPLE", taskReferenceName=ref)
        steps.append({**task, "inputParameters": inputs})
        branches.append(steps)
        if result:
            outputs[ref] = "${" + ref + ".output}"

    pending = {n for n in due if not record(folder, n)}

    def refs(names):
        return ["prepare_" + n for n in names if n in pending]

    for name in due:
        if name in pending:
            branch("prepare_" + name, {"prepare": name}, refs(graph["nodes"][name]["needs"]))
    for g in grouped:
        ref = g["ref"]
        if g.get("spec"):
            branch("proof", dict(spec=True, phase="proof_only"), [])
            tasks, _ = spec_replay.workflow(ref, work, measurement, preproved=True)
            branch(ref, None, ["proof", *refs(users.get("spec-conformance", []))], result=True, task=tasks[0],
                   inputs={**shared, "sourceTask": "", "proof": "${proof.output}"})
            continue
        previous = []
        for c in g["checks"]:
            item = ref if len(g["checks"]) == 1 else f"{ref}_{c['n']}"
            needs = users.get(c["id"], [])
            private = needs and "app" not in needs
            branch(item, {**g, "checks": [c]}, [*([] if private else previous), *refs(needs)], result=True)
            if not private:
                previous = [item]
    if not branches:
        return [], {}
    tasks = [dict(name="fork", taskReferenceName="inputs_and_checks", type="FORK_JOIN", forkTasks=branches),
             dict(name="join", taskReferenceName="collected", type="JOIN", joinMode="SYNC",
                  joinOn=[br[-1]["taskReferenceName"] for br in branches])]
    definition = dict(name="measure_graph", version=1, schemaVersion=2, tasks=tasks, outputParameters=outputs)
    ref = "measurement_graph"
    return [dict(name="measure_graph", type="SUB_WORKFLOW", taskReferenceName=ref,
                 subWorkflowParam=dict(name="measure_graph", workflowDefinition=definition))], {ref: values}

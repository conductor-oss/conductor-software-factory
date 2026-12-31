"""Compile the measurement planner's due consumers and their build inputs into a Conductor DAG."""
from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import platform
from pathlib import Path
import re
import stat
import tempfile
import time
from graphlib import CycleError, TopologicalSorter
from contextlib import contextmanager

from common import capabilities, check_execution, fs, measure_plan


def read(work, checks, *, targeted=False):
    """No declarations means the existing shared-build contract. Never infer purity from a command."""
    from swarm import tasks
    path = Path(work, tasks.BUILD_FILE)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    return declarations(work, checks, data, targeted=targeted)


def declarations(work, checks, data, *, targeted=False):
    """Validate dependencies identically for a checked-in manifest and an architect's plan."""
    from swarm import tasks
    if not isinstance(data, dict):
        raise ValueError(".cc/build.json must be an object")
    if "replay" in data and data["replay"] != "source":
        raise ValueError("Use replay='source' only for a source-only adapter, otherwise declare spec-conformance consumers")
    if not {"dependencies", "consumers", "replay"} & data.keys():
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
        if "publish" in spec:
            rel = spec["publish"]
            if (name == "app" or not isinstance(rel, str) or not Path(rel).parts or Path(rel).is_absolute()
                    or set(Path(rel).parts) & {"..", ".git", ".cc-cache"} or not required):
                raise ValueError(f"{name} needs a relative publish directory and required output paths")
            nodes[name]["publish"] = rel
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
        defaults = names - {"spec-conformance"} if data.get("replay") else names
        register("app", {**data, "consumers": data.get("consumers", sorted(defaults))}, app["command"])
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
    return dict(nodes=nodes, order=order, users=users, replay=data.get("replay"))


def replay_error(graph):
    """A private checkout can consume only committed files and sealed dependencies."""
    needs = graph.get("users", {}).get("spec-conformance", [])
    if graph.get("replay") == "source" and not needs:
        return ""
    if needs and "app" not in needs and not graph.get("replay"):
        return ""
    return ("Replay inputs undeclared or conflicting. Architect: in .cc/build.json declare verified sources "
            "and ordinary build outputs as dependencies with spec-conformance and the checks that use them "
            "in consumers. Exclude spec-conformance from the mutable app build. Use CSF_DEP_<ID> across "
            "resets, rebuild independently only to test reproducibility. Only if committed sources alone "
            "suffice and there is no shared setup, set replay to 'source'.")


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
    generated = {".cc/conformance/traces.json", ".cc/conformance/proof.json"}
    replay_changed = any(p.startswith(".cc/conformance/") and p not in generated for p in moved)

    def touched(node):
        return any(p in node["command"] or any(p == f or p.startswith(f.rstrip("/") + "/")
                                               for f in node["inputs"]) for p in moved)

    users = graph.get("users", {})
    return [cid for cid in (c["id"] for c in checks)
            if (cid == "spec-conformance" and replay_changed)
            or (cid in users and any(touched(graph["nodes"][n]) for n in closure(graph, users[cid])))]


def _contract(data, cid):
    """The part of a build manifest one consumer can observe, including removed dependencies."""
    deps = {n["id"]: n for n in data.get("dependencies", [])}
    if "command" in data and cid in data.get("consumers", [cid] if cid != "spec-conformance"
                                              or not data.get("replay") else []):
        deps["app"] = {k: v for k, v in data.items() if k not in ("dependencies", "replay")}
    todo = [n for n, d in deps.items() if n == "app" or cid in d.get("consumers", [])]
    signature = {"_direct": sorted(todo)}
    if cid == "spec-conformance":
        signature["_replay"] = data.get("replay")
    while todo:
        n = todo.pop()
        if n not in signature:
            signature[n] = {k: v for k, v in deps[n].items() if k != "consumers"}
            todo.extend(deps[n].get("needs", []))
    return signature


def _manifest(work, tree, name, default):
    from common import git
    exists = git.git(work, "ls-tree", "-z", tree, "--", name)
    if not exists.stdout:
        return default
    return json.loads(git.git(work, "show", tree + ":" + name).stdout)


def invalidation(work, tree, graph, checks, previous, last):
    """Diff the actual evidence, even when a targeted round forbids whole-measurement reuse."""
    from common import git
    paths = {}

    def diff(base):
        if base == tree:
            return []
        if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", base or ""):
            return None
        if base not in paths:
            # Report both sides of a rename. A missing object is uncertainty, never an empty diff.
            r = git.git(work, "diff", "--no-renames", "--name-only", "-z", base, tree, "--", check=False)
            paths[base] = list(filter(None, r.stdout.split("\0"))) if r.code == 0 else None
        return paths[base]

    moved = diff(previous.get("tree") or last.get("tree")) or []
    by_tree = {}
    for snapshot in (previous, last):
        for row in snapshot.get("results") or []:
            if isinstance(row, dict) and measure_plan.passed(row):
                base = row.get("ranOn") or (None if row.get("carried") else snapshot.get("tree"))
                by_tree.setdefault(base, set()).add(row.get("id"))
    due = set()
    for base, ids in by_tree.items():
        files = diff(base)
        relevant = [c for c in checks if c.get("id") in ids]
        if files is None:
            due.update(c["id"] for c in relevant)
            continue
        # A producer declaration belongs to its transitive consumers, not every unrelated check.
        # Compare both versions so removing an edge cannot leave a stale pass.
        if ".cc/build.json" in files or ".cc/checks.json" in files:
            try:
                if ".cc/build.json" in files:
                    old, new = (_manifest(work, key, ".cc/build.json", {}) for key in (base, tree))
                    due.update(c["id"] for c in relevant if c["id"] != "spec-proof"
                               and _contract(old, c["id"]) != _contract(new, c["id"]))
                if ".cc/checks.json" in files:
                    old, new = ({c["id"]: c for c in _manifest(work, key, ".cc/checks.json", [])}
                                for key in (base, tree))
                    due.update(c["id"] for c in relevant if old.get(c["id"]) != new.get(c["id"]))
            except (AttributeError, KeyError, TypeError, ValueError, RuntimeError):
                due.update(c["id"] for c in relevant)
        due.update(changed(graph, [p for p in files if p != ".cc/build.json"], relevant))
        for c in relevant:
            declared = [c.get("file"), *(c.get("inputs") if isinstance(c.get("inputs"), list) else [])]
            if any(path in str(c.get("command") or "") or path.endswith(c["id"])
                   or any(isinstance(f, str) and f and (path == f or path.startswith(f.rstrip("/") + "/"))
                          for f in declared) for path in files):
                due.add(c["id"])
    return moved, sorted(due)


def root(work, measurement):
    # A sibling, outside the tree copied for replay and outside any project clean target.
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
    outcomes = {name: record(folder, name) for name in needs}
    for name in sorted(needs, key=lambda n: bool(outcomes[n].get("pruned"))):
        info = outcomes[name]
        if not info.get("ok"):
            return {}, {"failedProducer": info.get("failedProducer") or name,
                        "output": info.get("output") or f"Missing measurement dependency {name}"}
        if name == "app":
            env.update(graph["nodes"]["app"]["env"], APP_BUILT="1")
        else:
            path = folder / name / "files"
            if not path.is_dir():
                return {}, {"failedProducer": name, "output": f"Missing prepared files for {name}"}
            try:
                validate(path, graph["nodes"][name]["required"])
            except (ValueError, OSError) as exc:
                return {}, {"failedProducer": name, "output": f"Incomplete dependency {name}: {exc}"}
            env["CSF_DEP_" + name.upper()] = str(path)
    return env, {}


def blocked(check, why):
    from common import check_outcomes
    row = measure_plan.unmeasured(check, why["output"])
    row.update(dependencyBlocked=True, stoppedBy=why["output"], failedProducer=why["failedProducer"])
    return check_outcomes.annotate(row)


def validate(folder, required):
    for rel in required:
        path = folder / rel
        if not path.exists() or not path.resolve().is_relative_to(folder.resolve()) or (
                path.is_dir() and not any(path.iterdir())):
            raise ValueError(f"missing or empty required input {rel}")


def _cache(work):
    # Outside the source tree copied to consumers. Never follow a project's redirected cache.
    folder = Path(work, ".git", "csf-prepared-v1")
    if folder.parent.is_symlink() or not folder.parent.is_dir() or folder.is_symlink():
        return None
    return folder


def preparation_key(work, graph, name, env, parents):
    """Only declared immutable inputs qualify. Independent builds keep separate identities."""
    from common import git
    node = graph["nodes"][name]
    if name == "app" or not node.get("inputs") or not node.get("required") or not _cache(work):
        return ""
    try:
        upstream = [(p, parents[p]["cacheKey"], parents[p]["digest"]) for p in node["needs"]]
        paths = {str(Path(p)) for p in node["inputs"]}
        args = check_execution.check_argv(node["command"])
        if any(Path(p).is_absolute() or ".." in Path(p).parts or p == "." for p in paths):
            return ""
        # Include invoked scripts even if an author listed only the data they consume.
        candidates = paths | {str(Path(a)) for a in args if not a.startswith(("-", "/"))
                              and ".." not in Path(a).parts and Path(a).parts}
        # A nested pathspec makes ls-tree expand its ancestor instead of returning its tree ID.
        def covered(path):
            return any(str(parent) in candidates for parent in Path(path).parents)
        paths = {p for p in paths if not covered(p)}
        candidates = {p for p in candidates if not covered(p)}
        listing = git.git(work, "--literal-pathspecs", "ls-tree", "-z", graph["commit"],
                          "--", *sorted(candidates)).stdout
        tracked = {}
        for line in listing.split("\0"):
            if line:
                obj, path = line.split("\t", 1)
                if obj.split()[0] not in ("100644", "100755", "040000"):
                    return ""
                tracked[path] = obj
        if not paths.issubset(tracked):
            return ""
        identity = [name, node, tracked, upstream, platform.system(), platform.machine(), env]
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    except (KeyError, OSError, ValueError, RuntimeError):
        return ""


def retain(work, folder, graph):
    """Move finished producers into one slot each. A consumer never shares a live directory."""
    cache = _cache(work)
    if not cache:
        return
    for name in graph["order"]:
        info = record(folder, name)
        if not (info.get("ok") and info.get("cacheKey") and info.get("digest")):
            continue
        try:
            cache.mkdir(mode=0o700, exist_ok=True)
            with (cache / (name + ".lock")).open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                fs.remove_tree(str(cache / name))
                (folder / name).rename(cache / name)
        except OSError as exc:
            logging.warning("Could not retain %s: %s", name, exc)


def restore(work, name, key, stage, required, halt):
    cache = _cache(work)
    if not key or not cache or not cache.is_dir():
        return {}
    output = stage / "files"
    try:
        with (cache / (name + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            info = record(cache, name)
            slot = cache / name
            if (slot.is_symlink() or not info.get("ok") or info.get("cacheKey") != key
                    or not info.get("digest")):
                return {}
            # Move the writable envelope. Moving its sealed child across parents fails on macOS.
            slot.replace(stage)
        validate(output, required)
        if seal(output, halt, verify=True) == info["digest"]:
            return {**info, "seconds": 0, "reused": True}
    except (OSError, ValueError, RuntimeError):
        pass
    fs.remove_tree(str(output))
    return {}


def seal(folder, stop, *, fingerprint=False, verify=False):
    """Disallow writable entries, links to mutable external state and special files."""
    if folder.is_symlink() or not folder.is_dir() or not any(folder.iterdir()):
        raise ValueError("preparation did not publish files to CSF_DEP_OUTPUT")
    def failed(exc):
        raise exc

    # Syslinux in cf186a0a ships two names for one executable. A hard
    # link is private only if every name for that inode is in this output.
    linked = {}
    digest = hashlib.sha256() if fingerprint or verify else None

    def add(value):
        if digest:
            digest.update(os.fsencode(value) + b"\0")

    if verify and folder.stat().st_mode & 0o7222:
        raise ValueError("unsealed preparation")

    for base, dirs, files in os.walk(folder, onerror=failed):
        dirs.sort()
        files.sort()
        if stop():
            raise ValueError(stop())
        for name in [*files, *dirs]:
            p = Path(base, name)
            entry = p.lstat()
            add(p.relative_to(folder))
            add(str(stat.S_IFDIR | 0o555 if stat.S_ISDIR(entry.st_mode) else entry.st_mode & ~0o7222))
            if verify and not stat.S_ISLNK(entry.st_mode) and entry.st_mode & 0o7222:
                raise ValueError("unsealed preparation")
            if stat.S_ISLNK(entry.st_mode):
                add(os.readlink(p))
                if Path(os.readlink(p)).is_absolute() or not p.resolve(strict=True).is_relative_to(folder.resolve()):
                    raise ValueError(f"external link in immutable input: {name}")
            elif stat.S_ISREG(entry.st_mode):
                if digest:
                    with p.open("rb") as stream:
                        digest.update(hashlib.file_digest(stream, "sha256").digest())
                if entry.st_nlink > 1:
                    key = (entry.st_dev, entry.st_ino)
                    first, count = linked.get(key, (p, 0))
                    add(first.relative_to(folder))
                    linked[key] = (first, count + 1)
                elif entry.st_mode & 0o7222:
                    p.chmod(entry.st_mode & 0o555)
            elif not stat.S_ISDIR(entry.st_mode):
                raise ValueError(f"non-private file in immutable input: {name}")
        if not verify:
            os.chmod(base, 0o555)
    for key, (p, count) in linked.items():
        entry = p.lstat()
        if (entry.st_dev, entry.st_ino) != key or entry.st_nlink != count:
            raise ValueError(f"external hard link in immutable input: {p.name}")
        if not verify:
            p.chmod(entry.st_mode & 0o555)
    return digest.hexdigest() if digest else ""


def checkout(work, dest, commit):
    """Share only Git's object database. Give every writer a clean index, sources and output tree."""
    from common import exec as commands, git
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("Private builds require a full commit ID")
    commands.run(["git", "clone", "--quiet", "--shared", "--no-checkout", "--", work, dest])
    git.git(dest, "checkout", "--quiet", "--detach", commit)
    # Private consumers have their own PATH. The parent tree's wrapper is
    # absent here unless installed explicitly (cf186a0a).
    from common import docker_relay, tool_shims
    tool_shims.install_port(dest)
    docker_relay.install(dest)
    for name in ("tmp", "go-build", "npm", "pip", "m2", "gradle"):
        Path(dest, ".cc-cache", name).mkdir(parents=True, exist_ok=True)


def isolate(env, work, dest):
    return {k: v.replace(work, dest) if isinstance(v, str) and not k.startswith("CSF_DEP_") else v
            for k, v in env.items()}


@contextmanager
def workspace(work, env, commit):
    if not commit:
        yield work, env
        return
    dest = tempfile.mkdtemp(prefix="csf-measure-", dir=Path(work).absolute().parent)
    try:
        checkout(work, dest, commit)
        yield dest, isolate(env, work, dest)
    finally:
        fs.remove_tree(dest)


def demand(graph, consumers, name):
    """All prerequisite sets that can still use this producer, including indirect and alone checks."""
    paths = []
    for cid in consumers:
        needs = closure(graph, graph["users"].get(cid, []))
        if name in needs:
            paths.append(tuple(n for n in needs if n != name) +
                         ((".no-replay",) if cid == "spec-conformance" else ()))
    return sorted(set(paths))


def obsolete(folder, paths):
    """Only a published terminal failure can make a branch useless. Missing means still possible."""
    seen = {}
    for path in paths:
        for name in path:
            if name not in seen:
                seen[name] = record(folder, name)
            failure = seen[name]
            if failure.get("ok") is False and not failure.get("pruned"):
                break
        else:
            return {}
    if not paths:
        return {}
    return {"pruned": True, "failedProducer": failure["failedProducer"], "output": failure["output"]}


def no_replay(work, measurement):
    folder = root(work, measurement) / ".no-replay"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "result.json").write_text(json.dumps(dict(ok=False, failedProducer="spec-proof",
                                                       output="Proof did not produce a replay")))


def materialize(work, measurement, graph, name, env, stop, *, consumers=(), run=""):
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
        extra, upstream = environment(work, measurement, graph, node["needs"])
        paths = demand(graph, consumers, name) if not upstream else ()
        pruned = {}
        last_poll = 0.

        def halt():
            nonlocal last_poll
            if why := stop():
                return why
            # seal() also calls this once per directory, sometimes hundreds of thousands of times.
            now = time.monotonic()
            if not pruned and paths and now - last_poll >= 0.25:
                last_poll = now
                pruned.update(obsolete(folder, paths))
            return pruned.get("output", "")

        error = upstream.get("output", "")
        stage = Path(tempfile.mkdtemp(dir=folder))
        try:
            info = dict(ok=False, command=node["command"], seconds=0)
            if not error and not halt():
                key = preparation_key(work, graph, name, env, {p: record(folder, p) for p in node["needs"]})
                info.update(restore(work, name, key, stage, node["required"], halt))
            if not info.get("reused") and not error and not halt():
                output = stage / "files"
                output.mkdir()
                if name == "app":
                    extra.update(node["env"])
                else:
                    extra["CSF_DEP_OUTPUT"] = str(output)
                try:
                    with workspace(work, env, graph["commit"] if name != "app" else "") as (cwd, isolated):
                        if run:
                            capabilities.require_repositories(run, cwd, commands=[node["command"]], repo=work)
                        r = check_execution.execute(check_execution.check_argv(node["command"]), cwd=cwd,
                                                    env={**isolated, **extra}, stall_after_s=tasks.STALL_AFTER_S,
                                                    stop_if=halt)
                        info.update(seconds=r.duration_seconds, exitCode=r.exit_code)
                        if node.get("publish") and r.exit_code == 0 and not (r.stalled or r.limited):
                            # Let unmodified build tools write their normal outputs. Move the verified
                            # directory out before removing the checkout, never traverse a redirected path.
                            src = Path(cwd).resolve() / node["publish"]
                            if src.resolve(strict=True) != src or not src.is_dir() or any(output.iterdir()):
                                raise ValueError(f"Invalid publish directory {node['publish']}")
                            # A source fetcher may already seal its directory. Moving it across
                            # parents updates ".." and needs owner write access until seal() below.
                            src.chmod(src.stat().st_mode | 0o200)
                            src.rename(output)
                    if r.exit_code != 0 or r.stalled or r.limited:
                        error = check_execution.failure_output(r.stdout + r.stderr, True) or f"exit {r.exit_code}"
                    elif name != "app":
                        validate(output, node["required"])
                        digest = seal(output, halt, fingerprint=bool(key))
                        if key:
                            info.update(cacheKey=key, digest=digest, preparedBy=measurement)
                except capabilities.RepositoryPermission as exc:
                    if exc.pending:
                        raise
                    error = str(exc)
                except (OSError, ValueError, RuntimeError) as exc:
                    error = str(exc)
            if stop():
                raise RuntimeError(stop())
            if pruned:
                info.update(pruned)
                fs.remove_tree(str(stage / "files"))
            elif error:
                # Consumers name the original failed step, even across a diamond.
                # Do not turn a skipped producer into another independent repair.
                info.update(upstream or {"failedProducer": name, "output": f"Preparation {name} failed: {error}"[:2400]})
            else:
                info["ok"] = True
            (stage / "result.json").write_text(json.dumps(info))
            stage.rename(folder / name)
            return info
        finally:
            fs.remove_tree(str(stage))


def structured_tasks(steps, needs, *, fork_prefix=None, exact=False):
    """Compile a dependency order into sequences of tasks and matched, nested fork/join pairs.

    Pairs alone cannot express dependencies that cross: there a task also waits for some it does not need. With
    `exact`, a branch in such a place starts with a join that waits for just what the branch needs."""
    ancestors = {}
    for ref in TopologicalSorter(needs).static_order():
        ancestors[ref] = set(needs[ref])
        for parent in needs[ref]:
            ancestors[ref].update(ancestors[parent])

    def related(a, b):
        return a in ancestors[b] or b in ancestors[a]

    def components(refs, *, comparable):
        # Disconnected dependency components are parallel. Disconnected components of the
        # opposite relation are sequential blocks (every task of one precedes every task of the next).
        remaining = dict.fromkeys(refs)
        groups = []
        while remaining:
            first = next(iter(remaining))
            del remaining[first]
            group = [first]
            for ref in group:
                neighbors = [r for r in remaining if related(ref, r) == comparable]
                for r in neighbors:
                    del remaining[r]
                group.extend(neighbors)
            groups.append(group)
        return groups

    serial = 0
    def fork(peers, done):
        nonlocal serial
        serial += 1
        tag = "inputs_and_checks" if serial == 1 else f"parallel_{serial}"
        if fork_prefix:
            tag = f"{fork_prefix}_{serial}"
        branches = [emit(g, done) for g in peers]
        return [dict(name="fork", type="FORK_JOIN", taskReferenceName=tag, forkTasks=branches),
                dict(name="join", type="JOIN", taskReferenceName=tag + "_join", joinMode="SYNC",
                     joinOn=[b[-1]["taskReferenceName"] for b in branches])]

    def emit(refs, done=frozenset()):
        nonlocal serial
        waits = set.intersection(*(ancestors[r] for r in refs)) - done if exact else ()
        if waits:
            serial += 1
            ends = sorted(w for w in waits if not any(w in ancestors[x] for x in waits))
            return [dict(name="join", type="JOIN", taskReferenceName=f"wait_{serial}", joinMode="SYNC",
                         joinOn=[steps[w]["taskReferenceName"] for w in ends]), *emit(refs, done | waits)]
        if len(refs) == 1:
            return [steps[refs[0]]]
        peers = components(refs, comparable=True)
        if len(peers) > 1:
            return fork(peers, done)
        blocks = components(refs, comparable=False)
        if len(blocks) == 1:
            # A crossing DAG has no exact nested representation. Synchronize the ready tasks
            # in this connected block only. Independent outer branches continue alongside it.
            pending = set(refs)
            ready = [r for r in refs if ancestors[r].isdisjoint(pending)]
            pending.difference_update(ready)
            if exact:
                return fork([[r] for r in ready] + components([r for r in refs if r in pending], comparable=True), done)
            blocks = [ready, [r for r in refs if r in pending]]
        else:
            blocks.sort(key=lambda g: len(ancestors[g[0]].intersection(refs) - set(g)))
        result = []
        for block in blocks:
            result += emit(block, done)
            done = done | set(block)
        return result
    return emit(list(steps)) if steps else []


def compile_fork(work, measurement, graph, grouped, alone):
    """Each FORK_JOIN branch waits only for the producers and writers it actually needs."""
    from swarm import spec_replay, verify
    steps, prerequisites, outputs = {}, {}, {}
    values = {"workdir": work, "measurement": measurement}
    shared = {k: "${workflow.input." + k + "}" for k in values}
    users = graph["users"]
    ids = [c["id"] for g in grouped for c in g["checks"]] + [c["id"] for c in alone]
    if any(g.get("spec") for g in grouped):
        ids.append("spec-conformance")
    consumers = {}
    for cid in ids:
        for name in closure(graph, users.get(cid, [])):
            consumers.setdefault(name, []).append(cid)
    due = [n for n in graph["order"] if n in consumers]
    folder = root(work, measurement)

    def branch(ref, group, needs, *, result=False, task=None, inputs=None):
        if task is None:
            key = "e" + str(len(steps))
            values[key] = verify.transport_group(group)
            inputs = {**shared, "group": "${workflow.input." + key + "}"}
            task = dict(name="check_run", type="SIMPLE", taskReferenceName=ref)
        steps[ref] = {**task, "inputParameters": inputs}
        prerequisites[ref] = needs
        if result:
            outputs[ref] = "${" + ref + ".output}"

    pending = {n for n in due if not record(folder, n)}

    def refs(names):
        return ["prepare_" + n for n in names if n in pending]

    for name in due:
        if name in pending:
            branch("prepare_" + name, {"prepare": name, "consumers": consumers[name]},
                   refs(graph["nodes"][name]["needs"]))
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
    tasks = structured_tasks(steps, prerequisites)
    if not tasks:
        return [], {}
    definition = dict(name="measure_graph", version=1, schemaVersion=2, tasks=tasks, outputParameters=outputs)
    ref = "measurement_graph"
    return [dict(name="measure_graph", type="SUB_WORKFLOW", taskReferenceName=ref,
                 subWorkflowParam=dict(name="measure_graph", workflowDefinition=definition))], {ref: values}

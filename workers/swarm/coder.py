"""Bind item-owned checks to the revision reviewed and handed to Git."""
import json
from pathlib import Path

from conductor.client.worker.worker_task import worker_task

from common import blackboard, capabilities, git, measure_plan, round_graph
from common.results import fail, ok
from swarm import spec, verify

PROOF_KIND = "swarm_coder_check"


def check_set(work, item, run):
    from swarm import fix_targets
    item = dict(item, workstreamChecks=True)
    if (Path(work) / fix_targets.REPAIR_MARKER).is_file():
        return fix_targets.for_items(work, [item], run)
    # ea069217 fixed registration and owned five existing regression checks.
    # Selectors override the named fixes only. Every other assignment still runs.
    targeted = {c["id"]: c for c in fix_targets.for_items(work, [item], run)} if item.get("fixes") else {}
    names = _names(item)
    return [targeted.get(c["id"], c) for c in spec.read_checks(work)
            if c["id"] in names and spec.build_runs(work, c)]


def _dependencies(edges, owner):
    visited, pending = set(), [owner]
    while pending:
        name = pending.pop()
        if name not in visited:
            visited.add(name)
            pending.extend(edges.get(name) or [])
    return visited


def _integration_inputs(work, group, tree):
    """A terminal project suite also reads the scaffold's existing application
    sources. In 8a068b22 its wiring included consumers of a removed module
    outside the original file list. Never expose edits from a parallel owner,
    new unassigned files, build settings or test runner configuration.
    """
    from common import app_templates, context_pack
    from swarm import tasks
    item = group["workstream"]
    if item.get("kind") != "integration" or not item.get("dependsOn"):
        return set()
    if not any(c.get("projectTests") and c["id"] in _names(item) for c in spec.read_checks(work)):
        return set()
    template = app_templates.in_tree(work)
    layout = template.get("layout", {})
    if not layout:
        return set()
    rounds = blackboard.read_facts(group["run"], kind=tasks.ROUND_KIND)
    original = next((r["data"]["deps"] for r in rounds if r["data"].get("compiled")), {})
    if _dependencies(original, item["id"]) != set(original):
        return set()
    raw = git.git(work, "diff", "--raw", "--no-abbrev", "-z", "--no-renames", "--diff-filter=MD",
                  group["baseTree"], tree).stdout.split("\0")
    changed = {path: meta.split() for meta, path in zip(raw[::2], raw[1::2])}
    eligible = {p for p in changed if "/" in p and not any(s.startswith(".") for s in p.split("/"))
                and ".config." not in p and git.is_vetted_change_path(p) and not Path(work, p).is_symlink()}
    sources = {p for p in eligible if p.rsplit(".", 1)[-1] in context_pack._SOURCE}
    paths = {p for p in sources if git.within_write_roots(p, layout)}
    # Layout is documentation, not an inventory. In 182286dc it named
    # NoteForm.tsx but omitted its shipped test. Reintroducing the deleted
    # test in every new snapshot made the integration failure permanent.
    # Only carry additional deletions of pristine, version-matched starter
    # sources and workflow definitions. Never infer ownership of new files.
    removed = {p for p in eligible - paths if changed[p][-1] == "D" and changed[p][0].startswith(":100")
               and (p in sources or (p.startswith("workflows/") and p.endswith(".json")
                                     and git.within_write_roots(p, layout)))}
    if not removed:
        return paths
    starter = app_templates.catalog().get(template.get("id"))
    if not starter or app_templates.digest(starter) != template.get("digest"):
        return paths
    root = Path(starter["_dir"], "scaffold").resolve()
    for path in removed:
        source = root / path
        if source.resolve() != source or not source.is_file():
            continue
        original = changed[path][2]
        if git.git(work, "hash-object", "--no-filters", str(source)).stdout.strip() == original:
            paths.add(path)
    return paths


def _snapshot(work, group):
    # An unrelated branch can write the shared tree while this check runs. The
    # isolated checkout and its evidence must identify the very same Git object.
    candidate = tree = git.working_tree(work)
    if not tree:
        raise ValueError("Could not snapshot the candidate for its workstream")
    tree = _project_check_tree(work, group, candidate)
    commit = git.git(work, "commit-tree", tree, "-p", git.head(work), "-m", "Workstream check snapshot").stdout.strip()
    return tree, commit, candidate


def _project_check_tree(work, group, candidate):
    tree = candidate
    if group.get("baseTree"):
        # A running graph may have been compiled before command inputs were
        # checked. Preserve the declared fixture in every test of this owner.
        item = group["workstream"]
        paths = set(group["inputPaths"]) | _integration_inputs(work, group, tree)
        paths.update(granted_files(work, group["run"], item["id"], include_inputs=True))
        for check in spec.read_checks(work):
            if check["id"] in _names(item):
                for value in _file_arguments(check):
                    path = Path(work).resolve() / value
                    if path.is_file() and path.resolve() == path.absolute():
                        paths.add(value)
        group["inputPaths"] = sorted(paths)
        tree = projected_tree(work, group["baseTree"], tree, group["inputPaths"])
    return tree


def prepare(work, group, scope, env, stop):
    from swarm import measure_graph
    tree, commit, _ = _snapshot(work, group)
    name = group["producer"]
    graph = dict(group["buildGraph"], commit=commit)
    output = measure_graph.materialize(work, scope, graph, name, env, stop, run=group["run"])
    return {**output, "scope": scope, "tree": tree, "commit": commit}


def release_inputs(work, prepared):
    from common import fs
    from swarm import measure_graph
    for build in prepared.values():
        if build.get("scope"):
            fs.remove_tree(str(measure_graph.root(work, build["scope"])))


def _install_stamp(source, locked):
    """An installed manifest alone survived loss of every runner in 9962c965."""
    import os
    index = source / ".package-lock.json"
    if source.is_symlink() or index.is_symlink() or not index.is_file():
        return None
    try:
        stamp = index.read_bytes()
        installed = json.loads(stamp)["packages"]
        if not installed or any(k not in locked or v.get("link") or
                                any(v.get(f) != locked[k].get(f) for f in ("integrity", "version"))
                                for k, v in installed.items()):
            return None
        for kind in ("dependencies", "devDependencies"):
            for name in locked[""].get(kind, {}):
                key = "node_modules/" + name
                if key not in installed:
                    if locked.get(key, {}).get("optional"):
                        continue
                    return None
                for executable in locked[key].get("bin", {}):
                    if not executable or Path(executable).name != executable:
                        return None
                    entry = source / ".bin" / executable
                    if (not entry.resolve().is_relative_to(source.resolve()) or not entry.is_file()
                            or not os.access(entry, os.X_OK)):
                        return None
        return stamp
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _cached_packages(work, snapshot, locked, scratch, run):
    """Restore an immutable npm install once per lockfile on a cold checkout.

    The follow-up in 62106132 had no ignored node_modules. Its isolated
    npx invocations each fetched a different runner from the locked version.
    Use only locked integrity-checked packages, with lifecycle scripts
    disabled, outside the checkout. Never follow repository npm settings.
    """
    import hashlib
    import tempfile
    from swarm import measure_graph
    cache = measure_graph._cache(work)
    if not cache or not locked or any(
            not k.startswith("node_modules/") or ".." in Path(k).parts or v.get("link")
            or not str(v.get("resolved", "")).startswith("https://registry.npmjs.org/")
            or not str(v.get("integrity", "")).startswith("sha512-")
            for k, v in locked.items() if k):
        return None
    inputs = {p: Path(snapshot, p).read_bytes() for p in ("package.json", "package-lock.json")}
    key = hashlib.sha256(b"\0".join(inputs.values())).hexdigest()
    slot = cache / (".npm-" + key)
    with git._repo_lock(work):
        if slot.is_symlink():
            return None
        if _install_stamp(slot, locked):
            return slot
        cache.mkdir(mode=0o700, exist_ok=True)
        # Never change a damaged cache while another reader may be copying it.
        # A clean install in this check's scratch space is private to the check.
        stage = scratch.enter_context(tempfile.TemporaryDirectory(dir=cache))
        for p, data in inputs.items():
            Path(stage, p).write_bytes(data)
        _npm_restore(stage, run, work, ["ci"])
        fresh = Path(stage, "node_modules")
        if not _install_stamp(fresh, locked):
            return None
        if slot.exists():
            return fresh
        fresh.rename(slot)
        return slot


def npm_prefix(command):
    """The package directory an npm command targets, relative to the checkout.

    The springboot template's web checks run `npm --prefix web test`. Their
    dependencies live in web/, so restoring only a root package.json left every
    isolated run without vitest (exit 127) and the item spent all its attempts.
    """
    from common import check_execution
    try:
        argv = check_execution.check_argv(command)
    except ValueError:
        return ""
    if not argv or Path(argv[0]).name not in ("npm", "npx"):
        return ""
    for n, arg in enumerate(argv[1:], 1):
        value = arg.split("=", 1)[1] if arg.startswith("--prefix=") else (
            argv[n + 1] if arg == "--prefix" and n + 1 < len(argv) else None)
        if value is not None:
            path = Path(value)
            if path.is_absolute() or ".." in path.parts:
                return ""
            return "" if str(path) == "." else str(path)
    return ""


def npm_check(root, command):
    from common import check_execution
    try:
        launcher = Path(check_execution.check_argv(command)[0]).name
    except (ValueError, IndexError):
        return False
    return launcher in ("npm", "npx", "node") and _npm_project(Path(root, npm_prefix(command)))


def _npm_project(root):
    """Only npm can resolve these manifests. Respect other package managers' inputs."""
    root = Path(root)
    manifest = root / "package.json"
    if not manifest.is_file() or manifest.is_symlink():
        return False
    if any((root / name).exists() for name in ("yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb", "npm-shrinkwrap.json")):
        return False
    try:
        package = json.loads(manifest.read_text())
        manager = package.get("packageManager", "npm")
        if not isinstance(manager, str) or manager.split("@")[0] != "npm":
            return False
        # A standalone Node script with no dependency graph needs no lock.
        return any(package.get(k) for k in ("workspaces", "dependencies", "devDependencies",
                                             "optionalDependencies", "peerDependencies"))
    except (OSError, ValueError, AttributeError):
        return False


class DependencyError(ValueError):
    """A dependency could not be prepared before the test started."""


def _npm_restore(folder, run, work, args):
    import os
    from common import csf_home, exec as commands
    capabilities.require_repositories(run, work, hosts={"registry.npmjs.org"})
    env = {"PATH": os.environ["PATH"], "HOME": str(Path.home()), "NPM_CONFIG_USERCONFIG": os.devnull,
           "NPM_CONFIG_CACHE": csf_home.cache("npm"),
           "NPM_CONFIG_GLOBALCONFIG": str(Path(folder, "empty-config"))}
    flags = ["--prefer-offline", "--registry=https://registry.npmjs.org", "--ignore-scripts",
             "--include=dev", "--no-audit", "--no-fund"]
    result = commands.run(["npm", *args, *flags], cwd=folder, env=env, clean_env=True, check=False)
    if result.code:
        reason = result.stderr or result.stdout or "npm resolution failed"
        raise DependencyError(f"npm {args[0]} failed during dependency restore: {reason[-1800:]}")


def _workspace_packages(snapshot, locked, run, *, resolve_only=False, work=None):
    """Recreate npm's relative workspace links inside the isolated checkout.

    A symlink to a workspace cannot safely travel through the ordinary
    node_modules cache. Stage only locked registry packages and manifests,
    without .npmrc, install scripts or links back into an owner's checkout.
    """
    import os
    import re
    import tempfile
    root = Path(snapshot).resolve()
    links = {k: v.get("resolved") for k, v in locked.items() if v.get("link")}
    manifests = {"package.json"}
    if locked:
        manifests.add("package-lock.json")
    modules = {"node_modules"}
    # Include the branch's own new workspace even when the initial shared
    # lock was written before that branch existed. Resolve only registry
    # ranges, never arbitrary filesystem, URL or git dependencies.
    manifest = json.loads((root / "package.json").read_text())
    workspaces = manifest.get("workspaces", [])
    if isinstance(workspaces, dict):
        workspaces = workspaces.get("packages", [])
    new = set() if locked else {"package.json"}
    incomplete = set()
    for pattern in workspaces:
        if not re.fullmatch(r"[\w@*/.-]+", pattern) or ".." in Path(pattern).parts or pattern.startswith("/"):
            return
        for path in root.glob(pattern.rstrip("/") + "/package.json"):
            name = path.parent.relative_to(root).as_posix()
            if path.resolve() != path or "node_modules" in path.parts:
                return
            if name not in locked:
                new.add(name + "/package.json")
            manifests.add(name + "/package.json")
            modules.add(name + "/node_modules")
    for key, package in locked.items():
        if not key:
            continue
        if Path(key).is_absolute() or ".." in Path(key).parts or Path(key).as_posix() != key:
            return
        if key in links:
            if not key.startswith("node_modules/") or links[key] not in locked or not links[key]:
                return
        elif key in links.values():
            if "node_modules" in Path(key).parts or not package.get("name"):
                return
            # The shared lock can describe a sibling outside this projection.
            # Leave it absent. npm installs the workspace subset it can see.
            if not (root / key / "package.json").exists():
                continue
            manifests.add(key + "/package.json")
            modules.add(key + "/node_modules")
        elif ("node_modules" in Path(key).parts and not package.get("resolved")
              and not package.get("integrity") and package.get("version")):
            # npm can omit registry metadata when it sees preinstalled modules.
            # Re-resolve in scratch and verify every retained pin before installing.
            incomplete.add(key)
            new.add("package-lock.json")
        elif ("node_modules" not in Path(key).parts or
              not str(package.get("resolved", "")).startswith("https://registry.npmjs.org/") or
              not str(package.get("integrity", "")).startswith("sha512-")):
            return
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        tmp = str(Path(tmp).resolve())
        for name in manifests:
            source, dest = root / name, Path(tmp, name)
            if source.resolve() != source or not source.is_file():
                return
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(source.read_bytes())
        for name in manifests - {"package-lock.json"}:
            package = json.loads(Path(tmp, name).read_text())
            for field in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                if any(not re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", dep)
                       or not re.fullmatch(r"[\w.*^~<>=| +\-]+", version)
                       for dep, version in package.get(field, {}).items()):
                    return
            if package.get("overrides"):
                return
        if new:
            # Never change the user's lockfile or silently upgrade an
            # existing package to accommodate a newly projected workspace.
            # Resolve each distinct projection once per run. Keep the resulting
            # lock outside the checkout so a sibling cannot replace the resolution.
            from contextlib import nullcontext
            from common.execution import record, digest
            key = digest({name: Path(tmp, name).read_text() for name in manifests})
            with (record(run, ["npm-resolution", key]) if run else nullcontext({})) as receipt:
                lockfile = Path(tmp, "package-lock.json")
                if receipt.get("lock"):
                    lockfile.write_text(receipt["lock"])
                else:
                    if incomplete:
                        data = json.loads(lockfile.read_text())
                        for path in incomplete:
                            del data["packages"][path]
                        lockfile.write_text(json.dumps(data))
                    _npm_restore(tmp, run, work or snapshot, ["install", "--package-lock-only"])
                packages = json.loads(Path(tmp, "package-lock.json").read_text())["packages"]
                for key, package in packages.items():
                    if "node_modules" not in Path(key).parts:
                        continue
                    if package.get("link"):
                        if package.get("resolved", "") + "/package.json" not in manifests:
                            return
                        links[key] = package["resolved"]
                    elif (not str(package.get("resolved", "")).startswith("https://registry.npmjs.org/")
                          or not str(package.get("integrity", "")).startswith("sha512-")
                          or (key in locked and package.get("version") != locked[key].get("version"))
                          or (key in locked and key not in incomplete and package.get("integrity") != locked[key].get("integrity"))):
                        raise DependencyError(f"Cannot verify locked registry package {key}. Regenerate package-lock.json.")
                receipt["lock"] = lockfile.read_text()
                if resolve_only:
                    return receipt["lock"]
        _npm_restore(tmp, run, work or snapshot, ["ci"])
        for key, target in links.items():
            link = Path(tmp, key)
            if target + "/package.json" not in manifests and not os.path.lexists(link):
                continue
            if not link.is_symlink() or os.path.isabs(os.readlink(link)) or link.resolve() != Path(tmp, target):
                return
        for name in modules:
            src, dst = Path(tmp, name), root / name
            if src.is_dir() and not src.is_symlink() and not os.path.lexists(dst):
                src.rename(dst)
        return sorted(new)


def _installed_packages(work, snapshot, run="", *, npm=False, prefix=""):
    """Install a matching dependency set and report any provisional manifests.

    The scaffold already installed it. A clean Git checkout in 156bac63 made npx
    fetch a different Vitest which could not resolve the project's own imports.
    Never link to the mutable worktree or carry its compiled application output.
    """
    import os
    import sys
    from common import exec as commands, fs
    # The package may live below the checkout (npm --prefix). The cache and
    # repository lock still belong to the checkout itself.
    owner, project = Path(work, prefix), Path(snapshot, prefix)
    source, dest = owner / "node_modules", project / "node_modules"
    if source.is_symlink() or os.path.lexists(dest):
        return
    try:
        files = ("package.json", "package-lock.json")
        if any(Path(base, name).is_symlink() for base in (owner, project) for name in files):
            return
        if not Path(project, "package-lock.json").exists():
            if npm:
                return _workspace_packages(project, {}, run, work=work)
            return
        locked = json.loads(Path(project, "package-lock.json").read_text())["packages"]
        manifest = json.loads(Path(project, "package.json").read_text())
        if any(manifest.get(k) != locked[""].get(k) for k in ("dependencies", "devDependencies", "optionalDependencies")):
            return
        if manifest.get("workspaces") or (npm and not _install_stamp(source, locked)):
            return _workspace_packages(project, locked, run, work=work)
        # A script-only edit in 230e38bb did not change the dependency graph.
        # The lock must still match byte for byte, including transitive packages.
        same_lock = (Path(owner, files[1]).is_file() and
                     Path(project, files[1]).read_bytes() == Path(owner, files[1]).read_bytes())
    except (capabilities.RepositoryPermission, DependencyError):
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    from contextlib import ExitStack
    with ExitStack() as scratch:
        stamp = _install_stamp(source, locked) if same_lock else None
        if not stamp:
            source = _cached_packages(work, project, locked, scratch, run)
            if not source or not (stamp := _install_stamp(source, locked)):
                return
        args = ["cp", "-c", "-R"] if sys.platform == "darwin" else ["cp", "-R", "--reflink=auto"]
        commands.run([*args, str(source), str(dest)])
    if _install_stamp(dest, locked) != stamp:
        fs.remove_tree(str(dest))
        raise ValueError("Installed dependencies changed during snapshot")
    for root, dirs, files in os.walk(dest):
        for name in dirs + files:
            path = Path(root, name)
            if path.is_symlink() and not path.resolve().is_relative_to(dest.resolve()):
                fs.remove_tree(str(dest))
                return


def run_check_group(work, group, env, stop_if):
    check, = group["checks"]
    item = group["workstream"]
    run = group["run"]
    tree, commit, candidate = _snapshot(work, group)
    from swarm import coder_recovery
    # Account for each obligation independently. Replaying the same release
    # after a grant must not re-execute a sibling with valid evidence.
    if (item.get("coderSinglePass") or item.get("coderLocalLoop")) and group.get("baseTree"):
        with coder_recovery.check_receipt(work, group, tree) as receipt:
            if "result" in receipt:
                row = {**receipt["result"], "n": check["n"], "reused": True, "seconds": 0}
                if row.get("validOn") == tree:
                    blackboard.post_fact(run, "harness", PROOF_KIND, row)
                return [row]
            rows = _execute_group(work, group, env, stop_if, tree, commit, candidate)
            receipt["result"] = rows[0]
            return rows
    return _execute_group(work, group, env, stop_if, tree, commit, candidate)


def _execute_group(work, group, env, stop_if, tree, commit, candidate):
    from swarm import fix_targets, measure
    check, = group["checks"]
    item, run = group["workstream"], group["run"]
    for name, build in (group.get("prepared") or {}).items():
        # Inputs and tests refer to exactly the same projected source tree. Each attempt
        # has its own producer task id so a failed build cannot leak into a correction.
        extra, reason = measure.measure_graph.environment(work, build["scope"], group["buildGraph"], [name])
        if build.get("tree") != tree:
            reason = {"failedProducer": name, "output": "Candidate changed after shared preparation"}
        if reason:
            row = measure.measure_graph.blocked(check, reason)
            result = {**row, "id": check["id"], "command": check["command"], "item": item["id"],
                      "baseTree": group.get("baseTree"), "inputPaths": group.get("inputPaths"),
                      "ranOn": tree, "n": check["n"]}
            blackboard.post_fact(run, "harness", PROOF_KIND, result)
            return [result]
        env.update(extra)
    with measure.measure_graph.workspace(work, env, commit) as (snapshot, isolated):
        npm = npm_check(snapshot, check.get("command", ""))
        prefix = npm_prefix(check.get("command", "")) if npm else ""
        temporary = None
        problem = ""
        try:
            capabilities.require_repositories(run, snapshot, commands=[check["command"]], repo=work)
            temporary = _installed_packages(work, snapshot, run, npm=npm, prefix=prefix)
        except capabilities.RepositoryPermission as exc:
            if exc.pending:
                raise
            problem = str(exc)
        except DependencyError as exc:
            problem = str(exc)
        if (Path(work) / fix_targets.REPAIR_MARKER).is_file():
            marker = Path(snapshot) / fix_targets.REPAIR_MARKER
            marker.parent.mkdir(exist_ok=True)
            marker.touch()
        commands = {c["id"]: c for c in check_set(snapshot, item, run)}
        selected = commands.get(check["id"])
        if selected is None:
            row = {"id": check["id"], "command": check["command"], "exitCode": None, "seconds": 0,
                   "invalidCheck": True, "outcome": "INVALID_CHECK", "output": "Check is absent from the candidate"}
        elif problem or (npm and temporary is None and not Path(snapshot, prefix, "node_modules").is_dir()):
            # Never let npx switch to a cached or downloaded unpinned runner.
            from common import check_outcomes
            row = check_outcomes.annotate(dict(id=check["id"], command=selected["command"],
                fixTarget=bool(selected.get("fixTarget")), exitCode=None, seconds=0, dependencyBlocked=True,
                output=problem or "Could not verify npm manifests and locked packages. The command did not run."))
        else:
            if npm:
                isolated = {**isolated, "npm_config_yes": "false", "npm_config_prefer_offline": "true",
                            "npm_config_cache": str(Path(snapshot, ".cc-cache", "npm"))}
            row = measure.run_one(snapshot, tree, isolated, selected, alone=bool(group.get("alone")), stop_if=stop_if)
    if stop_if and stop_if():
        raise RuntimeError("Workstream check attempt ended")
    result = {**row, "ranOn": tree, "n": check["n"]}
    if temporary:
        # A branch can exercise behavior before the lockfile owner sees all
        # manifests. Never certify that temporary installation for delivery.
        result["unlockedWorkspaces"] = temporary
    if group.get("baseTree"):
        result.update(baseTree=group["baseTree"], inputPaths=group["inputPaths"], item=item["id"])
        if result.get("exitCode") != 0 and candidate != tree:
            # 9962c965 saw a sibling's new test doubles in its editor and
            # twice expected them in an isolated HTTP check. Compare the two
            # immutable snapshots, never a moving checkout after the failure.
            changed = git.git(work, "diff", "--name-only", "--no-renames", "-z", tree, candidate).stdout.split("\0")
            result["excludedChanges"] = [p for p in changed if p and _application_file(work, p)]
    blackboard.post_fact(run, "harness", PROOF_KIND, result)
    return [result]


@worker_task(task_definition_name="swarm_coder_evidence")
def swarm_coder_evidence(task):
    from swarm import coder_recovery, tasks
    i = task.input_data
    try:
        work, run = i["workdir"], i["runId"]
        facts = blackboard.read_facts(run, kind=PROOF_KIND)
        if i.get("baseTree"):
            # Match the branch to what owners tested. A shell edit outside the
            # graph (8a068b22, vitest.config.ts) must not enter the handoff.
            # Leave unrelated working files untouched.
            inputs = sorted({p for f in facts if f["data"].get("baseTree") == i["baseTree"]
                             for p in f["data"].get("inputPaths", [])})
            # Setup and wiring may have no local test. Include only their
            # declared paths, even on a failed handoff with no check receipts.
            inputs = sorted(set(inputs).union(i.get("handoffPaths") or []))
            candidate = git.working_tree(work)
            if not candidate or not inputs:
                raise ValueError("No tested workstream inputs for the revision")
            reviewed = projected_tree(work, i["baseTree"], candidate, inputs)
            git.git(work, "read-tree", reviewed)
        else:
            git.stage_all(work)
        if git.git(work, "diff", "--cached", "--quiet", check=False).code:
            git.git(work, "commit", "--quiet", "--no-verify", "-m", f"Workstream revision {i['round']}")
        commit = git.head(work)
        tree = git.git(work, "rev-parse", commit + "^{tree}").stdout.strip()
        checks = {c["id"]: c for c in spec.read_checks(work) if spec.build_runs(work, c)}
        recorded, last = {}, {}
        for fact in facts:
            row = fact["data"]
            cid = row["id"]
            last[cid] = row
            expected_tree = tree
            if i.get("baseTree") and row.get("baseTree") == i["baseTree"] and row.get("inputPaths"):
                expected_tree = projected_tree(work, i["baseTree"], tree, row["inputPaths"])
            if cid in checks and coder_recovery.matches_tree(work, checks[cid], row, expected_tree):
                expected = checks[cid]
                if row["command"] == expected["command"] or (row.get("fixTarget") and row["command"] == expected.get("fixCommand")):
                    recorded[cid] = row
        required = (i.get("contract") or {}).get("requiredChecks") or []
        needed, _, _ = verify.evidence(work, run, list(recorded.values()), i.get("plannedChecks"), required)
        pending = set(i.get("pendingIntegration") or [])
        needed = [cid for cid in needed if cid not in pending]
        rows = [recorded.get(cid) or measure_plan.unmeasured(
            checks.get(cid, {"id": cid, "command": ""}), "Missing workstream evidence for the candidate tree") for cid in needed]
        # Let the architect route a correction to the producer of the stale
        # evidence, even if another owner was the last one to touch the file.
        for row in rows:
            prior = last.get(row["id"], {})
            if row["id"] not in recorded and prior.get("item"):
                row["item"] = prior["item"]
                row["output"] += f". Request the correction from workstream {prior['item']}."
        tasks._remember_measurement(work, tree, rows)
        result = tasks.measured_output(rows, tree=tree, commit=commit)
        reports = i.get("reports") or []
        if i.get("itemIds"):
            reports = [f["data"] for f in blackboard.read_facts(run, kind=tasks.REPORT_KIND)
                       if f["data"].get("item") in i["itemIds"]]
        if i.get("singlePass"):
            reports = [r for r in reports if int(r.get("round", 0)) == int(i["round"])]
        # Historical graphs can have several reports per owner.
        latest = {r["item"]: r for r in reports if r.get("item") and r["item"] != "harness"}
        accepted = bool(latest) and all(r.get("accepted") is True for r in latest.values())
        result["reds"] = [r["id"] for r in rows if r.get("exitCode") != 0]
        result["allGreen"] = accepted and (bool(result["allGreen"] and rows) or bool(pending and not rows))
        result["reports"] = list(latest.values())
        result["workstreamIds"] = i.get("workstreamIds") or i.get("itemIds") or list(latest)
        deferred = [name for name, r in latest.items() if r.get("status") == "deferred"]
        result["deferred"] = deferred
        result["unlockedWorkspaces"] = []
        result["missing"] = [cid for cid in needed if cid not in recorded]
        # A dependent can legitimately update a lockfile after its producer
        # passed. Carry the missing obligations across the architect boundary
        # without interpreting the reviewer's prose as authority to recode.
        with coder_recovery.record(run, ["revision", i["round"]]) as receipt:
            receipt["missing"] = result["missing"]
            receipt["deferred"] = deferred
            receipt["failed"] = [name for name, r in latest.items() if not r.get("accepted") and name not in deferred]
        if i.get("itemIds"):
            result["allGreen"] &= set(latest) == set(i["itemIds"])
        result["reviewReason"] = "Review workstream results and name only remaining work."
        if deferred:
            result["reviewReason"] += (" Correct prerequisites first. These downstream owners did not run "
                                       "and resume automatically after their inputs pass: " + ", ".join(deferred))
        unlocked = sorted({path for row in rows for path in row.get("unlockedWorkspaces", [])})
        if unlocked:
            result["allGreen"] = False
            result["unlockedWorkspaces"] = unlocked
            result["reviewReason"] = (
                "The isolated checks needed a temporary dependency lock. The committed package-lock.json "
                "does not cover these workspace manifests: " + ", ".join(unlocked) + ". "
                "Assign the package-lock.json owner the correction to synchronize the lockfile with all "
                "workspace manifests. Preserve implementation and tests. Dependents recheck automatically.")
        return ok(task, result)
    except Exception as exc:
        return fail(task, "swarm_coder_evidence", exc)


def _names(item):
    return set(item.get("checks") or ()) | set(item.get("fixes") or ())


def _file_arguments(check):
    """Literal project paths to inputs such as the missing smoke example in c2b2ed42."""
    import re
    from common import check_execution
    try:
        argv = check_execution.check_argv(check["command"])
    except ValueError:
        return []
    # npm resolves a script's file arguments in the package directory (--prefix).
    prefix = npm_prefix(check["command"])
    skip = {prefix, "--prefix=" + prefix} if prefix else set()
    return [str(Path(prefix, arg.removeprefix("./"))) for arg in argv[1:]
            if arg not in skip and re.fullmatch(r"(?:\./)?(?:[\w-][\w.-]*/)+[\w-][\w.-]*\.\w+", arg)
            and not arg.startswith(("target/", "node_modules/", "build/", "dist/"))]


def _paths(item, checks, inherited=()):
    from swarm import team
    paths = set(team.owns(item))
    # A check may reference a manifest supplied by a prerequisite. Read it from
    # the projected tree without granting the consumer ownership of that file.
    # A check's directory whose files prerequisites supply stays theirs: the task that
    # completes a workstream runs its suite over the files its tasks wrote.
    paths.update(c["file"] for c in checks if c.get("file") and c["id"] in _names(item)
                 and c["id"] not in item.get("retainedChecks", [])
                 and not any(c["file"] == p or c["file"].startswith(p + "/") or p.startswith(c["file"] + "/")
                             for p in inherited))
    for path in paths:
        parts = Path(path).parts
        if (not parts or Path(path).is_absolute() or ".." in parts or parts[0] in
                (".git", ".cc-cache", ".cc-worktrees") or (parts[0] == ".cc" and
                (len(parts) == 1 or parts[1] in ("spec", "openspec"))) or any(x in path for x in "*?:")):
            raise ValueError(f"Invalid ownership path {path!r}")
    return sorted(paths)


def _ownership(items, checks):
    """Use identical literal write roots for validation, worker grants and test snapshots."""
    from graphlib import TopologicalSorter
    by_id = {item["id"]: item for item in items}
    deps = {name: set(item.get("dependsOn") or []) for name, item in by_id.items()}
    roots, paths = {}, {}
    for name in TopologicalSorter(deps).static_order():
        inherited = set().union(*(paths[p] for p in deps[name]))
        roots[name] = _paths(by_id[name], checks, inherited)
        paths[name] = sorted(inherited.union(roots[name]))
    return roots, paths


def _build_graph(work, checks, plan):
    from swarm import measure_graph
    builds = plan.get("sharedBuilds") or []
    for build in builds:
        names = set(build["consumers"])
        if not build["required"] or not names or not any(names <= _names(it) for it in plan["items"]):
            raise ValueError("A shared build needs required outputs and consumers in one workstream")
    return measure_graph.declarations(work, checks, {"dependencies": builds})


def plan_problems(plan, checks, work):
    from swarm.coder_graph import compile_graph
    from swarm import coder_plan, fix_targets
    repair = (Path(work) / fix_targets.REPAIR_MARKER).is_file()
    items = plan.get("items") or []
    required = {c["id"] for c in checks if spec.build_runs(work, c)}
    from common import check_execution
    problems = coder_plan.assignment_issues(items, work, checks)
    assigned, owners, streams = set(), {}, []
    for n, item in enumerate(items):
        names = _names(item)
        if repair and names.difference(item.get("fixes") or []):
            problems.append(f"{item['id']}: in a targeted repair list every assigned check ID in fixes "
                            "and give it a direct test selector in fixCommand.")
        if assigned & names:
            problems.append(f"Checks with multiple owners: {sorted(assigned & names)}")
        assigned.update(names)
        streams.append(dict(id=item["id"], dependsOn=item.get("dependsOn") or [],
                            tasks=[dict(type="SIMPLE", taskReferenceName=f"stream_{n}")]))
    project = plan.get("projectTests") or {}
    command = str(project.get("command") or "").strip()
    if project.get("wanted") and command and command not in {
            str(c.get("command") or "").strip() for c in checks if c.get("projectTests")}:
        problems.append("Assign the exact projectTests.command to a workstream that owns its inputs. "
                        "For combined tests use the existing integration owner when the integration requires them.")
    if assigned != required:
        problems.append(f"Unassigned build checks: {sorted(required - assigned)}. "
                        f"Assignments without a build check: {sorted(assigned - required)}.")
    # Report all independent defects together. dffd406a corrected one per revision.
    for check in checks:
        if check["id"] in required:
            if (check.get("fixCommand") and check["fixCommand"] != check.get("command")
                    and not fix_targets.target(check)):
                problems.append(f"{check['id']}: use a direct test selector for fixCommand. "
                                "For npx use --no-install and select a specific test file.")
            for key in ("command", "fixCommand"):
                if check.get(key):
                    try:
                        check_execution.check_argv(check[key])
                    except ValueError as exc:
                        problems.append(f"{check['id']} {key}: {exc}. Choose one direct invocation "
                                        "or declare a project test script for its owner to write.")
    try:
        _build_graph(work, checks, plan)
    except (TypeError, ValueError, KeyError) as exc:
        problems.append(str(exc))
    try:
        compile_graph(streams)
        roots, inputs = _ownership(items, checks)
        for item in items:
            for check in checks:
                if check["id"] not in _names(item):
                    continue
                for path in _file_arguments(check):
                    if not git.within_write_roots(path, inputs[item["id"]]) and not Path(work, path).is_file():
                        # c934fae3 named web/src/App.test.tsx as src/App.test.tsx in an npx command
                        # three times: the rejection asked for an assignment the plan already had.
                        nested = [p for p in (str(check.get("file") or ""), *sorted(inputs[item["id"]]))
                                  if p.endswith("/" + path)]
                        if nested:
                            folder = nested[0][:-len(path) - 1]
                            problems.append(
                                f"{check['id']} names {path}, but every command runs from the repository root, "
                                f"where that file is {nested[0]}. Run the test inside {folder} with the tool's own "
                                f"directory option, for example npm --prefix {folder} test {path}.")
                            continue
                        problems.append(f"{check['id']} requires {path}. Assign the file to {item['id']} "
                                        "or to a declared prerequisite and include it in the brief.")
        for name, paths in roots.items():
            for path in paths:
                for other, owner in owners.items():
                    if owner != name and (path == other or path.startswith(other + "/") or other.startswith(path + "/")):
                        problems.append(f"Overlapping ownership: {name} owns {path} and {owner} owns {other}")
                owners[path] = name
    except (TypeError, ValueError, KeyError) as exc:
        problems.append(str(exc))
    return problems

def projected_tree(work, base, candidate, paths):
    """Build the exact tree visible to an owner from the base and declared inputs."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="csf-coder-index-") as folder:
        env = {"GIT_INDEX_FILE": str(Path(folder) / "index"), "GIT_LITERAL_PATHSPECS": "1"}
        git.git(work, "read-tree", base, env=env)
        git.git(work, "reset", "-q", candidate, "--", *paths, env=env)
        return git.git(work, "write-tree", env=env).stdout.strip()


def _simple(name, ref, inputs):
    return dict(name=name, type="SIMPLE", taskReferenceName=ref, inputParameters=inputs)


def _input(key):
    return "${workflow.input." + key + "}"


def _out(ref, key=""):
    return "${" + ref + ".output" + ("." + key if key else "") + "}"


@worker_task(task_definition_name="swarm_coder_resume")
def swarm_coder_resume(task):
    """Reattach the completed implementation for a check-only recovery."""
    from swarm import coder_recovery
    return coder_recovery.invoke(task)


def _compiled_output(inputs, definition, values):
    if inputs.get("inlineWorkflow"):
        # The native SUB_WORKFLOW accepts a runtime definition. Its input template
        # preserves the generated per-owner keys as normal child workflow inputs.
        return {"workflowDefinition": {**definition, "inputTemplate": values}}
    # Parents already in flight still bind the dynamic fork's original contract.
    graph = dict(name=definition["name"], type="SUB_WORKFLOW", taskReferenceName="graph",
                 subWorkflowParam=dict(name=definition["name"], workflowDefinition=definition))
    return {"dynamicTasks": [graph], "dynamicTasksInput": {"graph": values}}


def _check_nodes(tasks):
    for node in tasks:
        if node["name"] == "check_run":
            yield node
        for branch in node.get("forkTasks", []):
            yield from _check_nodes(branch)


ITEM_ATTEMPTS = 3


def _coding_loop(tag, owner, body, build, release, attempts=1):
    """Expose the owner as one native workflow, with individually durable tasks inside.

    In the execution loop each item builds, tests and is reviewed up to ITEM_ATTEMPTS
    times. The release decides whether another attempt follows (its ``again``).
    """
    import re
    if attempts > 1:
        loop = tag + "_attempts"
        body = [dict(name="attempts", taskReferenceName=loop, type="DO_WHILE", evaluatorType="graaljs",
                     inputParameters={"loop": "${" + loop + ".output}"},
                     loopCondition=("(function(){var l=$.loop;var c=l[String(l.iteration)]||{};"
                                    "return l.iteration<%d && (c['%s']||{}).again===true;})()" % (attempts, release)),
                     loopOver=body)]
    keys = sorted(set(re.findall(r"\$\{workflow\.input\.([a-zA-Z0-9_]+)", json.dumps(body))))
    definition = dict(name=round_graph.CODING_LOOP, version=1, schemaVersion=2, tasks=body,
                      description=f"Implement, test and review {owner}",
                      outputParameters={"accepted": _out(release, "accepted"), "deferredBy": _out(build, "deferredBy")})
    return dict(type="SUB_WORKFLOW", name=round_graph.CODING_LOOP, taskReferenceName=tag,
                inputParameters={key: _input(key) for key in keys},
                subWorkflowParam={"name": round_graph.CODING_LOOP, "workflowDefinition": definition})


def revision_graph(inputs, items, all_items, *, integration_stage=False):
    from swarm import coder_plan, measure, tasks
    from swarm.coder_graph import compile_graph
    work, run = inputs["workdir"], inputs["runId"]
    all_checks = spec.read_checks(work)
    build_graph = _build_graph(work, all_checks, inputs["plan"])
    by_id = {it["id"]: it for it in all_items}
    deps = {it["id"]: set(it.get("dependsOn") or []) for it in all_items}
    roots, paths = _ownership(all_items, all_checks)
    active = {it["id"] for it in items}
    handoff_paths = set()
    streams, values = [], dict(inputs)
    final_checks, releases = [], {}
    # An integration retry proves the assembled application, including previously accepted owners.
    separate = inputs.get("parentIntegration")
    integration_ids = set()
    if separate:
        for owner in all_items:
            integration_ids.update(c["id"] for c in all_checks if c["id"] in _names(owner)
                                   and (owner.get("kind") == "integration" or c.get("level") == "integration"))
    values["integrationChecks"] = sorted(integration_ids)
    selected_owners = {it["id"]: it for it in items}
    for n, planned in enumerate(all_items if integration_stage else items):
        name = planned["id"]
        item = selected_owners.get(name, planned)
        if integration_stage and not (_names(item) & integration_ids):
            continue
        # 35aa6fda granted the executable check paths but showed only separate
        # test paths to the owners. Use one list for their brief and permissions.
        item = {**item, "owns": roots[name], "workstreamChecks": True, "coderSinglePass": True}
        if inputs.get("boundedPass"):
            item["ownerTests"] = True
            item["steering"] = inputs.get("steering") or []
        if coder_plan.shared_setup(item, all_items):
            item["setupOnly"] = True
        if not _names(item):
            if not coder_plan.handoff(item, all_items):
                raise ValueError(f"Missing executable checks for {name}")
            handoff_paths.update(roots[name])
            item["handoffOnly"] = True
        values[f"item{n}"] = item
        tag = f"s{n}_{tasks._ref(name)}".replace("-", "_")
        prep, build, release = (tag + "_" + suffix for suffix in ("prep", "work", "release"))
        common = {key: _input(key) for key in ("workdir", "runId", "round", "repoPath", "ceilingUsd",
                                               "description", "branch", "modelResolution", "specBrief", "target")}
        common["item"] = _input(f"item{n}")
        binding = {"baseTree": _input("baseTree"), "inputPaths": paths[name]}
        args = {key: _input(key) for key in ("modelProfile", "modelResolution", "modelsConfig", "modelOverrides",
                                              "modelPolicy", "modelPolicySource", "modelPolicySha256", "skills")}
        body = [_simple("swarm_item_prep", prep, {**common, **args, "binding": binding,
                                                   "predecessors": sorted(deps[name] & active)})]
        args.update(worktreePath=_input("workdir"), spendRunId=_input("runId"), feedbackRunId=_input("runId"),
                    feedbackCorrelationId=_input("runId"), feedbackItem=name, spendAuthor=f"agent:{name}",
                    sharedTree=True, skillRole=_out(prep, "actor"), modelRole=_out(prep, "actor"),
                    templateKey=_out(prep, "template"), claim=_out(prep, "claim"),
                    promptContext=_out(prep, "promptContext"), schema=_out(prep, "workSchema"),
                    modelTier=_out(prep, "rung"), allowedWriteRoots=_out(prep, "scope"),
                    writableRoots=_out(prep, "writableRoots"), allowedDomains=_out(prep, "allowedDomains"),
                    allowedTools=_out(prep, "allowedTools"), disallowedTools=_out(prep, "disallowedTools"),
                    learningsGiven=_out(prep, "learningsGiven"))
        if item.get("ownerTests") and not item.get("setupOnly"):
            args["modelRole"] = _out(prep, "modelRole")
        # A recheck is known when the parent compiles its correction. Either
        # worker honors a deferred dispatch before starting any provider session.
        recheck = item.get("evidenceOnly") and int(inputs["round"]) > 1
        looped = inputs.get("boundedPass") and inputs.get("codingLoops") and not item.get("setupOnly")
        if recheck and not looped:
            # In the attempt loop a recheck can turn into a repair, which needs
            # the full agent task; coding_agent serves a recheck without a session.
            binding_inputs = {key: args[key] for key in ("worktreePath", "spendRunId", "feedbackItem", "claim")}
            body.append(_simple("swarm_coder_resume", build, binding_inputs))
        else:
            body.append(_simple("coding_agent", build, args))
        own = {}
        selected = check_set(work, item, run)
        if {c["id"] for c in selected} != _names(item) or (item.get("setupOnly") and selected):
            raise ValueError(f"Missing executable checks for {name}")
        base = {"workstream": item, "run": run, "baseTree": inputs["baseTree"], "inputPaths": paths[name]}
        integration = inputs.get("boundedPass") and item.get("kind") == "integration" and bool(selected)
        reserved = [c for c in selected if c["id"] in integration_ids] if separate else selected if integration else []
        if reserved:
            deferred_checks = {c["id"] for c in reserved}
            local = [c for c in selected if c["id"] not in deferred_checks]
            item = {**item, "handoffOnly": not local, "integrationChecks": sorted(deferred_checks),
                    "checks": [k for k in item.get("checks", []) if k not in deferred_checks],
                    "fixes": [k for k in item.get("fixes", []) if k not in deferred_checks],
                    "brief": item["brief"] + "\nWrite the integration checks below. The factory runs them after component acceptance.\n"
                             + json.dumps([{k: c.get(k) for k in ("id","file","command","scenario")} for c in reserved])}
            values[f"item{n}"] = item
            handoff_paths.update(roots[name])
            if separate:
                selected = reserved if integration_stage else local
                integration = integration_stage
                if integration_stage:
                    base["inputPaths"] = sorted({p for owned in paths.values() for p in owned})
                else:
                    base["workstream"] = item
        check_tasks = [] if integration else body
        prepared = {}
        for producer in build_graph["order"]:
            if not any(producer in build_graph["users"].get(c["id"], []) for c in selected):
                continue
            ref = tag + "_prepare_" + producer
            values[ref] = {**base, "producer": producer, "buildGraph": build_graph, "checks": []}
            check_tasks.append(_simple("check_run", ref, {"workdir": _input("workdir"), "group": _input(ref),
                                                   "deferredBy": _out(build, "deferredBy")}))
            prepared[producer] = _out(ref)
        if item.get("ownerTests") and selected and not integration and (looped or not recheck):
            # Prepared build products are available at the graph check. Local unit
            # tests without those prerequisites can produce the final receipt now.
            groups = {check["id"]:dict(base, checks=[{**check,"n":n+1}]) for n,check in enumerate(selected)
                      if not build_graph["users"].get(check["id"])}
            if groups:
                values[tag+"_owner_tests"]=groups
                args["ownerTestGroups"]=_input(tag+"_owner_tests")
        parallel = [c for c in selected if not c.get("serial")]
        batches = ([parallel] if parallel else []) + [[c] for c in selected if c not in parallel]
        values[f"item{n}"]["testBatches"] = [[c["id"] for c in batch] for batch in batches]
        for batch in batches:
            branches = []
            for check in batch:
                k = len(own) + 1
                ref = f"{tag}_test_{k}"
                key = f"check_{n}_{k}"
                group = dict(base, ref=ref, checks=[{**check, "n": k}])
                needs = build_graph["users"].get(check["id"], [])
                if needs:
                    group["buildGraph"] = build_graph
                _, check_inputs = measure._task_inputs(work, f"coder-{inputs['round']}-{n}", [group])
                values[key] = check_inputs[ref]
                args = {p: _input(key + "." + p) for p in values[key]}
                args["deferredBy"] = _out(build, "deferredBy")
                if needs:
                    args["prepared"] = {dep: prepared[dep] for dep in needs}
                branches.append([_simple("check_run", ref, args)])
                own[ref] = _out(ref)
            if len(branches) == 1:
                check_tasks.extend(branches[0])
            else:
                check_tasks.extend([dict(name="tests", taskReferenceName=tag + "_tests", type="FORK_JOIN",
                                  forkTasks=branches),
                             dict(name="join", taskReferenceName=tag + "_tests_join", type="JOIN",
                                  joinOn=[branch[0]["taskReferenceName"] for branch in branches])])
        if integration:
            final_checks.append(check_tasks)
            if integration_stage:
                for node in _check_nodes(check_tasks):
                    node["inputParameters"].pop("deferredBy", None)
                continue
            own, prepared = {}, {}
        releases[name] = _out(release, "accepted")
        reviewer = {}
        if inputs.get("boundedPass") and not item.get("setupOnly"):
            ref = tag + "_review"
            body.append(_simple("coding_agent", ref, dict(
                worktreePath=_input("workdir"), spendRunId=_input("runId"), feedbackItem=name,
                spendAuthor="review:"+name, modelRole="review", modelResolution=_input("modelResolution"),
                templateKey="swarm_coder_item_review", effort="low", tools=[], allowedTools=[], allowedWriteRoots=[],
                sharedTree=True, schema=coder_plan.record(accepted={"type":"boolean"},notes=coder_plan.TEXT),
                assignment=_input(f"item{n}"), implementation=_out(build), checks=own)))
            reviewer["review"] = _out(ref)
        body.append(_simple("swarm_item_release", release, {**common, "item": _out(prep, "issuedItem"),
                            "claim": _out(prep, "claim"), "work": _out(build), **reviewer,
                            "rung": _out(prep, "rung"), "ownChecks": own, "prepared": prepared}))
        if inputs.get("codingLoops") and not item.get("setupOnly"):
            body = [_coding_loop(tag, name, body, build, release, ITEM_ATTEMPTS if looped else 1)]
            releases[name] = _out(tag, "accepted")
            if integration:
                # Final integration checks run in the enclosing graph after the owner returns.
                for node in _check_nodes(check_tasks):
                    node["inputParameters"]["deferredBy"] = _out(tag, "deferredBy")
        streams.append(dict(id=name, dependsOn=sorted(deps[name] & active), tasks=body))
    graph = [] if integration_stage else compile_graph(streams)
    if final_checks:
        for branch in final_checks:
            for node in _check_nodes(branch):
                if not integration_stage:
                    node["inputParameters"]["requiredReleases"] = releases
        if len(final_checks)==1:
            graph.extend(final_checks[0])
        else:
            graph.extend([dict(name="integration_checks",type="FORK_JOIN",taskReferenceName="integration_checks",forkTasks=final_checks),
                          dict(name="join",type="JOIN",taskReferenceName="integration_checks_join",
                               joinOn=[branch[-1]["taskReferenceName"] for branch in final_checks])])
    graph.append(_simple("swarm_coder_evidence", "evidence", {**{k: _input(k) for k in
                         ("workdir", "runId", "round", "plannedChecks", "contract", "baseTree")},
                         "singlePass": True, "itemIds": [item["id"] for item in items],
                         "pendingIntegration": sorted(integration_ids) if separate and not integration_stage else [],
                         "workstreamIds": list(by_id), "handoffPaths": sorted(handoff_paths)}))
    outputs = {key: _out("evidence", key) for key in (
        "tree", "allGreen", "missing", "unlockedWorkspaces", "reports", "results", "reviewReason",
        "workstreamIds", "deferred")}
    # Already running parents carry their original review specification and
    # read a verdict from the child. New parents review the evidence themselves.
    if (inputs.get("review") or {}).get("readOnlyVerdict"):
        review = dict(inputs["review"])
        review.update(completion=_out("evidence", "allGreen"), workstreamIds=list(by_id),
                      reuse={"kind": "lead-review", "tree": _out("evidence", "tree"),
                             "checks": _out("evidence", "results"), "reports": _out("evidence", "reports")})
        review["promptContext"] = {**review["promptContext"], "round": inputs["round"],
                                   "reviewReason": _out("evidence", "reviewReason"), "reports": _out("evidence", "reports")}
        graph.append(_simple("coding_agent", "architect_review", review))
        outputs["verdict"] = _out("architect_review", "structured")
    return dict(name=round_graph.WORK_GRAPH, version=1, schemaVersion=2, tasks=graph,
                description=f"Work graph · Round {inputs['round']}", outputParameters=outputs), values


def _application_file(work, path):
    import re
    from common import context_pack, permissions
    from swarm import team
    file = Path(work).resolve() / path
    return (re.fullmatch(r"(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.\w+", path) and ".config." not in path
            and (path == "package.json" or file.suffix[1:] in context_pack._SOURCE | {"md", "txt", "sql"})
            and file.resolve() == file and not file.is_dir() and not team.is_protected(path)
            and path not in permissions.AGENT_CONFIG and git.is_vetted_change_path(path)
            and not context_pack._words(path) & {"secrets", "secret", "credentials", "privatekey", "keystore"})


def _repair_input(work, run, items, owner, path, requested_at):
    """230e38bb's last check reported an import error in a finished service.

    A granted repair can only touch a source already in this test's input
    tree, after all sibling work has joined. The original assignment stays
    intact. Evidence on that source becomes stale and must be proved again.
    """
    from common import context_pack
    if not requested_at or Path(path).suffix[1:] not in context_pack._SOURCE or not Path(work, path).is_file():
        return False
    if any(c.get("file") == path for c in spec.read_checks(work)):
        return False
    edges = {name: item.get("dependsOn") for name, item in items.items()}
    if _dependencies(edges, owner) != set(items):
        return False
    if not any(path in item.get("owns", []) for name, item in items.items() if name != owner):
        return False
    # A connection reset in 303dec58 named only the client. Logs cannot
    # establish file authority. The exact grant must have been requested
    # during a still-open failure of a check that consumed this file.
    failing = set()
    for fact in blackboard.read_facts(run, kind=PROOF_KIND):
        row = fact["data"]
        if row.get("item") != owner:
            continue
        if row.get("exitCode") in (None, 0) or path not in row.get("inputPaths", []):
            failing.discard(row["id"])
        elif fact["ts"] <= requested_at:
            failing.add(row["id"])
    return bool(failing)


def _runner_grant(work, run, item, path, requested_at):
    """Bind a grant in an already compiled single-owner graph to its failed selector.

    The pre-edit Git tree is authoritative even while the owner edits the
    configuration. The next attempt must prove every check on that change.
    """
    from common import app_templates, permissions
    from swarm import team
    if not requested_at or path not in ("vitest.config.ts", "vite.config.ts"):
        return False
    config = Path(work).resolve() / path
    if (not config.is_file() or config.resolve() != config or team.is_protected(path)
            or path in permissions.AGENT_CONFIG or not git.is_vetted_change_path(path)):
        return False
    checks = {c["id"]: c for c in spec.read_checks(work) if c["id"] in _names(item)}
    seen = set()
    for fact in reversed(blackboard.read_facts(run, kind=PROOF_KIND)):
        row = fact["data"]
        check = checks.get(row.get("id"))
        if not check or row.get("item") != item["id"] or fact["ts"] > requested_at or check["id"] in seen:
            continue
        seen.add(check["id"])
        if (row.get("exitCode") != 1 or row.get("command") != check["command"] or not row.get("ranOn")
                or check.get("file") not in row.get("inputPaths", [])
                or "No test files found" not in str(row.get("output"))):
            continue
        gap = app_templates.vitest_discovery_gap(work, check, tree=row["ranOn"])
        if gap and gap[0] == path:
            return True
    return False


def granted_files(work, run, owner, *, include_inputs=False):
    """Apply a write approval issued after a correction graph was compiled.

    In a7e67e50 a grant reached the CLI owner's prompt but neither its write
    hook nor its test snapshot. Never assign a run-wide grant to every owner.
    Bind the grant to the requester and either an unclaimed file in an
    architect correction or a failed terminal check's exact input.
    """
    import re
    from common import permissions
    from swarm import tasks
    grants = {k: d["target"] for k, d in permissions.decisions(run).items()
              if d.get("kind") == "write" and d.get("decision") == "grant" and d.get("target")}
    if not grants:
        return set()
    items = {}
    for fact in blackboard.read_facts(run, kind=tasks.ROUND_KIND):
        if fact["data"].get("compiled"):
            items.update((it["id"], it) for it in fact["data"]["items"])
    if owner not in items:
        return set()
    edges = {name: item.get("dependsOn") for name, item in items.items()}
    selected = _dependencies(edges, owner) if include_inputs else {owner}
    additions = set()
    for key, req in permissions.requests(run).items():
        path = grants.get(key)
        if not path or req.get("kind") != "write" or req.get("target") != path:
            continue
        if (len(items) == 1 and req.get("by") == "implementer:" + owner
                and _runner_grant(work, run, items[owner], path, req.get("ts"))):
            additions.add(path)
            continue
        if not _application_file(work, path):
            continue
        for name in selected:
            if req.get("by") != "implementer:" + name:
                continue
            if not include_inputs and _repair_input(work, run, items, name, path, req.get("ts")):
                additions.add(path)
                continue
            correction = items[name]["brief"].partition("\nCorrection: ")[2]
            if not re.search(r"(?<![\w./-])" + re.escape(path) + r"(?![\w/-]|\.\w)", correction):
                continue
            try:
                revision_owners(work, run, [{"id": name, "additionalFiles": [path]}])
            except ValueError:
                continue
            additions.add(path)
    return additions


def revision_owners(work, run, corrections=()):
    """Recover the immutable assignments plus explicit additions on replans.

    a7e67e50 repeatedly requested documentation from a CLI owner that could
    not write it. Only the architect can assign a previously unclaimed file.
    A brief, an owner's report or a denied write never confers ownership.
    """
    from swarm import tasks
    items = {}
    for fact in blackboard.read_facts(run, kind=tasks.ROUND_KIND):
        if fact["data"].get("compiled"):
            for item in fact["data"]["items"]:
                items[item["id"]] = item
    if not items:
        return {}
    paths, _ = _ownership(list(items.values()), spec.read_checks(work))
    for correction in corrections:
        owner = correction["id"]
        for path in correction.get("additionalFiles", []):
            # Repeating the same literal assignment changes no authority.
            # Reject transfers before validating genuinely new ownership.
            if path in paths[owner]:
                continue
            for other, roots in paths.items():
                if any(path == p or path.startswith(p + "/") or p.startswith(path + "/") for p in roots):
                    if other != owner:
                        raise ValueError(f"{path} already belongs to {other}. Assign that correction to {other}.")
            if not _application_file(work, path):
                raise ValueError(f"Additional ownership requires an exact application source or documentation file: {path}")
            if not git.within_write_roots(path, paths[owner]):
                paths[owner].append(path)
    return paths


def _active_items(items, corrections, missing=(), deferred=(), failed=()):
    from graphlib import TopologicalSorter
    if not corrections and not missing and not deferred:
        return items
    asked = {it["id"]: it for it in corrections}
    stale = {it["id"] for it in items if _names(it).intersection(missing)}
    deps = {it["id"]: it.get("dependsOn") or [] for it in items}
    active = set(asked) | stale | set(deferred) | set(failed)
    if not active:
        raise ValueError("Missing verification has no workstream owner")
    for name in TopologicalSorter(deps).static_order():
        if active.intersection(deps[name]):
            active.add(name)
    result = []
    for it in items:
        name = it["id"]
        if name not in active:
            continue
        if name in deferred:
            # No implementation was dispatched while the prerequisite was red.
            result.append(it)
            continue
        correction = asked.get(name)
        if correction and correction.get("evidenceOnly"):
            result.append({**it, "evidenceOnly":True})
            continue
        if correction:
            it = {**it, "brief": it["brief"] + "\nCorrection: " + str(correction.get("brief") or ""),
                  "reviewCorrection": {"paths": correction.get("additionalFiles") or []}}
        # A descendant needs fresh evidence after its dependencies change.
        # There is no new assignment for it unless the architect named one.
        if not correction:
            it = {**it, "evidenceOnly": True}
        result.append(it)
    return result


@worker_task(task_definition_name="swarm_coder_graph")
def swarm_coder_graph(task):
    """Return one inline SUB_WORKFLOW. Conductor starts it, joins it and owns retries."""
    from common import team_board
    from swarm import coder_plan, coder_recovery, tasks
    try:
        inputs = dict(task.input_data)
        work, run = inputs["workdir"], inputs["runId"]
        rnd = int(inputs["round"])
        corrections = inputs.pop("corrections", [])
        if inputs.get("boundedPass"):
            # One iteration of the execution loop: everything not delivered runs
            # on the architect's latest accepted plan (swarm/coder_rounds.py).
            import copy
            from swarm import coder_rounds
            with coder_recovery.record(run, coder_rounds.STATE) as state:
                plan = copy.deepcopy(state.get("plan") or inputs["plan"])
                delivered = set(state.get("delivered", []))
                notes = copy.deepcopy(state.get("notes", {}))
                rejected = (state.get("replanRejected") or {}).get(str(rnd))
            inputs["plan"] = plan
            items = plan["items"]
            current = [] if rejected else coder_rounds.iteration_items(items, delivered, notes)
            if not current:
                reason = ("The replan was rejected twice: " + rejected) if rejected else ""
                definition = dict(name=round_graph.WORK_GRAPH, version=1, schemaVersion=2,
                                  tasks=[dict(name="idle", taskReferenceName="idle", type="INLINE",
                                              inputParameters=dict(evaluatorType="graaljs", expression="true"))],
                                  outputParameters={"skippedIteration": reason, "workstreamIds": [],
                                                    "reports": [], "results": []})
                output = _compiled_output(inputs, definition, {"round": rnd})
                if inputs.get("parentIntegration"):
                    output["requiresIntegration"] = False
                return ok(task, output)
        else:
            items = inputs["plan"]["items"]
            missing, deferred, failed = [], [], []
            if rnd > 1:
                paths = revision_owners(work, run, corrections)
                items = [{**item, "owns": paths.get(item["id"], item["owns"])} for item in items]
                with coder_recovery.record(run, ["revision", rnd - 1]) as receipt:
                    missing = receipt.get("missing", [])
                    deferred = receipt.get("deferred", [])
                    failed = receipt.get("failed", [])
            current = _active_items(items, corrections, missing, deferred, failed)
        # No downstream graph can decide what to do about an exhausted
        # correction. Keep the no-progress guard at the parent boundary.
        for owner in current:
            if inputs.get("boundedPass"):
                owner["passNumber"] = rnd
                continue
            if not owner.get("reviewCorrection") or owner.get("evidenceOnly"):
                continue
            with coder_recovery.record(run, owner["id"]) as ledger:
                key = coder_recovery.review_key(owner, ledger)
                if key in ledger.get("reviewClaims", {}):
                    from common.execution import held
                    reason = f"{owner['id']} already attempted this correction. Await changed evidence."
                    team_board.set_state(run, "harness", owner["id"], team_board.BLOCKED,
                                         waiting_for="architect", reason=reason)
                    return held(task, reason)
        # The first commit binds every workstream to its immutable starting files. A retry
        # after a worker restart must recover that reference even if the live tree moved.
        base_ref = "refs/csf/coder/" + run
        with git._repo_lock(work):
            base = git.git(work, "rev-parse", "--verify", base_ref, check=False)
            if base.code:
                tree = git.working_tree(work)
                git.git(work, "update-ref", base_ref, tree)
            else:
                tree = base.stdout.strip()
        inputs["baseTree"] = tree
        definition, values = revision_graph(inputs, current, items)
        blackboard.post_fact(run, "architect", tasks.ROUND_KIND, {"round": rnd, "items": [
                            values[f"item{n}"] for n, it in enumerate(current)],
                            "deps": {it["id"]: it.get("dependsOn") or [] for it in current}, "compiled": True})
        existing = team_board.fold_board(run)["items"]
        for it in current:
            if it["id"] not in existing:
                team_board.post_item(run, "architect", {**it, "description": it["brief"], "files": it["owns"],
                                                    "testCommands": [c["command"] for c in spec.read_checks(work) if c["id"] in _names(it)]})
        output = _compiled_output(inputs, definition, values)
        if inputs.get("parentIntegration"):
            output["requiresIntegration"] = bool(values["integrationChecks"])
            if output["requiresIntegration"]:
                final, bindings = revision_graph(inputs, current, items, integration_stage=True)
                # Only inputs referenced in the generated integration tasks travel to this child.
                import re
                keys = set(re.findall(r"\$\{workflow\.input\.([a-zA-Z0-9_]+)", json.dumps(final["tasks"])))
                final.update(description="Verify planned integration on the assembled build",
                             inputTemplate={key: bindings[key] for key in keys})
                output["integrationDefinition"] = final
            with coder_recovery.record(run, ["integration-plan", rnd]) as saved:
                saved.update({k:output[k] for k in ("requiresIntegration","integrationDefinition") if k in output})
        return ok(task, output)
    except Exception as exc:
        return fail(task, "swarm_coder_graph", exc)

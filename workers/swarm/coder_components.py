"""swarm_coder_v2: turn a request into components and run them as a workflow.

The request and its product specs become numbered statements. The architect lists the components, with their
dependencies and the statements each builds. A check runs on the list, and the accepted list becomes a workflow that
follows the dependencies, with one component_build each. The final component proves every statement with a test on the
finished product. What was not delivered or not proven goes round again. These workers are plain functions of their input. Conductor keeps the state between them. The planning workers
(fan out, map) are not used at the moment.
"""
from graphlib import CycleError, TopologicalSorter
import json
import os
import re

from conductor.client.worker.worker_task import worker_task
from common.results import fail, ok


_ABBREVIATION = re.compile(r"(?:\b(?:e\.g|i\.e|vs|cf|approx|dr|mr|mrs)|\b[A-Za-z])\.$", re.I)
_ITEM = re.compile(r"\s*(?:[-*+•]|\d{1,3}[.)])\s+(?:\[[ xX]\]\s+)?(\S.*)")


def _sentences(text):
    """A sentence ends at . ! or ? when the next word does not start with a small letter."""
    found, start = [], 0
    for m in re.finditer(r"[.!?][\"'”’)\]*_`]*\s+(?=[^\sa-z])", text):
        if not _ABBREVIATION.search(text[start:m.start() + 1]):
            found.append(text[start:m.end()].strip())
            start = m.end()
    return [s for s in [*found, text[start:].strip()] if s]


def split_statements(text):
    """The sentences, list items, table rows and code blocks of a text, in order, each with what it stands under: a
    heading, or the line that introduces a list. The same text always gives the same statements."""
    blocks, heading, intro, header, fence = [], "", "", False, None  # block: [kind, text, under]
    for line in [*re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines(), ""]:
        bare, last = line.strip(), blocks[-1] if blocks else None
        if fence is not None:
            fence.append(line)
            if bare.startswith("```"):
                blocks.append(["code", "\n".join(fence), intro or heading])
                fence = None
            continue
        if bare.startswith("```"):
            fence = [line]
        elif not bare:
            blocks.append(["end", "", ""])
        elif re.fullmatch(r"[-*_=\s]{3,}", bare):
            continue
        elif bare.startswith("#") and bare.lstrip("#")[:1].isspace():
            heading, intro = bare.lstrip("#").strip(), ""
        elif bare.startswith("|"):
            if re.fullmatch(r"[|:\-\s]+", bare):
                continue
            if not last or last[0] not in ("row", "header"):
                blocks.append(["header", "", ""])  # the first row names the columns
            else:
                blocks.append(["row", " | ".join(c.strip() for c in bare.strip("|").split("|")), intro or heading])
        elif m := _ITEM.match(line):
            before = next((b for b in reversed(blocks) if b[0] != "end"), None)
            if before and before[0] == "text" and before[1].endswith(":"):  # its last sentence introduces the list
                *rest, lead = _sentences(before[1])
                before[1] = " ".join(rest)
                intro = ": ".join(filter(None, [heading, lead]))
            blocks.append(["item", m[1], intro or heading])
        elif last and (last[0] == "text" or last[0] == "item" and line[:1].isspace()):
            last[1] += " " + bare
        else:
            intro = ""
            blocks.append(["text", bare, heading])
    if fence:
        blocks.append(["code", "\n".join(fence), intro or heading])
    return [dict(text=s, under=under) for kind, body, under in blocks if kind not in ("end", "header")
            for s in (_sentences(body) if kind == "text" else [body])]


@worker_task(task_definition_name="swarm_coder_statements")
def swarm_coder_statements(task):
    """Number every statement of the request and its product specs, so that each can be followed to the component that
    builds it and to the test that proves it."""
    try:
        i = task.input_data
        sources = [("", i["request"])]
        for name in i.get("files") or []:
            with open(os.path.join(i["workdir"], name), encoding="utf-8") as fh:
                sources.append((name, fh.read()))
        statements, seen, lines, place = [], set(), [], ""
        for source, text in sources:
            for s in split_statements(text):
                same = re.sub(r"\W+", " ", s["text"]).strip().lower()
                if not same or same in seen:  # a spec often repeats the request
                    continue
                seen.add(same)
                where = ": ".join(filter(None, [source, s["under"]]))
                if where != place:
                    lines += [f"[{where}]"] if where else []
                    place = where
                statements.append(dict(id=f"S{len(statements) + 1}", text=s["text"], source=where))
                lines.append(f"{statements[-1]['id']} {s['text']}")
        return ok(task, dict(statements=statements, ids=[s["id"] for s in statements], text="\n".join(lines)))
    except Exception as exc:
        return fail(task, "swarm_coder_statements", exc)


def _needs(components):
    return {c["name"]: {d["component"]: d["uses"] for d in c["dependencies"]} for c in components}


def _owners(components):
    owners = {}
    for c in components:
        for thing in c["provides"]:
            owners.setdefault(thing["name"], []).append(c["name"])
    return owners


def _reach(needs, name):
    seen, todo = {name}, [name]
    while todo:
        for dep in needs.get(todo.pop(), {}):
            if dep not in seen:
                seen.add(dep)
                todo.append(dep)
    return seen


def _last(needs):
    """The components nothing else depends on. In an accepted list that is one, the final component."""
    return [n for n in needs if not any(n in deps for deps in needs.values())]


def list_problems(components, statements=(), not_built=()):
    """What is wrong with the list, one short line each."""
    if not components:
        return ["no components"]
    names = [c["name"] for c in components]
    needs, owners = _needs(components), _owners(components)
    found = [f"duplicate: {n}" for n in sorted({n for n in names if names.count(n) > 1})]
    found += [f"{thing}: provided by {' and '.join(who)}" for thing, who in sorted(owners.items()) if len(set(who)) > 1]
    for name, deps in needs.items():
        reached = _reach(needs, name)
        for dep, uses in deps.items():
            if dep not in needs:
                found.append(f"{name} -> {dep}: does not exist")
                continue
            # Naming the wrong provider changes nothing when the right one is already waited for.
            found += [f"{name} -> {dep}: does not provide {thing}" for thing in uses if not reached & set(owners.get(thing, []))]
    try:
        TopologicalSorter({n: set(d) & needs.keys() for n, d in needs.items()}).prepare()
    except CycleError as exc:
        found.append("cycle: " + " -> ".join(exc.args[1]))
    if len(_last(needs)) > 1:
        found.append(f"several last components: {', '.join(_last(needs))}")
    covered = {s: c["name"] for c in components for s in c.get("covers") or []}
    skipped = {n["statement"] for n in not_built}
    found += [f"{s}: in no component's covers and not in not_built" for s in statements if s not in covered and s not in skipped]
    found += [f"{s}: in not_built, but {covered[s]} covers it" for s in statements if s in covered and s in skipped]
    return found + [f"{s}: there is no such statement" for s in sorted((covered.keys() | skipped) - set(statements))]


def resolve(components, plans):
    """The final dependencies, with those only the plans reveal, and per component what cannot be resolved."""
    needs, owners, found = _needs(components), _owners(components), {}
    for name in needs:
        plan = plans.get(name)
        if not plan:
            found[name] = ["not planned"]
            continue
        tests = json.dumps(plan["how_to_test"])
        used = [who[0] for thing, who in sorted(owners.items())
                if "_" in thing and re.search(rf"(?<!\w){re.escape(thing)}(?!\w)", tests)]
        for dep in dict.fromkeys([*(plan.get("missing_dependencies") or []), *used]):
            if dep in _reach(needs, name):
                continue
            if dep not in needs:
                found.setdefault(name, []).append(f"{dep}: does not exist")
            elif name in _reach(needs, dep):
                found.setdefault(name, []).append(f"{dep}: comes later, plan without it")
            else:
                needs[name][dep] = []
    return needs, found


@worker_task(task_definition_name="swarm_coder_check_components")
def swarm_coder_check_components(task):
    """Check the list of components, or with `plans` the plans. The output is the verdict and nothing else."""
    try:
        i = task.input_data
        listed = i.get("list") or {}
        components = listed.get("components") or []
        found = (resolve(components, i["plans"] or {})[1] if "plans" in i
                 else list_problems(components, i["statements"], listed.get("not_built") or []))
        return ok(task, dict(result="rejected" if found else "accepted", problems=found))
    except Exception as exc:
        return fail(task, "swarm_coder_check_components", exc)


@worker_task(task_definition_name="swarm_coder_component_map")
def swarm_coder_component_map(task):
    """The result: each component with what to build, how to test it and its dependencies."""
    try:
        i = task.input_data
        plans = i["plans"]
        needs, _ = resolve(i["list"]["components"], plans)
        return ok(task, dict(left_out=i["list"].get("left_out") or [], components={
            name: dict(what_to_build=plans[name]["what_to_build"], how_to_test=plans[name]["how_to_test"],
                       dependencies=list(deps)) for name, deps in needs.items()}))
    except Exception as exc:
        return fail(task, "swarm_coder_component_map", exc)


def planning_waves(needs):
    """Which components are planned after which. The core is what depends on nothing or what at least a
    third of the others build on. It is planned in the order of its dependencies, then all others at once."""
    reach = {name: _reach(needs, name) for name in needs}
    users = {name: sum(name in r for r in reach.values()) - 1 for name in needs}
    core = {name for name in needs if not needs[name] or users[name] * 3 >= len(needs) - 1}
    # Whoever builds on a component also builds on its dependencies, so those are always core too.
    order, waves = TopologicalSorter({name: set(needs[name]) for name in core}), []
    order.prepare()
    while order.is_active():
        waves.append(sorted(order.get_ready()))
        order.done(*waves[-1])
    return core, waves + [[name for name in needs if name not in core]]


@worker_task(task_definition_name="swarm_coder_fan_out")
def swarm_coder_fan_out(task):
    """The graph of planners, one session per component: the core in waves, then all others at the
    same time, each with the finished plans of the core it builds on. A retry has only the plans with problems."""
    try:
        from common.round_graph import PLAN_GRAPH
        i = task.input_data
        components, problems = i["list"]["components"], i.get("problems") or {}
        needs = _needs(components)
        todo = [c for c in components if not problems or c["name"] in problems]
        names = {c["name"] for c in todo}
        core, waves = planning_waves(needs)
        # The graph holds references only. Text travels as input, where Conductor leaves a quoted ${...} alone.
        plan = {n: f"${{plan_{n}.output.structured}}" if n in names else f"${{workflow.input.kept.{n}}}" for n in needs}
        jobs, planners = {}, {}
        for c in todo:
            name = c["name"]
            job = jobs[name] = dict(
                i["session"], feedbackItem=name, spendAuthor="architect:" + name,
                promptContext=dict(request=i["request"], project=i["project"], components=components, component=c,
                                   problems=problems.get(name)))
            here = f"workflow.input.jobs.{name}"
            inputs = {key: f"${{{here}.{key}}}" for key in job}
            inputs["promptContext"] = {key: f"${{{here}.promptContext.{key}}}" for key in job["promptContext"]}
            inputs["promptContext"]["previous_plan"] = f"${{workflow.input.kept.{name}}}"
            inputs["promptContext"]["core_plans"] = {n: plan[n] for n in sorted((core & _reach(needs, name)) - {name})}
            planners[name] = dict(name="coding_agent", type="SIMPLE", taskReferenceName="plan_" + name,
                                  inputParameters=inputs)
        tasks = []
        for n, members in enumerate(waves, 1):
            wave = [planners[name] for name in members if name in planners]
            if wave:
                label = f"wave_{n}"
                tasks += [dict(name="fork", type="FORK_JOIN", taskReferenceName=label, forkTasks=[[p] for p in wave]),
                          dict(name="join", type="JOIN", taskReferenceName=label + "_planned",
                               joinOn=[p["taskReferenceName"] for p in wave])]
        return ok(task, dict(jobs=jobs, workflowDefinition=dict(
            name=PLAN_GRAPH, version=1, schemaVersion=2, description="Plan the core, then all other components in parallel",
            tasks=tasks, outputParameters={"plans": plan})))
    except Exception as exc:
        return fail(task, "swarm_coder_fan_out", exc)


def _sequences(tasks):
    """The components that directly follow each other in one branch: nothing else can start between them."""
    found, current = [], []
    for task in tasks:
        if task["type"] == "BUILD":
            current.append(task["taskReferenceName"])
            continue
        if current:
            found.append(current)
            current = []
        for branch in task.get("forkTasks") or []:
            found += _sequences(branch)
    return found + ([current] if current else [])


def _joined(parts):
    """One component made of several that build on each other, in that order."""
    names, uses = [p["name"] for p in parts], {}
    for part in parts:
        for dep in part["dependencies"]:
            if dep["component"] not in names:
                known = uses.setdefault(dep["component"], [])
                known += [thing for thing in dep["uses"] if thing not in known]
    return dict(name="_and_".join(names),
                purpose="Several parts that build on each other, in this order.\n" + "\n".join(
                    f"{p['name']}: {p['purpose']}" for p in parts),
                done_when=[statement for p in parts for statement in p["done_when"]],
                provides=[thing for p in parts for thing in p["provides"]],
                dependencies=[dict(component=dep, uses=things) for dep, things in uses.items()])


# The language whose lessons fit a stack of the plan, where the two have different names.
_LANGUAGES = {"web": "typescript", "node": "typescript", "react-native": "typescript", "electron": "typescript",
              "jvm": "java", "android": "java", "tauri": "rust"}


def _lessons(i, components, run):
    """What earlier runs learned, picked for each component. None when the workflow does not name the repository."""
    if not i.get("repoPath"):
        return {}
    from common import retrospective
    picked = retrospective.handouts(i["repoPath"], i["workdir"], roles=("implementer",), context=f"run {run}",
                                    tasks=[json.dumps(c) for c in components.values()],
                                    languages=[_LANGUAGES.get(s, s) for s in i.get("stacks") or []])
    return {name: lessons["implementer"] for name, lessons in zip(components, picked)}


def _to_board(run, number, components, built_by, results):
    """The components as items of the run's board. The assignee is the build that has the component: components that
    follow each other share one."""
    from common import team_board
    if number == 1:
        for c in components:
            team_board.post_item(run, "architect", dict(
                id=c["name"], title=c["purpose"], acceptanceCriteria=c["done_when"], replaceDependsOn=True,
                dependsOn=[d["component"] for d in c["dependencies"]]))
    for name, build in built_by.items():
        team_board.set_state(run, "harness", name, team_board.BACKLOG, attempt=number, assignee=build,
                             reason=(results.get(name) or {}).get("reason") or "")


# The list for a request that needs no plan. The build gets the text of the request anyway.
_REQUEST = dict(components=[dict(
    name="request", purpose="The whole request, built in one go without a plan. No other agent works on it.",
    done_when=["What the request asks for is there and works."],
    provides=[], dependencies=[])])


def _planned(inputs):
    """The list for a planned request the plan did not split: one agent builds it from the plan, done when its
    requirements are met. None when there was no plan."""
    if inputs.get("split") != "no":
        return None
    done = [line.strip()[2:].strip() for line in (inputs.get("requirements") or "").splitlines() if line.strip().startswith("- ")]
    return dict(components=[dict(
        name="request", purpose="The whole request, built by one agent following the plan in .cc/design.md.",
        done_when=[d for d in done if d] or _REQUEST["components"][0]["done_when"], provides=[], dependencies=[])])


@worker_task(task_definition_name="swarm_coder_component_graph")
def swarm_coder_component_graph(task):
    """The accepted list as a workflow: every component not delivered yet, in nested pairs of fork and join.
    Where dependencies cross, such pairs cannot express them exactly, and a component also waits for some others.
    With `exactWaits` it does not: a branch there starts with a join that waits for just what it needs.

    Components that follow each other are built in one go: sessions of their own read the same files again,
    and in a sequence that buys no time. Each still has its own result.

    Without a list the request was not planned: it is one component, with no statements to prove.

    With `specs`, the architect's spec is checked first (swarm/spec_check.py). A wrong one stops the run before anything
    is built. With a TLA+ model, the final component proves that the product does what the model says."""
    try:
        from common.round_graph import WORK_GRAPH
        from swarm.measure_graph import structured_tasks
        wanted = task.input_data.get("list") or _planned(task.input_data) or _REQUEST
        listed = {c["name"]: c for c in wanted["components"]}
        results = task.input_data.get("results") or {}  # of the earlier rounds
        todo = [name for name in listed if not (results.get(name) or {}).get("delivered")]
        needs = {name: deps for name, deps in _needs(listed.values()).items() if name in todo}
        sequences = _sequences(structured_tasks(
            {name: dict(type="BUILD", taskReferenceName=name) for name in todo},
            {name: [d for d in deps if d in todo] for name, deps in needs.items()}, fork_prefix="fork"))
        builds = {c["name"]: (c, names) for names in sequences
                  for c in [listed[names[0]] if len(names) == 1 else _joined([listed[n] for n in names])]}
        part_of = {name: build for build, (_, names) in builds.items() for name in names}
        # The graph holds references only. Text travels as input, where Conductor leaves a quoted ${...} alone.
        source = {name: f"build_{part_of[name]}.output" if name in part_of else f"workflow.input.results.{name}"
                  for name in listed}
        shared = {key: f"${{workflow.input.{key}}}" for key in (
            "request", "project", "productSpecs", "overview", "workdir", "runId", "modelResolution", "skills",
            "disallowedTools", "feedbackSince")}
        browser = {"browserTests": "${workflow.input.browserTests}"} if "browserTests" in task.input_data else {}
        shared.update(browser)
        output = ("delivered", "artifacts", "blocked_by", "reason")
        [last] = _last(_needs(listed.values()))  # in every round, because it proves the finished product
        skipped = {n["statement"] for n in wanted.get("not_built") or []}
        prove = [s for s in task.input_data.get("statements") or [] if s["id"] not in skipped]
        if task.input_data.get("specs") and wanted is not _REQUEST:
            from swarm import spec_check
            spec = spec_check.check(task.input_data["workdir"], task.input_data["specs"], "")
            if not spec["ok"]:
                return fail(task, "swarm_coder_component_graph", ValueError("The spec is wrong:\n" + spec["problems"]), terminal=True)
            prove += [dict(id="MODEL", text=spec_check.MODEL)] if "tla" in spec["kinds"] else []

        def delivered(dep):
            return dict(provides=f"${{workflow.input.components.{dep}.provides}}",
                        delivered=f"${{{source[dep]}.delivered}}", files=f"${{{source[dep]}.artifacts}}")

        def build_task(ref, name, **inputs):
            return dict(
                name="component_build", type="SUB_WORKFLOW", taskReferenceName=ref,
                optional=True,  # one that crashes is not delivered, the others go on
                subWorkflowParam=dict(name="component_build"),
                inputParameters=dict(
                    shared, component=f"${{workflow.input.components.{name}}}",
                    learnings=f"${{workflow.input.learnings.{name}.text}}",
                    learningsGiven=f"${{workflow.input.learnings.{name}.given}}", **inputs))

        steps, waits = {}, {}
        for build, (component, names) in builds.items():
            deps = [d["component"] for d in component["dependencies"]]
            waits[build] = {part_of[d] for d in deps if d in part_of}
            wrong = {results[n]["reason"]: n for n in names if (results.get(n) or {}).get("reason")}
            steps[build] = build_task(
                "build_" + build, build, prove="${workflow.input.prove}" if last in names else [],
                last_round="\n\n".join(f"${{workflow.input.results.{n}.reason}}" for n in wrong.values()),
                dependencies={dep: delivered(dep) for dep in deps},
                **({"template": "component_chore"} if wanted is _REQUEST else {}))
        tasks, proof = structured_tasks(
            steps, waits, fork_prefix="fork", exact=task.input_data.get("exactWaits") is True), f"${{{source[last]}.proof}}"
        given = {build: component for build, (component, _) in builds.items()}
        _to_board(task.workflow_instance_id, int(task.iteration or 1), listed.values(), part_of, results)
        return ok(task, dict(
            built_by=part_of,
            prove=prove,
            components={**listed, **given},
            overview={name: c["purpose"] for name, c in listed.items()},
            learnings=_lessons(task.input_data, given, task.workflow_instance_id),
            workflowDefinition=dict(
                name=WORK_GRAPH, version=1, schemaVersion=2,
                description="Build the components in the order of their dependencies",
                tasks=tasks,
                outputParameters={"proof": proof, "results": {
                    name: {key: f"${{{source[name]}.{key}}}" for key in output} for name in todo}})))
    except Exception as exc:
        return fail(task, "swarm_coder_component_graph", exc)


def _lost_files(work, files):
    """Reported files that are gone. Files the project had before the build may be removed, such as starter code."""
    from common import git
    return [f for f in files if not os.path.exists(os.path.join(work, f))
            and git.git(work, "cat-file", "-e", f"HEAD:{f}", check=False).code]


@worker_task(task_definition_name="swarm_coder_build_review")
def swarm_coder_build_review(task):
    """Is the build complete, and does it meet the spec? It is complete when every component is delivered, and a
    component is delivered only when what it depends on is and the files it reported exist. It meets the spec when every
    statement that has to be built is proven by a test on the finished product. No model decides this.

    What is missing goes round again. When a statement is not proven, that is also every component that covers it. The
    loop gives up when three rounds in a row left the same components undelivered."""
    try:
        from common import team_board
        i = task.input_data
        previous, listed = i.get("previous") or {}, i.get("list") or _REQUEST
        results, unproven = dict(previous.get("results") or {}), previous.get("unproven") or {}
        for name, result in i["results"].items():
            # A component that crashed left no result.
            result = result if (result or {}).get("delivered") is not None else dict(
                delivered=False, artifacts=[], blocked_by=[], reason="It ended without a result.")
            before = (results.get(name) or {}).get("artifacts") or []  # a correction reports only what it changed
            results[name] = dict(result, artifacts=list(dict.fromkeys(before + result["artifacts"])))
            if not result["delivered"] and name in unproven:  # the correction failed, the statement is still not proven
                results[name]["reason"] = "\n\n".join(filter(None, [unproven[name], result["reason"]]))
        proof, why = {}, {n["statement"]: n["why"] for n in listed.get("not_built") or []}
        for row in i.get("proof") or []:
            proof.setdefault(row["statement"], []).append(row)
        [last] = _last(_needs(listed["components"]))
        spec, missing = [], {}
        for s in i.get("statements") or []:
            if i.get("browserTests") is False and why.get(s["id"], "").strip().lower().startswith("browser"):
                continue
            by, rows = [c["name"] for c in listed["components"] if s["id"] in (c.get("covers") or [])], proof.get(s["id"]) or []
            proven = bool(rows) and all(r["passed"] for r in rows)
            spec.append(dict(id=s["id"], text=s["text"], built_by=by, proof=[r["test"] for r in rows if r["passed"]],
                             result="nothing to build: " + why[s["id"]] if s["id"] in why else
                             "proven" if proven else "not proven"))
            if proof and s["id"] not in why and not proven:
                # Only the final component covers it: that one goes again, unless it already does.
                for name in set(by) - {last} or ({last} if results[last]["delivered"] else set()):
                    missing.setdefault(name, []).append(
                        f"{s['id']} is not shown to work on the finished product: {s['text']}\n"
                        + "\n".join(r["output"] for r in rows if not r["passed"]))
        if proof:  # the finished product was tested in this round
            unproven = {name: "\n\n".join(found) for name, found in missing.items()}
            for name, reason in unproven.items():
                results[name] = dict(results[name], delivered=False, reason=reason)
        # The final component may move or replace files of the parts it puts together. Once it is delivered, it tested
        # the finished product, so a file it moved is not lost work (an employee form renamed by the final component
        # sent its screen and the final component round again).
        for name, r in results.items():
            if r["delivered"] and not results[last]["delivered"] and (lost := _lost_files(i["workdir"], r["artifacts"])):
                results[name] = dict(r, delivered=False, artifacts=[f for f in r["artifacts"] if f not in lost],
                                     reason="Reported, but not in the project: " + ", ".join(lost))
        again = [name for name, r in results.items() if not r["delivered"]]
        if again and results[last]["delivered"]:  # it proves the finished product, which is about to change
            results[last] = dict(results[last], delivered=False, blocked_by=again, reason="")
        undelivered = {name: r["reason"] or "waits for " + ", ".join(r["blocked_by"])
                       for name, r in results.items() if not r["delivered"]}
        same = undelivered.keys() == (previous.get("undelivered") or {}).keys()
        unchanged = previous.get("unchanged", 0) + 1 if same else 1
        action = "done" if not undelivered else "stop" if unchanged == 3 else "continue"
        for name in results:
            state = (team_board.DONE if name not in undelivered else
                     team_board.BLOCKED if action == "stop" else team_board.REOPENED)
            team_board.set_state(task.workflow_instance_id, "harness", name, state, reason=undelivered.get(name, ""))
        return ok(task, dict(action=action, delivered=not undelivered, undelivered=undelivered, unchanged=unchanged,
                             unproven=unproven, spec=spec, results=results))
    except Exception as exc:
        return fail(task, "swarm_coder_build_review", exc)


def _proof_gap(work, claim):
    """What is wrong with the test named for a statement, before it is run. Empty if it is there."""
    from common import git
    path = os.path.normpath(claim["file"])
    # Listed by git: neither ignored nor in the harness's own cache, so it stays with the product.
    if not git.git(work, "ls-files", "--cached", "--others", "--exclude-standard", "--", path, check=False).stdout.strip() \
            or not os.path.isfile(os.path.join(work, path)):
        return f"{claim['file']} is not a file of the project."
    # A quote in a name is escaped in the file and not in the runner's output, so backslashes do not count.
    with open(os.path.join(work, path), encoding="utf-8", errors="replace") as fh:
        text = fh.read().replace("\\", "")
    test = claim["test"].replace("\\", "")
    # Runners put the class or group in front: Class.test_x, Class::test_x. The file has the two apart.
    name = re.split(r"::|[.#]|\s>\s", test)[-1].strip()
    return "" if test in text or name and name in text else f"{claim['file']} contains no test with the name {name}."


@worker_task(task_definition_name="component_test")
def component_test(task):
    """Run the test commands that the agent that built the component did not run to a pass itself. The final component
    also proves the statements of the spec: each has a test in the project, and that test is always run here. An
    agent that corrects something names only the tests of that, so the others stay as named in the pass before.

    When several agents proved the statements, `proof` holds what each of them named, and all of it is run together.
    Without a finished `product` there is nothing to prove."""
    try:
        from common import check_execution as run, test_budget
        from common.coding_agent import _tool_cache_env
        from common.task_watch import Watch
        from swarm import spec_check
        from swarm.tasks import STALL_AFTER_S
        i = task.input_data
        if "product" in i and (i["product"] or {}).get("delivered") is not True:
            return ok(task, dict(passed=False, results=[], proof=[], claims=[]))
        work = i["workdir"]
        env = {**run.inherited_environment(_tool_cache_env(work)), **test_budget.HARNESS_ENV}
        watch, results, ran = Watch(task.task_id).start(), [], {}

        def execute(command):
            if command in ran:
                return ran[command]
            # Other components are written in the same folder: a failure can be a file that was half done.
            for _ in range(2):
                try:
                    # Agents write `cd web && npm test`. Strict, or a failure before a pipe or a ; would pass.
                    r = run.execute(["bash", "-eo", "pipefail", "-c", command], cwd=work, env=env, stall_after_s=STALL_AFTER_S,
                                    stop_if=watch.reason)
                    passed, output = r.passed, run.failure_output((r.stdout or "") + (r.stderr or ""), not r.passed)
                except (OSError, ValueError) as exc:
                    passed, output = False, str(exc)
                if passed or watch.reason():
                    break
            results.append(dict(command=command, passed=passed, output=output))
            ran[command] = results[-1]
            return results[-1]

        claims = i.get("proof") or []
        if isinstance(claims, dict):
            claims = [c for named in claims.values() for c in named or []]
        claims += [c for c in i.get("earlier") or [] if c["statement"] not in {n["statement"] for n in claims}]
        try:
            commands = i.get("commands") or []
            for c in commands:
                if not c["passed"]:
                    execute(c["command"])
            proof = []
            for s in i["prove"]:
                if s["text"] == spec_check.MODEL:
                    passed, output = spec_check.replay(work, env, watch.reason)
                    proof.append(dict(statement=s["id"], test=f"{spec_check.ADAPTER}: every step of the model",
                                      passed=passed, output="" if passed else output))
                    if not passed:
                        results.append(dict(statement=f"{s['id']} {s['text']}", passed=False, output=output))
                    continue
                for claim in [c for c in claims if c["statement"] == s["id"]] or [None]:
                    gap = _proof_gap(work, claim) if claim else "No test is named for it."
                    r = dict(passed=False, output=gap) if gap else execute(claim["command"])
                    proof.append(dict(statement=s["id"], test=f"{claim['file']}: {claim['test']}" if claim else "",
                                      passed=r["passed"], output=r["output"] if not r["passed"] else ""))
                    if gap:
                        results.append(dict(statement=f"{s['id']} {s['text']}", passed=False, output=gap))
        finally:
            watch.stop()
        return ok(task, dict(passed=bool(commands or proof) and all(r["passed"] for r in results), results=results, proof=proof,
                             claims=claims))
    except Exception as exc:
        return fail(task, "component_test", exc)

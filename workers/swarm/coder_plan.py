"""One architect owns the graph. Component planners and the formal model only fill their sections."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from conductor.client.worker.worker_task import worker_task
from common import blackboard, prompt_files
from common.results import ok, fail
from swarm import spec

TEXT = {"type": "string", "minLength": 1}
NAMES = {"type": "array", "items": TEXT}


def record(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def rows(**props):
    return {"type": "array", "items": record(**props)}


def _sources(work, kind):
    from common import openspec_spec
    root = Path(work).resolve()
    paths = ([root / name for name in openspec_spec.spec_files(work)] if kind == "openspec"
             else sorted((root / ".cc/spec").glob("*")) if kind == "tla" else [])
    return {str(p.relative_to(root)): p.read_text() for p in paths
            if p.is_file() and p.resolve() == p and (p.name == "abstraction.json" or p.suffix in (".tla", ".cfg", ".md"))}


def fingerprint(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def assessment_request(i, work, *, specs, design, have, checks, earlier, previous, new_project,
                       skill_plan, offered, named, guidance):
    """Size the request once on the restored checkout, including continuations with a complete harness."""
    from common import context_pack, git, plan_effort, stacks
    files = git.git(work, "ls-files", check=False).stdout.splitlines()
    available = _sources(work, have)
    detected = stacks.detect(work)
    docs = [".cc/design.md", *spec.design_docs(work)]
    evidence = dict(project="follow-up" if i.get("continueFrom") else "new" if new_project else "existing",
                    specs=specs, design=design, existingSpec=have or "none", stacks=detected,
                    inventory=plan_effort.inventory(files), supplied=plan_effort.brief(work),
                    previous=str(earlier.get("brief") or "")[:3000],
                    priorResults={r["id"]: r.get("outcome") for r in previous.get("results", []) if r.get("id")},
                    checks=[{k: c[k] for k in ("id", "command", "level", "covers") if c.get(k)} for c in checks],
                    architecture="\n".join(context_pack._source_text(work, p, 3000)[0] for p in docs[:3])[:5000],
                    specification="\n".join(f"{p}\n{text[:3000]}" for p, text in available.items())[:7000],
                    optionalSkills={s.name: (s.description or "")[:240] for s in offered if s.name not in named})
    decision = {}
    if i.get("boundedPass"):
        product = {name: context_pack._source_text(work, name, 24000)[0]
                   for name in context_pack.product_sources(work)}
        evidence["productSpec"] = product
        decision["productBrief"] = record(action={"type":"string","enum":["none","reuse","create","update"]},
            document={"type":"string"}, previous={"type":"string"}, text={"type":"string"})
    if have and specs in ("auto", have):
        # A yes/no flag contradicted the assessment's own explanation on a documentation
        # follow-up. A revision needs an actual before/after requirement for the writer.
        decision["contractChanges"] = dict(rows(current=TEXT, required=TEXT, request=TEXT),
                                            description="Only requested changes to specified behavior. Empty otherwise.")
    elif specs == "auto":
        decision["newSpec"] = {"type": "string", "enum": list(plan_effort.SPECS)}
    schema = record(effort={"type": "string", "enum": list(plan_effort.EFFORTS)},
                    stacks={"type": "array", "items": {"type": "string", "enum": stacks.ids()}},
                    skills=NAMES, retain=NAMES, change=NAMES, add=NAMES,
                    designDecisions=NAMES, why=TEXT, **decision)
    policy = dict(newProject=new_project, project=evidence["project"], specs=specs, design=design,
                  existingSpec=have, digest=fingerprint(available), detected=detected, platform=i.get("mobilePlatform"),
                  guidance=guidance, skillPlan=skill_plan, named=sorted(named), offered=list(evidence["optionalSkills"]))
    if i.get("boundedPass"):
        policy["productSources"] = list(product)
    return dict(schema=schema, policy=policy, evidence=json.dumps(evidence, ensure_ascii=False))


def assessment_result(policy, answer):
    """The model assesses impact. Only the workflow decides which artifacts may be written."""
    from common import plan_effort, skills, stacks
    have, mode = policy["existingSpec"], policy["specs"]
    kind = mode if mode != "auto" else have or answer["newSpec"]
    deltas = [row for row in answer.get("contractChanges", [])
              if row["current"].strip() != row["required"].strip()]
    if kind == "none":
        action = "NONE"
    elif kind != have:
        action = "CREATE"
    else:
        action = "UPDATE" if deltas else "PRESERVE"
    design = policy["design"]
    write_design = design == "always" or (design == "auto" and bool(answer["designDecisions"]))
    change = {key: answer[key] for key in ("retain", "change", "add", "why", "designDecisions")}
    if mode == "none":
        change["why"] = "The run disables specification work. Leave existing files unchanged."
    elif mode != "auto" and action == "CREATE":
        change["why"] = f"The run requires {spec.NAMES[kind]} and the project has no matching specification."
    change.update(project=policy["project"], kind=kind, action=action, contractChanges=deltas, writeDesign=write_design,
                  digest=policy["digest"] if kind == have else "")
    chosen = policy["named"] + [s for s in policy["offered"] if s in answer["skills"]]
    return dict(change=change, skills=skills.compact(policy["skillPlan"], chosen),
                efforts=plan_effort.stages(answer, new_project=policy["newProject"], team=False),
                stacksGuide=stacks.guide(policy["detected"], policy["platform"], answer["stacks"]) + policy["guidance"])


def contract_schema(schema):
    schema = copy.deepcopy(schema)
    props = schema["properties"]
    props["contract"] = TEXT
    schema["required"].append("contract")
    item = props["items"]["items"]
    item["required"] += ["owns", "checks"]
    # In 230e38bb two empty assignments discarded the entire architect
    # response (including its 69k-token context). Keep a typed draft. The
    # graph editor resolves incomplete edges before the mandatory plan gate.
    item["properties"]["owns"]["description"] = "One or more literal code and test paths this owner may write."
    item["properties"]["checks"]["description"] = "Executable build check IDs. Shared setup and integration wiring without a required test have empty lists. A repair may name checks in fixes."
    check = props["checks"]["items"]["properties"]
    check.pop("written", None)
    # 9f8e1eba and c2b2ed42 declared a second command that no check ran.
    # Reference one check and derive the executor's command from it.
    check.pop("projectTests", None)
    props["projectTests"] = record(wanted={"type": "boolean"}, where={"type": "string"},
                                   checkId={"type": "string", "description": "Existing or proposed build check that runs the requested project tests. Empty if not requested."},
                                   why={"type": "string"})
    check["serial"] = {"type": "boolean"}
    check["scenario"] = dict(TEXT, description="Short goal. The owner planner supplies exact cases.")
    build = record(id=dict(TEXT, pattern="^[a-z][a-z0-9_]*$"), command=TEXT, inputs=NAMES,
                   required=NAMES, consumers=NAMES)
    build["properties"]["publish"] = TEXT
    props["sharedBuilds"] = {"type": "array", "items": build}
    return schema


def _state(i):
    change = i.get("assessment")
    if i.get("revision"):
        raw = blackboard.backend_from_env().get(f"coder-plans/{i['runId']}/{i['revision']}")
        if not raw:
            raise ValueError("Previous architect revision unavailable")
        state = json.loads(raw)
    else:
        state = {"plan": copy.deepcopy(i["draft"]), "sections": {}, "documents": {}}
    if change:
        plan = state["plan"]
        plan["spec"] = {"kind": change["kind"], "why": change["why"]}
    return state


def _spec_kind(plan, i):
    if i.get("assessment"):
        return i["assessment"]["kind"]
    requested = i.get("specs") or "auto"
    if requested != "auto":
        return requested
    return i.get("existingSpec") or plan["spec"]["kind"]


def shared_setup(item, items):
    """A dependency edge never makes an implementation a setup-only handoff."""
    return (str(item.get("kind", "")).lower() in ("setup", "core", "shared_setup", "shared-setup")
            and not (item.get("checks") or item.get("fixes"))
            and any(item["id"] in (peer.get("dependsOn") or []) for peer in items))


def handoff(item, items):
    return shared_setup(item, items) or (item.get("kind") == "integration" and bool(item.get("dependsOn")))


def _build_scope(work, plan, *, incremental=False):
    """An existing QA check stays registered. It never becomes a build assignment (156bac63).
    Leave missing IDs visible to validation and leave the proposed checks themselves intact."""
    from common import app_templates
    from swarm import fix_targets
    targeted = (Path(work) / fix_targets.REPAIR_MARKER).is_file()
    for check in plan["checks"]:
        check["command"] = app_templates.test_command(work, check)
    existing = spec.read_checks(work)
    checks = spec.merge_checks(existing, plan)
    qa = {c["id"] for c in checks if not spec.build_runs(work, c)}
    retained = {c["id"] for c in existing} - {c["id"] for c in plan["checks"]} - qa - set(plan.get("retireChecks") or [])
    for item in plan["items"]:
        for field in ("checks", "fixes"):
            if field in item:
                item[field] = [cid for cid in item[field] if cid not in qa]
        if incremental:
            # A retained command is a regression check, not a new grant to edit its source.
            if len(plan["items"]) == 1 and not item.get("fixes") and not targeted:
                item["checks"] = sorted(retained - set(item.get("checks") or [])) + (item.get("checks") or [])
            item["retainedChecks"] = sorted(retained.intersection(item.get("checks") or []))
        if targeted:
            # The repair gate and executor use fixes. A second copy of an
            # assigned ID is deterministic. Only a missing selector needs a
            # planning decision. Keep validation and every obligation intact.
            item["fixes"] = list(dict.fromkeys([*item.get("fixes", []), *item.get("checks", [])]))
    return {c["id"]: c for c in checks if c["id"] not in qa}


def _bind_suite(plan, build, issues):
    """Derive execution fields only on the published copy. A graph correction
    can change the chosen suite without carrying over the prior selection."""
    suite = plan.get("projectTests") or {}
    if suite.get("wanted") and "checkId" in suite:
        selected = build.get(suite["checkId"])
        if not selected:
            issues["graph"] = ("projectTests.checkId must reference a declared build check. "
                               f"Available IDs: {sorted(build)}")
            return
        suite["command"] = selected["command"]
        proposed = next((c for c in plan["checks"] if c["id"] == selected["id"]), None)
        if proposed is None:
            plan["checks"].append(dict(selected, projectTests=True))
        else:
            proposed["projectTests"] = True


def _cargo_targets(work, check):
    """Resolve a literal Cargo integration test selector against the selected package manifest."""
    import tomllib
    from common import check_execution, git
    try:
        argv = check_execution.check_argv(check["command"])
    except ValueError:
        return
    args = argv[:argv.index("--")] if "--" in argv else argv
    if args[:2] != ["cargo", "test"] or check.get("fixTarget"):
        return

    def values(*flags):
        return [arg.partition("=")[2] if "=" in arg else args[n + 1] for n, arg in enumerate(args)
                if arg.partition("=")[0] in flags and ("=" in arg or n + 1 < len(args))]

    tests = values("--test")
    packages = values("-p", "--package")
    manifests = values("--manifest-path")
    if len(tests) != 1 or len(packages) > 1 or not re.fullmatch(r"[\w-]+", tests[0]):
        return
    root = Path(work).resolve()
    matches = []
    for path in git.git(work, "ls-files", "-z", "--", "Cargo.toml", "*/Cargo.toml").stdout.split("\0"):
        if not path or (manifests and not packages and path != str(Path(manifests[0]))):
            continue
        if not packages and not manifests and path != "Cargo.toml":
            continue
        file = root / path
        if file.resolve() != file or not file.is_file():
            continue
        try:
            doc = tomllib.loads(file.read_text())
        except ValueError:
            continue
        package = doc.get("package") or {}
        if package.get("name") and (not packages or package.get("name") == packages[0]):
            matches.append((path, doc))
    if len(matches) != 1:
        return
    manifest, doc = matches[0]
    name = tests[0]
    explicit = [t.get("path") for t in doc.get("test", []) if t.get("name") == name]
    paths = explicit if explicit and explicit[0] else [f"tests/{name}.rs", f"tests/{name}/main.rs"]
    if doc["package"].get("autotests") is False and not explicit:
        paths = []
    paths = [os.path.normpath(Path(manifest).parent / path) for path in paths]
    if all(not Path(path).is_absolute() and ".." not in Path(path).parts for path in paths):
        return manifest, paths


def assignment_issues(items, work, checks):
    from common import app_templates, git
    # 099a293e: a check-only integration item that owned nothing was rejected three times with
    # one generic sentence. Say which part is missing and what would be accepted.
    files = {c["id"]: c.get("file") for c in checks}
    issues = []
    for it in items:
        named = [*(it.get("checks") or []), *(it.get("fixes") or [])]
        if not it.get("owns"):
            own = sorted({files[k] for k in named if files.get(k)})
            issues.append(f"{it['id']} owns no files. Assign it the code and test files it writes"
                          + (f"; an item that runs checks owns their files, for example {', '.join(own)}" if own else "")
                          + ".")
        elif not (named or handoff(it, items)):
            issues.append(f"{it['id']} names no executable check. Name the checks that prove it.")
    # 9962c965 retired the starter workflow and worker but nobody could
    # update the Docker target that still launched it. Ask the architect
    # to assign existing callers up front. Never add write grants here.
    paths = [p for item in items for p in item.get("owns", [])]
    for check in checks:
        target = _cargo_targets(work, check)
        if target:
            manifest, candidates = target
            if (not any(Path(work, p).is_file() or git.within_write_roots(p, paths) for p in candidates)
                    and not git.within_write_roots(manifest, paths)):
                issues.append(f"{check['id']} selects a Cargo test outside the assigned files. "
                              f"Update the check file and the owner's paths together to use one of {candidates}, "
                              f"or explicitly assign {manifest} to register a custom [[test]] target.")
        gap = app_templates.vitest_discovery_gap(work, check)
        if gap and not (paths and git.within_write_roots(gap[0], paths)):
            issues.append(f"{check['id']} selects {check['file']} outside {gap[0]}'s include {gap[1]}. "
                          "Place the test under a discovered root and update its path, command and owner together "
                          "or explicitly assign the runner configuration to extend discovery without dropping coverage.")
    if (not any(p == "workflows" or p.startswith("workflows/") for p in paths)
            or not app_templates.in_tree(work)):
        return issues
    package = git.git(work, "show", "HEAD:package.json", check=False)
    try:
        command = json.loads(package.stdout)["scripts"]["worker"]
    except (ValueError, TypeError, KeyError):
        return issues
    match = re.fullmatch(r"tsx (?:\./)?([\w./-]+)", command) if isinstance(command, str) else None
    if not match or not git.within_write_roots(match[1], paths):
        return issues
    callers = ["package.json"]
    docker = git.git(work, "show", "HEAD:Dockerfile", check=False).stdout
    if 'CMD ["npm", "run", "worker"]' in docker or f'"{match[1]}"' in docker:
        callers.append("Dockerfile")
        compose = git.git(work, "show", "HEAD:docker-compose.yml", check=False).stdout
        if "target: worker" in compose:
            callers.append("docker-compose.yml")
    missing = [p for p in callers if not git.within_write_roots(p, paths)]
    if missing:
        issues.append(f"Assign the existing launch files {missing} to the owner replacing {match[1]}. "
                      "Keep the launchers aligned with that worker. Remove retired targets with their callers.")
    return issues


def _apply_graph(state, answer, work, change):
    """Apply one graph correction to the plan. Return the rejection, if any.

    The details stage and assembly both call this on the same stored revision
    and answer, so owners are specified against exactly the graph assembled.
    """
    from swarm import fix_targets
    answer = copy.deepcopy(answer)
    plan = state["plan"]
    if "fixCommands" in answer:
        scope = _build_scope(work, plan, incremental=bool(change))
        assignments = {cid for it in plan["items"] for cid in it.get("fixes", [])}
        required = {cid for cid in assignments & scope.keys() if not fix_targets.target(scope[cid])}
        selectors = answer["fixCommands"]
        if (not (Path(work) / fix_targets.REPAIR_MARKER).is_file() or not isinstance(selectors, dict)
                or set(selectors) != required or not required):
            return "Supply selectors only for " + ", ".join(sorted(required))
        originals = {c["id"]: c for c in plan["checks"]}
        answer = {"checks": [dict(originals.get(cid, scope[cid]), fixCommand=selector)
                             for cid, selector in selectors.items()]}
    return _patch(state, answer, {c["id"] for c in spec.read_checks(work)})


def _corrected_first(i, parts, ref, job_inputs):
    """Correct the graph, then specify owners against the corrected graph.

    Running both in one fork specified changed owners from the old graph.
    Assembly discarded those sections and every graph correction cost a
    second planning revision for the details alone.
    """
    from common.round_graph import PLAN_GRAPH
    params = {key: "${workflow.input." + ref + "." + key + "}" for key in job_inputs}
    steps = [dict(name="coding_agent", type="SIMPLE", taskReferenceName=ref, inputParameters=params),
             dict(name="swarm_coder_sections", type="SIMPLE", taskReferenceName="details",
                  inputParameters=dict(stage="details", request="${workflow.input.sectionsRequest}",
                                       graphAnswer="${" + ref + ".output.structured}")),
             dict(name=PLAN_GRAPH, type="SUB_WORKFLOW", taskReferenceName="detail_parts",
                  subWorkflowParam=dict(name=PLAN_GRAPH,
                                        workflowDefinition="${details.output.workflowDefinition}"))]
    request = {**i, "repairParts": sorted(parts)}
    return dict(name=PLAN_GRAPH, version=1, schemaVersion=2, tasks=steps,
                inputTemplate={ref: job_inputs, "sectionsRequest": request},
                outputParameters={"parts": {ref: {"structured": "${" + ref + ".output.structured}"}},
                                  "detailParts": "${detail_parts.output.parts}",
                                  "detailJobs": "${details.output.jobs}"})


def dispatch(i):
    from swarm import fix_targets, tasks
    details = i.get("stage") == "details"
    graph_answer = i.get("graphAnswer") if details else None
    if details:
        i = dict(i["request"])
    state = _state(i)
    plan = state["plan"]
    work = i["workdir"]
    run = i["runId"]
    feedback = i.get("feedback") or ""
    parts = set(i.get("repairParts") or [])
    change = i.get("assessment") or {}
    if graph_answer:
        # A rejected correction leaves the plan unchanged. Assembly reports it.
        _apply_graph(state, graph_answer, work, change)
    jobs, inputs, fork = {}, {}, []
    common = f"Request\n{i['description']}\nInterfaces\n{plan['contract']}\n"
    if i.get("steering"):
        common += "Active human and supervisor instructions\n" + json.dumps(i["steering"]) + "\n"
    if change:
        common += "Binding change assessment\n" + json.dumps(change) + "\n"
    checks = _build_scope(work, plan, incremental=bool(change))

    def add(ref, key, prompt, schema, assignment):
        jobs[ref] = key
        fork.append(dict(name="coding_agent", type="SIMPLE", taskReferenceName=ref))
        path = prompt_files.stash(work, ref, prompt, {"assignment": prompt})
        inputs[ref] = dict(assignment=assignment, worktreePath=work, templateKey="swarm_coder_section", promptPath=path,
                           modelRole="design", modelResolution=i["modelResolution"], skills=i.get("skills"),
                           sharedTree=True, effort="medium" if key in ("spec", "graph") else "low",
                           tools=[], allowedTools=[], allowedWriteRoots=[], schema=schema,
                           feedbackRunId=run, feedbackItem=key, spendRunId=run, spendAuthor="architect:" + key)

    if details:
        return _owner_jobs(i, state, plan, work, run, checks, common, feedback, parts, change,
                           jobs, inputs, fork, add, details=True)
    if not plan.get("items"):
        parts.add("graph")
        feedback += "\nSupply the missing workstreams, ownership and checks."
    from swarm import coder_rounds
    gaps = coder_rounds.graph_problems(plan["items"])
    if gaps:
        parts.add("graph")
        feedback += "\n" + "\n".join(gaps)
    # de8074b1 wrote the same owner's scenarios twice. The merged registry
    # already tells us which checks need an owner before any detail call.
    assigned = {name for it in plan["items"] for name in [*it.get("checks", []), *it.get("fixes", [])]}
    missing = sorted(checks.keys() - assigned)
    unresolved = {}
    if (Path(work) / fix_targets.REPAIR_MARKER).is_file():
        unresolved = {cid: checks[cid] for cid in sorted(assigned & checks.keys())
                      if not fix_targets.target(checks[cid])}
        if unresolved:
            parts.add("graph")
    if missing or assigned - checks.keys():
        parts.add("graph")
        feedback += (f"\nUnassigned build checks: {missing}. "
                     f"Assignments without a build check: {sorted(assigned - checks.keys())}.")
    suite = plan.get("projectTests") or {}
    suite_gap = (suite.get("wanted") and "checkId" in suite
                 and (suite.get("checkId") not in checks or not str(suite.get("where") or "").strip()))
    if suite_gap:
        parts.add("graph")
        feedback += ("\nGive projectTests.where and select a declared executable project test in "
                     f"projectTests.checkId. Available IDs: {sorted(checks)}")
    if "graph" in parts:
        # Merge only the changed records by id. Unchanged owners keep their exact scenarios.
        patch = contract_schema(tasks.PLAN_SCHEMA)
        patch["required"] = []
        for key in ("built", "contract"):
            patch["properties"].pop(key, None)
        if change:
            patch["properties"].pop("spec", None)
        empty = [it for it in plan["items"] if not it.get("checks") and not it.get("fixes") and not handoff(it, plan["items"])]
        if unresolved and not gaps and not suite_gap and assigned == checks.keys():
            # A general graph patch can repeatedly return unchanged owner
            # records while never supplying the missing repair selector.
            patch = record(fixCommands=record(**{cid: TEXT for cid in unresolved}))
            prompt = (common + "Supply only a direct single-test fixCommand for each listed ID. "
                      "Keep the suite and every QA target intact. Select a real case, or give the owner the "
                      "precise name of the new regression case to implement. Never return a whole suite. "
                      "Use the project's concrete test selector. Accepted forms\n"
                      + "\n".join(fix_targets._runners(work)) + "\n"
                      + json.dumps(unresolved) + "\n" + feedback)
        elif (empty and not suite_gap and assigned == checks.keys() and all(it.get("owns") for it in plan["items"])
                and not any(it.get("fixes") for it in plan["items"])):
            # 182286dc moved the only HTTP check back and forth between
            # two owners. No unassigned check exists. Only a new one can
            # close the gap without leaving another workstream untested.
            check = patch["properties"]["checks"]["items"]
            check["properties"]["testFiles"] = dict(NAMES, minItems=1, description=
                "Every literal project test path the owner must implement for this new command.")
            check["required"].append("testFiles")
            patch = record(newChecks=record(**{it["id"]: check for it in empty}))
            prompt = (common + "Give each listed workstream one new focused project check for its own files. "
                      "Return newChecks keyed by workstream ID. Use a distinct new check ID and a single "
                      "executable command per check. Specify the scenario, never write test code. The owner "
                      "will implement the check. Assign every new test path used by the command in testFiles. "
                      "Keep existing assignments intact.\nWorkstreams\n" +
                      json.dumps(empty) + "\nExisting checks\n" + json.dumps(list(checks.values())) + "\n" + feedback)
        elif missing and assigned and not gaps and not suite_gap and not assigned - checks.keys() and all(
                it.get("checks") or handoff(it, plan["items"]) for it in plan["items"]):
            # A missing edge needs an owner choice. Asking for a complete replacement
            # item in dffd406a yielded the unchanged record on every attempt.
            owner = {"type": "string", "enum": [item["id"] for item in plan["items"] if not shared_setup(item, plan["items"])]}
            patch = record(assignments=record(**{cid: owner for cid in missing}))
            prompt = (common + "Assign each missing build check to the existing workstream that has all "
                      "its inputs. An overall suite belongs to the integration workstream. Return only the "
                      "check ID to owner ID mapping in assignments.\n" + json.dumps(plan["items"]) +
                      "\nUnassigned checks\n" + json.dumps([checks[k] for k in missing]))
        else:
            prompt = (common + "Repair every graph and command error below together. "
                      "Keep independent owners concurrent when their interface is known and their unit checks can run in isolation. "
                      "Give cross-component checks to integration. Return changed fields only. For items and checks return only changed records, whole, under "
                      "their original ids. Preserve ownership, coverage and the contract wherever unaffected. "
                      "Use retireChecks for a superseded ID and update every reference. Do not remove test coverage. "
                      "A native check command is a single invocation without shell operators. "
                      "Component details and specification files are handled separately.\n" + feedback +
                      "\nBuild checks only\n" + json.dumps(list(checks.values())) + "\nPlan\n" + json.dumps(plan) +
                      "\nEvery build check ID must occur exactly once in an item's checks or fixes. "
                      "For each unassigned ID return the updated owner ITEM with that ID added to its checks array. "
                      "Listing the check definition alone does not assign it. Unassigned IDs: " +
                      json.dumps(missing))
        if _spec_kind(plan, i) == "openspec":
            from common import openspec_spec
            requirements, errors = openspec_spec.read(work)
            if requirements and not errors:
                prompt += ("\nThe OpenSpec requirements are fixed. Include the exact scenario names in the "
                           "covers array on each check that exercises them. Preserve the test commands for "
                           "unchanged behavior. Update the affected check records, never the specification.\n"
                           + json.dumps(requirements))
        add("correct_graph", "graph", prompt, patch, "Correct the affected owners, checks and dependencies in the current plan.")
        if i.get("inlineWorkflow"):
            return dict(jobs=dict(jobs), workflowDefinition=_corrected_first(
                i, parts, "correct_graph", inputs["correct_graph"]))
    return _owner_jobs(i, state, plan, work, run, checks, common, feedback, parts, change,
                       jobs, inputs, fork, add, details=False)


def _owner_jobs(i, state, plan, work, run, checks, common, feedback, parts, change,
                jobs, inputs, fork, add, *, details):
    from swarm import tasks
    # Without a graph correction, owners are specified directly. Executions bound
    # to the old dynamic fork still run a correction concurrently; assembly then
    # discards sections whose assignment changed.
    for n, item in enumerate(plan["items"]):
        key = "owner/" + item["id"]
        if key in state["sections"] and key not in parts:
            continue
        names = list(dict.fromkeys([*item.get("checks", []), *item.get("fixes", [])]))
        if shared_setup(item, plan["items"]):
            continue
        if not names or any(name not in checks for name in names):
            continue
        names = [name for name in names if name not in item.get("retainedChecks", [])]
        prompt = (common + "Describe this component's responsibilities, interface and edge cases in a few "
                  "sentences. Return one precise scenario per listed check, with real inputs, expected outputs "
                  "and a meaningful negative control. Preserve every requirement. No code.\n"
                  + json.dumps(item) + "\n" + json.dumps([checks[k] for k in names]))
        if not names:
            prompt += "\nThe existing suite is retained. Describe only the delta and its test cases in design."
        if feedback:
            prompt += "\nCorrection\n" + feedback
        add(f"detail_{n}_{tasks._ref(item['id'])}".replace("-", "_"), key, prompt,
            record(design=TEXT, **({"scenarios": record(**{name: TEXT for name in names})} if names else {})),
            f"Specify the interface and test scenarios for {item['id']}. Assigned checks: {', '.join(names) or 'existing suite'}.")
    kind = _spec_kind(plan, i)
    writing = change.get("action") in ("CREATE", "UPDATE") if change else kind in ("tla", "openspec")
    if writing and ("spec" in parts or not state["documents"]):
        if kind == "tla":
            guide = (spec.TLA_MODEL_GUIDE +
                     "\nReturn ONLY .cc/spec/<Module>.tla, .cc/spec/<Module>.cfg and "
                     ".cc/spec/abstraction.json. No coverage files. The harness runs TLC. "
                     "Model the essential safety property with a small finite abstraction. "
                     "Bound every sequence, counter, stack and history in the actions themselves. "
                     "Use a single representative of each independent type where possible. "
                     "Target fewer than 1000 transitions. If the graph was too large, simplify the "
                     "state representation and actions in the .tla file, keeping the invariants and mutants.")
        else:
            guide = spec.OPENSPEC_GUIDE + ("\nReturn only .cc/openspec/specs/<capability>/spec.md files. "
                    "The graph planner owns coverage. Never return a check, test or coverage file. "
                    "Use these assigned scenario names.\n") + json.dumps(
                {k: c.get("covers", []) for k, c in checks.items()})
        prompt = common + guide + "\nReturn only specification files. No examples, README, scripts, adapter or implementation."
        sources = _sources(work, kind)
        if sources:
            prompt += "\nChange only affected files. Preserve unrelated requirements.\n" + json.dumps(sources)
        if feedback:
            prompt += "\nCorrect the rejected output.\n" + feedback
        schema = record(documents=dict(rows(path=dict(TEXT, pattern=SPEC_PATH[kind]), content=TEXT), minItems=1))
        files = state["documents"]
        if kind == "tla" and any(path.endswith(".tla") for path in files) and "transitions" in feedback:
            # dffd406a repeatedly resubmitted the same one-element configuration.
            # Ask for the bounded actions explicitly, with a coherent config and mapping.
            schema = record(**{path: TEXT for path in files})
            prompt += ("\nReturn the complete corrected files keyed by path. Reducing the constants alone "
                       "was insufficient. Change the actions in the module to bound growth. Avoid multiplying "
                       "independent histories. Preserve the safety properties and their mutants.")
        purpose = ("Write a bounded TLA+ model, its TLC configuration and the mapping to application behavior."
                   if kind == "tla" else "Write the affected OpenSpec requirements and observable scenarios.")
        if sources:
            purpose = "Revise the existing specification. " + purpose
        add("model_" + kind, "spec", prompt, schema, purpose)
    if not jobs and details:
        # Every owner already has its section and no specification is due.
        from common.round_graph import PLAN_GRAPH
        noop = dict(name="none", taskReferenceName="none", type="INLINE",
                    inputParameters=dict(evaluatorType="graaljs", expression="true"))
        return dict(jobs={}, workflowDefinition=dict(name=PLAN_GRAPH, version=1, schemaVersion=2,
                                                     tasks=[noop], outputParameters={"parts": {}}))
    if not jobs:
        # A draft with no runnable assignment is itself a graph correction.
        return dispatch({**i, "repairParts": ["graph"], "feedback": feedback +
                         "\nGive each implementation or integration workstream named executable checks and supply every missing check."})
    if i.get("inlineWorkflow"):
        from common.round_graph import PLAN_GRAPH
        leaves = []
        results = {}
        for task in fork:
            ref = task["taskReferenceName"]
            params = {key: "${workflow.input." + ref + "." + key + "}" for key in inputs[ref]}
            leaves.append({**task, "inputParameters": params})
            results[ref] = {"structured": "${" + ref + ".output.structured}"}
        steps = leaves if len(leaves) == 1 else [
            dict(name="fork", type="FORK_JOIN", taskReferenceName="plan_sections",
                 forkTasks=[[leaf] for leaf in leaves]),
            dict(name="join", type="JOIN", taskReferenceName="sections_join", joinOn=list(jobs))]
        definition = dict(name=PLAN_GRAPH, version=1, schemaVersion=2, tasks=steps, inputTemplate=inputs,
                          outputParameters={"parts": results})
        return dict(jobs=jobs, workflowDefinition=definition)
    # Executions already bound to the previous parent still read its fork inputs.
    return dict(jobs=jobs, dynamicTasks=fork, dynamicTasksInput=inputs)


SPEC_PATH = {
    "tla": r"^\.cc/spec/(?:[A-Za-z][A-Za-z0-9_]*\.(?:tla|cfg)|abstraction\.json)$",
    "openspec": r"^\.cc/openspec/specs/[a-zA-Z0-9_-]+/spec\.md$",
}


def _write(work, name, text):
    root = Path(work).resolve()
    target = root / name
    if target.resolve() != target or not target.is_relative_to(root):
        raise ValueError(f"Unsafe design path {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.read_text() == text:
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, mode="w", delete=False) as f:
        f.write(text)
    os.replace(f.name, target)


def _patch(state, patch, existing):
    plan = state["plan"]
    changed = set()
    if "newChecks" in patch:
        additions = patch["newChecks"]
        owners = {it["id"]: it for it in plan["items"] if not it.get("checks") and not it.get("fixes") and not handoff(it, plan["items"])}
        ids = {row["id"] for row in additions.values()}
        if (set(additions) != set(owners) or len(ids) != len(owners)
                or ids.intersection(existing) or ids.intersection(row["id"] for row in plan["checks"])):
            return "Give each untested workstream a distinct new check ID. All existing check IDs are already assigned."
        for name, row in additions.items():
            owners[name]["checks"] = [row["id"]]
            # Use only paths the architect explicitly assigned. A command
            # argument may refer to another owner's input or an existing file.
            check = dict(row)
            files = check.pop("testFiles", [])
            owners[name]["owns"] = list(dict.fromkeys([*owners[name]["owns"], *files]))
            plan["checks"].append(check)
            state["sections"].pop("owner/" + name, None)
        return
    for name, owner in patch.pop("assignments", {}).items():
        item = next(it for it in plan["items"] if it["id"] == owner)
        if name not in item["checks"]:
            item["checks"].append(name)
            changed.add(owner)
    for key in ("checks", "items"):
        by_id = {row["id"]: row for row in plan[key]}
        for row in patch.get(key, []):
            if row != by_id.get(row["id"]):
                changed.add(row["id"])
                by_id[row["id"]] = row
        plan[key] = list(by_id.values())
    # 156bac63 renamed a proposed check. It is still in the draft, not in the
    # previous repository inventory processed by merge_checks.
    retired = set(patch.get("retireChecks", []))
    if retired:
        patch["retireChecks"] = sorted(set(plan.get("retireChecks", [])) | retired)
        plan["checks"] = [check for check in plan["checks"] if check["id"] not in retired]
    for item in plan["items"]:
        if changed.intersection([item["id"], *item.get("checks", []), *item.get("fixes", [])]):
            state["sections"].pop("owner/" + item["id"], None)
    plan.update({k: v for k, v in patch.items() if k not in ("items", "checks", "contract", "built")})


def assemble(i, revision):
    state = _state(i)
    work, plan = i["workdir"], state["plan"]
    change = i.get("assessment") or {}
    issues = {}
    original_items = {row["id"]: copy.deepcopy(row) for row in plan.get("items", [])}
    original_checks = {row["id"]: copy.deepcopy(row) for row in plan.get("checks", [])}
    # Apply the graph correction first. An owner may finish concurrently on an
    # assignment whose paths or test contract changed while it was planning.
    # Sections dispatched after the graph correction were specified against the
    # corrected graph and need no staleness check.
    after_graph = i.get("detailJobs") or {}
    jobs = {**i["jobs"], **after_graph}
    parts = {**(i.get("parts") or {}), **(i.get("detailParts") or {})}
    for ref, key in sorted(jobs.items(), key=lambda pair: pair[1] != "graph"):
        # Dynamic task references may be suffixed with their Conductor loop iteration.
        answer = next((o.get("structured") for k, o in parts.items()
                       if k == ref or re.fullmatch(re.escape(ref) + r"__\d+", k)), None)
        if not answer:
            issues[key] = f"Missing structured response for {key}"
        elif key == "graph":
            problem = _apply_graph(state, answer, work, change)
            if problem:
                issues["graph"] = problem
        elif key == "spec":
            if change and change["action"] not in ("CREATE", "UPDATE"):
                raise ValueError("This assessment does not authorize specification writes")
            documents = answer.get("documents")
            if documents is None:
                documents = [dict(path=k, content=v) for k, v in answer.items() if k in state["documents"]]
            kind = _spec_kind(plan, i)
            invalid = [doc["path"] for doc in documents if not re.fullmatch(SPEC_PATH.get(kind, "(?!)"), doc["path"])]
            if invalid or not documents:
                issues[key] = f"Return only {kind} specification files. Rejected paths: {invalid or 'empty response'}."
                continue
            for doc in documents:
                path = doc["path"]
                state["documents"][path] = doc["content"]
        else:
            owner = key.removeprefix("owner/")
            current = next((row for row in plan["items"] if row["id"] == owner), None)
            if not current:
                continue
            if ref in after_graph:
                state["sections"][key] = answer
                continue
            fields = ("checks", "fixes", "owns", "brief", "title")
            if any(original_items.get(owner, {}).get(f) != current.get(f) for f in fields):
                continue
            checks_by_id = {row["id"]: row for row in plan.get("checks", [])}
            assigned = [*current.get("checks", []), *current.get("fixes", [])]
            if all(original_checks.get(cid) == checks_by_id.get(cid) for cid in assigned):
                state["sections"][key] = answer
    if not change or change["action"] in ("CREATE", "UPDATE"):
        for path, content in state["documents"].items():
            _write(work, path, content)
    if change:
        plan["spec"] = {"kind": change["kind"], "why": change["why"]}
    scope = _build_scope(work, plan, incremental=bool(change))
    result = copy.deepcopy(plan)
    _bind_suite(result, scope, issues)
    for build in result.get("sharedBuilds") or []:
        for item in result["items"]:
            if set(build["consumers"]).intersection(item.get("checks") or []):
                item["brief"] += ("\nConductor prepares this declared build once per attempt: " + json.dumps(build)
                                  + ". Its checks consume the sealed directory at CSF_DEP_" + build["id"].upper()
                                  + ". Ensure all referenced inputs are present. Tests must use the prepared artifact.")
    checks = {row["id"]: row for row in result["checks"]}
    docs = ["# Architecture", result["contract"]]
    for item in result["items"]:
        key = "owner/" + item["id"]
        if handoff(item, result["items"]) and not (item.get("checks") or item.get("fixes")):
            docs += ["## " + item["title"], item["brief"]]
            continue
        section = state["sections"].get(key)
        if not section:
            issues.setdefault(key, f"Complete the missing design for {item['id']}")
            continue
        docs += ["## " + item["title"], section["design"]]
        for name, scenario in section.get("scenarios", {}).items():
            if name in checks:
                checks[name]["scenario"] = scenario
            docs.append(f"**{name}**  {scenario}")
    content = "\n\n".join(docs) + "\n"
    write_design = change["writeDesign"] if change else (
        i.get("design") == "always" or (i.get("design") != "none" and result["design"]["docs"]))
    if write_design or not change:
        _write(work, ".cc/design.md", content)
    else:
        # Keep the project design intact. The shared contract travels once in specBrief.
        for item in result["items"]:
            section = state["sections"].get("owner/" + item["id"], {})
            item["incrementalBrief"] = True
            item["brief"] += "\n" + section.get("design", "")
    if write_design:
        _write(work, "design/workstreams.md", content)
        result["design"]["docs"] = ["design/workstreams.md"]
    else:
        result["design"]["docs"] = []
    blackboard.backend_from_env().put(f"coder-plans/{i['runId']}/{revision}", json.dumps(state).encode())
    return {"revision": revision, "result": {"structured": result}, "issues": issues}


@worker_task(task_definition_name="swarm_coder_sections")
def swarm_coder_sections(task):
    try:
        return ok(task, dispatch(task.input_data))
    except Exception as exc:
        return fail(task, "swarm_coder_sections", exc, terminal=isinstance(exc, ValueError))


@worker_task(task_definition_name="swarm_coder_assemble")
def swarm_coder_assemble(task):
    try:
        return ok(task, assemble(task.input_data, task.task_id))
    except Exception as exc:
        return fail(task, "swarm_coder_assemble", exc, terminal=isinstance(exc, ValueError))

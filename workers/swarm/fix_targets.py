"""Executable local test selectors for repairs. A check id can name a whole CI job (R021)."""
from pathlib import Path
import json
import os
import re

REPAIR_MARKER = ".cc-cache/targeted-repair"
UNRESOLVED = "Test target unresolved"
FIX_KINDS = ("fix", "repair", "defect")
# The checks the harness computes itself at every measurement (swarm/measure.py, each with a `harness:` command): no
# repair is their target, because every measurement recomputes them. As a target each was marked "Test target
# unresolved" and red in 0 s beside its own pass, and no agent could turn it green: todo-app run R082 handed out
# a repair for template-conforms in rounds 2, 3 and 4 and asked for more money (2026-12-19).
HARNESS_COMPUTED = frozenset({"merge-conflicts-resolved", "design-matches-product", "design-matches-theme",
                              "template-conforms"})
# The spec's own checks: TLC on the model and the replay of its traces through the adapter. A measurement runs them
# through the spec (`_run_formal`), never by a test selector: given one, the repair of a red replay was "Test target
# unresolved" in 0 s, the spec never ran again, and build R179 handed out the same red-spec item in rounds 2 to 20
# while all 383 traces conformed from round 3 (2026-12-20). A round that repairs them is measured as any round is.
SPEC_CHECKS = frozenset({"spec-proof", "spec-conformance"})


def is_fix(item: dict) -> bool:
    return bool(item.get("fixes")) or item.get("kind") in FIX_KINDS


# Match the whole command. Accept one concrete test invocation, with no other task,
# glob, script indirection, test-discovery directory or user-supplied runner flags.
_ID = r"[A-Za-z_][\w]*"
_PATH = r"(?:\./)?(?:\.?[\w-]+/)*[\w][\w.-]*"
_SELECTORS = [
    # A delegated repair selected one unittest method. A module,
    # class, discovery command or extra argument would widen the repair.
    rf"python3? -m unittest (?:{_ID}\.){{2,}}test\w*",
    rf"(?:pytest|python3? -m pytest) {_PATH}\.py(?:::{_ID}){{1,2}}",
    rf"(?:\./gradlew|gradle) (?:(?::[\w-]+)+:|:?)(?:test|integrationTest) --tests (?:{_ID}\.)+{_ID}",
    rf"(?:\./mvnw|mvn)(?: -pl [\w-]+(?:/[\w-]+)*)? -Dtest={_ID}#{_ID} test",
    rf"go test (?:\.|\./[\w-]+(?:/[\w-]+)*) -run \^Test\w+\$",
    # A single Cargo package, one test binary and one exact case. Cargo
    # accepts substring filters and even empty selections with exit zero.
    rf"cargo test -p [\w][\w-]* (?:--lib|--test [\w][\w-]*) {_ID}(?:::{_ID})* -- --exact",
    rf"node --test {_PATH}\.(?:js|cjs|mjs)",
    rf"(?:npx --no-install )?(?:vitest run|jest --runTestsByPath) {_PATH}\.(?:[jt]sx?|mjs|cjs)",
]


class UnresolvedTarget(ValueError):
    """No local command can prove this repair within its selected scope."""


def _qa_test(command: object) -> bool:
    return isinstance(command, str) and re.fullmatch(
        r"\.cc-cache/bin/qa-run --tree -- node \.cc/qa/tests/[\w-]+/[\w-]+\.mjs", command, re.ASCII) is not None


def valid(command: object) -> bool:
    if not isinstance(command, str):
        return False
    runner = ".cc-cache/bin/qa-run --tree -- "
    if command.startswith(runner):
        command = command.removeprefix(runner)
        # QA records each requirement as one standalone script inside its charter's folder.
        if re.fullmatch(r"node \.cc/qa/tests/[\w-]+/[\w-]+\.mjs", command, re.ASCII):
            return True
    return any(re.fullmatch(pattern, command, re.ASCII) for pattern in _SELECTORS)


# One of the lead's own check scripts, run as it is: no arguments, nothing chained, nothing outside `.cc/checks/`.
# Accepted only when the lead declares it in a check's `fixCommand`, never as a bare `command`: a script named like a CI
# job can run the whole suite (R021), and the lead who declares one answers for keeping it to the failing check.
# Run R088's lead set fixCommand to its report check's script and was refused in every round, so the check could
# never go green and the same repair was handed out until the round cap (2026-12-08).
# Each interpreter with the extensions the plan may give a check file (swarm_plan.md: `.mjs`, `.cjs`, `.sh` or `.py`,
# never `.js`). The name cannot hold `/`, so the script is always directly in `.cc/checks/`.
_CHECK_SCRIPT = r"(?:(?:bash|sh) \.cc/checks/[\w-][\w.-]*\.sh|python3? \.cc/checks/[\w-][\w.-]*\.py" \
                r"|node \.cc/checks/[\w-][\w.-]*\.[cm]js)"


def declared_script(command: object) -> bool:
    # The same script through QA's runner (a fresh copy of the tree, the app started) runs no more than the script:
    # fix run R014's lead moved a QA test into `.cc/checks/` and ran it so, and it was refused as no target.
    if isinstance(command, str):
        command = command.removeprefix(".cc-cache/bin/qa-run --tree -- ")
    return isinstance(command, str) and re.fullmatch(_CHECK_SCRIPT, command, re.ASCII) is not None


def target(check: dict) -> str | None:
    """The command that proves a repair of ``check``: a test selector, or a check script the lead declared in
    ``fixCommand``. None when it has neither. The one rule for what a repair may run: the plan gate asks it of a
    planned check, and a measurement asks it again of the check it is about to run (``runnable``)."""
    fix, command = check.get("fixCommand"), check.get("command")
    if _qa_test(command):
        # A QA test runs only through qa-run (a fresh copy of the tree, the app started, QA's kit): any other
        # command for it, a valid selector like `node --test` included, runs it where it can only fail.
        return command
    if declared_script(fix) or valid(fix):
        return fix
    # A fixCommand that is no target never hides a command that is one. Fix run R014's lead gave each QA test's
    # check (`qa-run --tree -- node .cc/qa/tests/…mjs`, a target) the bare `node .cc/qa/tests/…mjs` as its
    # fixCommand: its plan was refused three times, and no fix's test ran in two rounds (2026-12-20).
    return command if valid(command) else None


def runnable(check: dict) -> bool:
    """Whether a check ``selected`` gave may run: its ``command`` is the target its own declaration gives. A check
    carries its ``fixCommand`` to the task that runs it, so a script runs only when the lead declared it there; no
    flag beside the command can vouch for it."""
    cmd = target(check)
    return cmd is not None and cmd == check.get("command")


def selected(check: dict) -> dict:
    # `checkCommand`: what the check itself runs, so a rejection can say why it is not a target (unresolved_reason).
    return {**check, "command": target(check) or UNRESOLVED, "fixTarget": True,
            **({"checkCommand": check["command"]} if check.get("command") and not target(check) else {})}


_JS_TEST = re.compile(r"(?:^|/)[\w.-]+\.(?:test|spec)\.(?:[jt]sx?|mjs|cjs)$")


def owned_selector(work: str, item: dict) -> str | None:
    """The target a repair's own item declares, when its lead gave the check none: the one test file the item `owns`,
    run by the project's JS test runner (vitest or jest, from `package.json`), as the selector the lead would have
    written. Run R192's lead handed out a fix of one vitest file for the template's check (`sh scripts/check.sh`,
    a whole suite) with no `fixCommand`; round 2 measured it as Test target unresolved, as run R082's
    template-conforms was in four rounds, and the fix could never be proven (2026-12-19). None for any other case:
    more than one test file, a runner it cannot tell, or a language whose selector names a test (pytest, go)."""
    owned = [str(f) for f in item.get("owns") or [] if _JS_TEST.search(str(f))]
    if len(owned) != 1 or not os.path.isfile(os.path.join(work, owned[0])):
        return None
    try:
        with open(os.path.join(work, "package.json"), encoding="utf-8") as fh:
            pkg = json.load(fh)
    except (OSError, ValueError):
        return None
    deps = {**(pkg.get("devDependencies") or {}), **(pkg.get("dependencies") or {})} if isinstance(pkg, dict) else {}
    runner = "vitest run" if "vitest" in deps else "jest --runTestsByPath" if "jest" in deps else None
    command = f"npx --no-install {runner} {owned[0]}" if runner else None
    return command if command and valid(command) else None


def review_only_ids(run: str, names, checks: list[dict]) -> set[str]:
    """Only findings actually recorded by this run and without a registered check belong to skill review."""
    from common import blackboard, skill_review
    candidates = {n for n in names if isinstance(n, str) and n.startswith(skill_review.PREFIX)}
    if not run or not candidates:
        return set()
    registered = {c["id"] for c in checks}
    known = {f["id"] for row in blackboard.read_facts(run, kind=skill_review.PASS_KIND)
             for f in ((row.get("data") or {}).get("pass") or {}).get("findings") or [] if f.get("id")}
    return {n for n in candidates & known if n not in registered
            and not any(cid.startswith(f"verify-{n}-") for cid in registered)}


def for_items(work: str, items: list[dict], run: str = "") -> list[dict]:
    """The checks a round's fix items name, each with the command that proves it. In a repair run (a CI failure or a
    pull request to fix, ``REPAIR_MARKER``) a check runs only by a single-test target, and one without is "Test target
    unresolved": its check can be a whole CI job (R021). In a build, a check a fix names runs by the narrower
    command its lead declared when there is one, and otherwise as itself, as it runs in every other round: it is never
    refused and no red is made up for it. Builds refused their own checks 309 times in 9 runs, each a red that nothing
    had run and that no implementer could turn green (run R121: the same 9 checks in 4 rounds, 8 items, $41;
    2026-12-21)."""
    from swarm import spec
    repair = os.path.isfile(os.path.join(work, REPAIR_MARKER))
    checks = spec.read_checks(work)
    findings = review_only_ids(run, (n for it in items for n in it.get("fixes") or []), checks)
    result = {}
    computed = False
    for item in items:
        names = item.get("fixes") or []
        computed = computed or any(n in HARNESS_COMPUTED | SPEC_CHECKS for n in names)
        if not names and repair:
            key = str(item.get("id") or "repair-target")
            result[key] = selected({"id": key})
        for name in names:
            if name in findings or name in HARNESS_COMPUTED | SPEC_CHECKS:
                continue
            found = [c for c in checks if c["id"] == name or c["id"].startswith(f"verify-{name}-")]
            if not found and repair:
                found = [{"id": name}]
            for c in found:
                if spec.build_runs(work, c):
                    # A workstream's command is part of its immutable graph. Deriving a
                    # different selector after the owner creates a file made ea069217
                    # pass locally but lose its evidence at the handoff.
                    derived = None if item.get("workstreamChecks") or target(c) else owned_selector(work, item)
                    chosen = {**c, "fixCommand": derived} if derived else c
                    result[c["id"]] = selected(chosen) if repair or target(chosen) else c
    if repair and not result and not findings and not computed:
        result["repair-target"] = selected({"id": "repair-target"})
    return list(result.values())


def _roadmap_build(run: str, work: str) -> bool:
    """An older console inherited repair=True from a product review it continued.

    Require the original committed roadmap and an exact match of the entire generated
    request. A PR, CI failure, arbitrary prompt or unavailable history stays targeted.
    """
    from common import conductor_config, git, product
    if not re.fullmatch(r"[a-fA-F0-9-]{36}", run):
        return False
    try:
        workflow = conductor_config.api("GET", f"/workflow/{run}?includeTasks=false")
        inputs = workflow.get("input") or {}
        prior = inputs.get("continueFrom") or ""
        from common.worker_domain import BUILD_TYPES
        if (workflow.get("workflowName") not in BUILD_TYPES or inputs.get("repair") is not True
                or not re.fullmatch(r"[a-fA-F0-9-]{36}", prior)
                or int(inputs.get("ciRound") or 0) or any(inputs.get(k) for k in
                    ("ciFailed", "link", "pr", "pullRequest", "startFrom", "mergeBranch"))):
            return False
        source = conductor_config.api("GET", f"/workflow/{prior}?includeTasks=false")
        if source.get("workflowName") != "product" or not (source.get("input") or {}).get("review"):
            return False
        handoff = (source.get("output") or {}).get("sourceHandoff") or {}
        commit = handoff.get("commit") or ""
        if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
            return False
        roadmap = git.git(work, "show", f"{commit}:{product.ROADMAP}", check=False)
        if roadmap.code or not roadmap.stdout:
            return False
        steps = [("## " + part).strip() for part in roadmap.stdout.split("\n## ")[1:]]
        return any(inputs.get("description") == product.build_request(steps, n, True)
                   for n in range(1, len(steps)))
    except (OSError, AttributeError, ValueError, TypeError):
        return False


def round_targets(run: str, work: str) -> list[dict] | None:
    from swarm import tasks
    from common import blackboard
    marker = Path(work) / REPAIR_MARKER
    repair = marker.is_file()
    if repair and run:
        from common import measure_plan
        previous = measure_plan.last_measurement(work).get("results") or []
        if any(r.get("command") == UNRESOLVED for r in previous) and _roadmap_build(run, work):
            try:
                marker.replace(marker.with_name("superseded-roadmap-marker"))
            except FileNotFoundError:
                pass  # A concurrent retry already restored the build scope.
            blackboard.post_fact(run, "harness", "verification_scope",
                                 {"mode": "build", "reason": "Matched the original product roadmap handoff"})
            repair = False
    if not run:
        return for_items(work, []) if repair else None
    facts = blackboard.read_facts(run, kind=tasks.ROUND_KIND)
    # Continued runs may offset Conductor's loop iteration. The most recently
    # dispatched round is the one being measured, including its post-review pass.
    rows = [f.get("data") or {} for f in facts if (f.get("data") or {}).get("compiled")]
    items = rows[-1]["items"] if rows else []
    if repair or (items and all(is_fix(it) for it in items)):
        targets = for_items(work, items, run)
        named = [n for it in items for n in it.get("fixes") or []]
        if not targets and named and all(n in HARNESS_COMPUTED | SPEC_CHECKS for n in named):
            return None  # repairs of what the harness computes: measured as any round is, the harness checks recomputed
        return targets
    return None


def verification_targets(run: str, work: str) -> list[dict] | None:
    """A build's final gate verifies the delivered build. A round with only skill findings has no executable
    repair scope to impose on that gate (R232). Explicit repair runs stay scoped in every round."""
    targets = round_targets(run, work)
    if targets == [] and not (Path(work) / REPAIR_MARKER).is_file():
        return None
    return targets


def _runners(work: str) -> list[str]:
    """The selector forms this project's test runners accept, filled in as far as the tree tells."""
    forms = []
    try:
        with open(os.path.join(work, "package.json"), encoding="utf-8") as fh:
            pkg = json.load(fh)
        deps = {**(pkg.get("devDependencies") or {}), **(pkg.get("dependencies") or {})}
    except (OSError, ValueError, AttributeError, TypeError):  # TypeError: a package.json whose field is a list
        deps = {}
    if "vitest" in deps:
        forms.append("`npx --no-install vitest run <the failing test file>` (e.g. `npx --no-install vitest run src/routes/App.test.tsx`)")
    if "jest" in deps:
        forms.append("`npx --no-install jest --runTestsByPath <the failing test file>`")
    exists = lambda f: os.path.isfile(os.path.join(work, f))  # noqa: E731
    if exists("go.mod"):
        forms.append("`go test ./<package> -run ^TestName$`")
    if exists("Cargo.toml"):
        forms.extend(["`cargo test -p PACKAGE --lib module::case -- --exact`",
                      "`cargo test -p PACKAGE --test TARGET case -- --exact`"])
    if exists("pyproject.toml") or exists("setup.py") or exists("pytest.ini"):
        forms.append("`python3 -m pytest <tests/test_file.py>::<test_name>`")
    if any(Path(work).glob("test*.py")) or any(Path(work).glob("tests/test*.py")):
        forms.append("`python3 -m unittest <module>.<TestCase>.<test_method>`")
    if exists("gradlew") or exists("build.gradle") or exists("build.gradle.kts"):
        forms.append("`./gradlew :<module>:test --tests <package.Class.method>`")
    if exists("pom.xml"):
        forms.append("`mvn -Dtest=<Class>#<method> test`")
    return forms or ["`node --test <test file>.mjs`", "`python3 -m pytest <file.py>::<test>`", "`go test ./<pkg> -run ^TestName$`"]


def unresolved_reason(work: str, check: dict) -> str:
    """Why a repair's check cannot be its target, and what would be: a rejection that says only "unresolved" left
    the lead of run R192 nothing to act on (the person's rule, 2026-12-19: never reject without the alternative)."""
    cid = str(check.get("id") or "the check")
    cmd = str(check.get("fixCommand") or check.get("checkCommand") or check.get("command") or "")
    qa_test = re.search(r"node (\.cc/qa/tests/[\w-]+/[\w-]+\.mjs)", cmd)
    if qa_test:
        # A QA test runs only through qa-run (a fresh copy of the tree, the app started): its check's command is the
        # target, and no runner form below applies (run R014's agents were offered `go test -run`).
        return (f"{UNRESOLVED} for `{cid}`: a QA test runs only through qa-run. Give `{cid}` the `command` "
                f"`.cc-cache/bin/qa-run --tree -- node {qa_test.group(1)}` in `.cc/checks.json` and no `fixCommand`. "
                "Nothing was run.")
    why = (f"`{cmd}` is not one test: a repair is proven by the test it fixes alone, not by a whole suite or a script "
           f"that runs one" if cmd and cmd != UNRESOLVED else "it names no command to run")
    return (f"{UNRESOLVED} for `{cid}`: {why}. To prove this repair, either set `fixCommand` on `{cid}` in "
            f"`.cc/checks.json` to the failing test alone, in one of these forms: " + "; ".join(_runners(work))
            + f"; or give the fix item `owns` naming the one test file it changes (the harness then runs that file "
              f"with the project's runner); or, for a check that is the lead's own script, its script under "
              f"`.cc/checks/` with no arguments. Nothing was run.")

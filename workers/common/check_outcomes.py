"""Distinguish evidence about a product from failure to execute its check."""
import re
from common import runner_evidence
import shlex
from pathlib import Path

ROUTES = {
    "PASS": ("reviewer", "Review the completed implementation."),
    "ASSERTION_FAILED": ("implementer", "Correct the behavior demonstrated by the failing assertion."),
    "INVALID_CHECK": ("check author", "Correct the check, its project directory or its selector."),
    "DEPENDENCY_BLOCKED": ("harness", "Restore dependency resolution and rerun the same selector."),
    "PERMISSION_BLOCKED": ("permission system", "Request the specific missing permission and await a grant."),
    "INFRA_FAILURE": ("harness", "Restore the runner and retry after recovery."),
    "UNRESOLVED": ("architect", "Establish what ran and recover the missing evidence."),
}
_INVALID = re.compile(r"Cannot locate tasks|project .* not found in root project|No tests (?:found|matching|were found|to run)"
                      r"|ERROR collecting |ERROR: (?:not found|file or directory not found)|Test target unresolved"
                      r"|deps (?:gradle|maven): no (?:gradlew|mvnw|pom.xml|Gradle project)|invalid choice:"
                      r"|device operation refused|unrecognized arguments:|Unknown command-line option", re.I)
_DEPENDENCY = re.compile(r"ModuleNotFoundError:|ERR_MODULE_NOT_FOUND|MODULE_NOT_FOUND|: No module named "
                         r"|Could not resolve all (?:files|dependencies)|Could not resolve dependencies|Could not download"
                         r"|\bsource tree not found at |\bgot (?:download|fetch)-failed\b")
# Match the failing resource, even inside a wrapped spec replay. Generic exit
# codes, arbitrary last lines and shared check-name prefixes are not diagnoses.
_RESOURCE = re.compile(
    r"(?:No module named ['\"][\w.-]+['\"]|Cannot find (?:module|package) ['\"][^'\"]+['\"]"
    r"|Could not resolve [\w.:-]+:[\w.:-]+|[\w.-]+: git ref mismatch: pinned [\w.-]+"
    r"|cannot find install-sh, install.sh, or shtool in [^\n]+?"
    r"(?=\\n|\n|$)|[\w./+-]+: command not found)", re.I)


def diagnosis(row):
    """A stable cause for grouping. Preserve distinct evidence when no cause can be identified."""
    output = str(row.get("output") or "")
    outcome = row.get("outcome")
    if row.get("dependencyBlocked") and row.get("failedProducer"):
        return "preparation", str(row["failedProducer"])
    match = _RESOURCE.search(output)
    if match and outcome in (None, "UNRESOLVED", "INFRA_FAILURE", "DEPENDENCY_BLOCKED"):
        return "prerequisite", match[0]
    if outcome == "INVALID_CHECK" and str(row.get("command")) == "Test target unresolved":
        return "selector", "missing repair selector"
    if outcome == "ASSERTION_FAILED":
        # Only identical assertion evidence may travel together.
        return "assertion", output.strip() or str(row.get("id"))
    if outcome in ROUTES and outcome != "PASS":
        return outcome.lower(), str(row.get("id"))
    return "", ""


def classify(row):
    code, output = row.get("exitCode"), str(row.get("output") or "")
    if row.get("replayBlocker") in ("timeout", "INFRA_FAILURE"):
        return "INFRA_FAILURE"
    if row.get("replayBlocker") in ("DEPENDENCY_BLOCKED", "PERMISSION_BLOCKED", "INVALID_CHECK", "UNRESOLVED"):
        return row["replayBlocker"]
    if row.get("dependencyBlocked"):
        return "DEPENDENCY_BLOCKED"
    if row.get("qaOnly") or row.get("unmeasured"):
        return "UNRESOLVED"
    if row.get("stoppedBy") or row.get("stalled") or row.get("overran"):
        return "INFRA_FAILURE"
    if row.get("invalidCheck") or _INVALID.search(row.get("serviceFailure", "")):
        return "INVALID_CHECK"
    if row.get("serviceFailure"):
        return "DEPENDENCY_BLOCKED"
    observed = row.get("runnerEvidence") or runner_evidence.report(output, code)
    if observed:
        if not isinstance(observed, dict):
            return "UNRESOLVED"
        verdict = runner_evidence.judge("current", observed.get("phase"), observed.get("ran"),
                                       observed.get("comparison"), code)
        if verdict == "recover" and code == 0:
            return "UNRESOLVED"
    if code == 0:
        if row.get("fixTarget") and re.search(r"(?im)^(?:no tests (?:found|ran)|collected 0 items|.*\[no tests to run\])", output):
            return "INVALID_CHECK"
        return "PASS"
    if code is None:
        return "UNRESOLVED"
    if _INVALID.search(output) or ("pytest " in str(row.get("command")) and code in (4, 5)):
        return "INVALID_CHECK"
    if code == 126 or re.search(r"Permission denied|Operation not permitted|sandbox denied", output, re.I):
        return "PERMISSION_BLOCKED"
    if _DEPENDENCY.search(output) or _RESOURCE.search(output):
        return "DEPENDENCY_BLOCKED"
    if code in (127, 137, 143) or (isinstance(code, int) and code < 0):
        return "INFRA_FAILURE"
    return "ASSERTION_FAILED" if observed and verdict == "defect" else "UNRESOLVED"


def annotate(row):
    outcome = classify(row)
    owner, action = ROUTES[outcome]
    if outcome != "PASS" and row.get("exitCode") == 0:
        row = {**row, "exitCode": 1}
    return {**row, "outcome": outcome, "owner": owner, "recovery": action}


def blocked(row):
    return row.get("outcome") in ROUTES and row["outcome"] not in ("PASS", "ASSERTION_FAILED")


def describe(row):
    return f"{row.get('id', 'check')} — {row['outcome']} ({row['owner']}). {row['recovery']}"


def failure_context(row):
    """Return the command and diagnostic, even if the runner failed before an assertion.

    dffd406a retried without seeing the panic. Build tools often append a long
    compilation log or a generic rerun command after the actual error.
    """
    text = str(row.get("output") or row.get("serviceFailure") or "").strip()
    if len(text) > 2400:
        match = re.search(r"(?im)^.*?(?:panicked at|traceback \(|\berror(?:\[\w+\])?:|\bfail(?:ed|ure)\b|exception:)", text)
        start = max(0, match.start() - 120) if match else 0
        text = text[start:start + 1700] + ("\n…\n" + text[-650:] if len(text) > start + 1700 else "")
    changes = row.get("excludedChanges")
    if changes and row.get("ranOn"):
        text = (f"Isolated test tree {row['ranOn']}. The editor showed changes excluded from this test: "
                + ", ".join(changes) + ". Inspect the tested file with git show TREE:PATH using the tree above. "
                "Use only your files and declared prerequisites. A helper supplied by a parallel workstream "
                "must be replaced in the test with a local fixture.\n" + text)
    return f"{row.get('id')} (`{row.get('command')}`) exit {row.get('exitCode')}\n{text}"


def preflight(work, check):
    """Inspect literal commands only. Dynamic selectors still require runner evidence."""
    command = str(check.get("command") or "")
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return str(exc)
    if not argv or command == "Test target unresolved":
        return "Test target unresolved"
    root = Path(work).resolve()
    script = next((a for a in argv[:3] if a.removeprefix("./").startswith(".cc/checks/")), "")
    if script:
        path = (root / script).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            return f"Missing check script {script}"
        if path.suffix != ".sh":
            return ""
        try:
            command = path.read_text(errors="replace")
        except OSError as exc:
            return str(exc)
    # A literal project prefix is knowable without invoking Gradle or running a suite.
    settings = root / "settings.gradle"
    prefix = ""
    if settings.is_file() and settings.resolve().is_relative_to(root):
        rename = re.search(r'rootProject\.children\.each\s*\{\s*it\.name\s*=\s*"([\w-]+)\$\{it.name\}"',
                           settings.read_text(errors="replace"))
        prefix = rename[1] if rename else ""
    for line in command.splitlines():
        if line.lstrip().startswith("#"):
            continue
        if prefix and "./gradlew " in line:
            for module in re.findall(r"\s:([\w.-]+):[\w.-]+", line):
                if not module.startswith(prefix) and (root / module).is_dir():
                    return f"Gradle renames {module} to {prefix}{module} in settings.gradle"
        match = re.search(r"(?:^|/)deps (gradle|maven) --dir ([\w./-]+)(?:[;\s]|$)", line)
        if match:
            tool, folder = match.groups()
            project = (root / folder).resolve()
            if not project.is_relative_to(root) or not project.is_dir():
                return f"Invalid {tool} project directory {folder}"
            if tool == "gradle" and (root / "gradlew").is_file() and not (project / "gradlew").is_file():
                return f"No Gradle wrapper in {folder}. Use the project root with its wrapper."
        if re.search(r"(?:^|\s)(?:--tests|-Dtest=|-run)\s*$", line):
            return "Missing test selector"
    return ""


def missing(required, results):
    """A missing fork output must survive the join, including on a cached measurement."""
    present = {r.get("id") for r in results}
    return [annotate({"id": c["id"], "command": c.get("command", ""), "exitCode": None,
                      "seconds": 0, "output": "Required check returned no result."})
            for c in required if c.get("id") not in present]


def recovery_item(item, blockers, checks):
    """Keep dependencies and proof obligations. Give the correction only the check files."""
    if not blockers:
        return item
    paths = []
    for check in checks:
        for command in (check.get("command"), check.get("fixCommand")):
            for path in re.findall(r"(?:^|\s)(?:\./)?(\.cc/checks/[\w./-]+)", str(command)):
                if ".." not in Path(path).parts and path not in paths:
                    paths.append(path)
    if all(diagnosis(row)[0] == "preparation" for row in blockers):
        # Keep the verification-only boundary. Consumers have not run, so their
        # assertions cannot be the basis for changing the contract.
        return {**item, "owns": paths, "verificationOnly": True,
                "brief": str(item.get("brief") or "") + "\nPreserve consumer assertions. For protected "
                         "preparation files outside your scope, send the correction to the architect "
                         "with board decide. Use the permission system for missing access."}
    prerequisite = all(diagnosis(r)[0] == "prerequisite" for r in blockers)
    title = "Restore prerequisite for " if prerequisite else "Recover verification for "
    reasons = [describe(r) + "\n" + failure_context(r) for r in blockers]
    return {**item, "owns": paths, "verificationOnly": True,
            "title": title + ", ".join(str(r["id"]) for r in blockers),
            "brief": "Preserve the implementation and requirement. Repair only the named verification inputs. "
                     "For a missing grant use the permission system. Escalate a runner or check registration "
                     "problem to the architect with board decide. Never weaken or delete the check. "
                     "The harness reruns the same target after correction.\n" + "\n".join(reasons)}


def green(required, rows):
    return bool(rows) and not missing(required, rows) and all(
        r.get("exitCode") == 0 and not blocked(r) and not any(
            r.get(k) for k in ("qaOnly", "unmeasured", "stalled", "overran", "stoppedBy"))
        for r in rows)


def reuse_blocker(row, check, tree, granted):
    return (blocked(row) and bool(tree) and not granted and row.get("ranOn") == tree
            and row.get("id") == check.get("id") and row.get("command") == check.get("command")
            and bool(row.get("fixTarget")) == bool(check.get("fixTarget"))
            and row["outcome"] in ("INVALID_CHECK", "PERMISSION_BLOCKED"))


def repairable(row):
    return row.get("outcome") == "ASSERTION_FAILED"


def destinations(outcomes, accepted, again, done, *, claimed=False):
    """Authority at a workstream boundary. See formal/recovery/RecoveryPolicy.tla."""
    if claimed:
        return {"hold"}
    kinds = set(outcomes)
    owners = {ROUTES.get(k, ROUTES["UNRESOLVED"])[0] for k in kinds - {"PASS", "ASSERTION_FAILED"}}
    if owners:
        return owners
    if done is True and accepted is True and again is False and kinds == {"PASS"}:
        return {"accepted"}
    if done is True and accepted is False and again is True and "ASSERTION_FAILED" in kinds:
        return {"implementer"}
    return {"architect"}

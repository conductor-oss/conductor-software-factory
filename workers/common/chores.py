"""The Chores launcher and worker share the same catalog and stable tool IDs."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import re
import math
import shlex


@dataclass(frozen=True)
class Tool:
    id: str
    category: str
    label: str
    instruction: str
    writes: bool
    command: str = ""


# Each entry describes the result to deliver. Commands here are fixed argument lists.
_GROUPS = {
    "Run tests": [
        ("Run an exact command", "Run the command supplied by the user and report its exit status."),
        ("Run the examples", "Discover every requested sample from the repository. Run each with its documented runner and report its actual output and exit status. Account for every sample, including any that failed or could not run."),
        ("Test a file", "Run just the tests in the requested file and report failures."),
        ("Run one named test", "Resolve the requested test selector and run it alone."),
        ("Test one module", "Use the repository's test runner to test the named module only."),
        ("Repeat a flaky test", "Repeat the named test the requested number of times and count passes and failures."),
    ],
    "Framework commands": [
        ("Run pytest", "Run the Python test suite.", "python -m pytest"),
        ("Run Go tests", "Run Go package tests.", "go test ./..."),
        ("Run Gradle tests", "Run the Gradle test task using the wrapper.", "./gradlew test"),
        ("Run Maven tests", "Run Maven unit tests using the wrapper.", "./mvnw test"),
        ("Run npm tests", "Run the configured npm test script.", "npm test"),
        ("Check Rust code", "Type-check the Rust workspace.", "cargo check --workspace"),
        ("Check Python formatting", "Check formatting with Ruff.", "ruff format --check ."),
        ("Run Go vet", "Run Go vet for this module.", "go vet ./..."),
    ],
    "Check code": [
        ("Run the linter", "Run the configured linter on the requested scope and summarize violations."),
        ("Check formatting", "Use the project's formatter in check mode and list files that differ."),
        ("Type check", "Run the configured type checker for the requested package and report diagnostics."),
        ("Validate configuration", "Validate the named configuration file against the supplied schema."),
        ("Measure package coverage", "Run coverage for the named package and report totals and uncovered files."),
    ],
    "Build and package": [
        ("Compile a module", "Compile only the requested module and report compiler diagnostics."),
        ("Build frontend assets", "Run the frontend production build and identify its output directory."),
        ("Build a package", "Produce a local distribution package and report its filename and size."),
        ("Inspect a package", "List the contents of the specified package archive without installing it."),
        ("Smoke test a CLI", "Run the specified CLI invocation and compare its output with the expected result."),
    ],
    "Inspect Git changes": [
        ("List tracked files", "List the files in the checkout.", "git ls-files"),
        ("Show recent commits", "Show the last ten commits.", "git log -10 --oneline"),
        ("Summarize the last commit", "Show the last commit's file changes.", "git show --stat --oneline HEAD"),
        ("Check patch whitespace", "Report whitespace errors in the last commit.", "git show --check HEAD"),
        ("Compare revisions", "Show the diff between the requested revisions and summarize its effect."),
    ],
    "Inspect dependencies": [
        ("Explain a dependency", "Trace the dependency chain that brings in the named package."),
        ("List outdated packages", "Use the project's package manager to list available updates."),
        ("Find duplicate versions", "Identify dependencies resolved to multiple versions and their consumers."),
        ("Compare lockfiles", "Compare dependency lockfiles at the specified revisions."),
        ("Find unused dependencies", "Identify declarations without evidence of use, with file references."),
    ],
    "Change dependencies": [
        ("Upgrade a dependency", "Update the named dependency to the requested version and run the relevant checks.", True),
        ("Align module versions", "Align the requested dependency across modules and verify their resolution.", True),
        ("Remove an unused package", "Verify the dependency is unused, remove it and update the lockfile.", True),
        ("Replace a package", "Switch from the old dependency to the requested replacement and adapt its callers.", True),
        ("Refresh a lockfile", "Regenerate the lockfile from the existing manifest and summarize the changes.", True),
    ],
    "Investigate code": [
        ("Find callers", "Locate callers of the named symbol with paths and line numbers."),
        ("Trace an API route", "Trace the route through its handler and downstream implementation."),
        ("Find configuration readers", "Find where the named setting is read, defaulted and applied."),
        ("Trace an error", "Locate the origin of the supplied error and explain how it reaches the caller."),
        ("Find implementations", "Find concrete implementations of the requested interface."),
    ],
    "Make a code change": [
        ("Add a CLI flag", "Implement the named option and verify its default and explicit values.", True),
        ("Validate an input", "Add the requested validation and test accepted and rejected inputs.", True),
        ("Fix an edge case", "Reproduce the specified edge case, fix it and run a focused regression check.", True),
        ("Rename a symbol", "Rename the specified symbol and its callers; verify references resolve.", True),
        ("Add a regression test", "Write and run a focused test for the requested behavior.", True),
    ],
    "Write scripts and tools": [
        ("Create a CLI", "Build a small command-line program for the request and demonstrate one invocation.", True),
        ("Convert files", "Write a converter for the input and output formats and run it on a sample.", True),
        ("Generate a report", "Write a reporting script for the supplied data format and verify its output.", True),
        ("Automate a repo task", "Implement the requested repository automation and demonstrate it.", True),
        ("Add dry run", "Implement a dry-run mode and verify it reports changes without applying them.", True),
    ],
    "Maintain docs": [
        ("Update quick start", "Update the quick-start instructions and verify their commands.", True),
        ("Document a command", "Document the requested command with a verified usage example.", True),
        ("Document configuration", "Document supported settings and defaults from the implementation.", True),
        ("Update an API example", "Refresh the requested API example to match the current interface.", True),
        ("Draft release notes", "Write release notes for the specified range grouped by user-visible changes.", True),
    ],
    "Maintain CI": [
        ("Explain a CI failure", "Explain the supplied CI failure using logs and source references."),
        ("Reproduce a CI step", "Run the named CI step locally and report the output."),
        ("Update CI runtime", "Update the selected CI job to the requested runtime version.", True),
        ("Fix a CI path filter", "Adjust the workflow filter and check representative changed paths.", True),
        ("Add a CI check", "Add the requested check to the existing CI workflow and validate the definition.", True),
    ],
    "Maintain the repo": [
        ("Update ignore rules", "Add ignore rules for the requested artifacts and verify with git check-ignore.", True),
        ("Fix a broken link", "Repair the named repository link and verify the destination.", True),
        ("Normalize line endings", "Normalize line endings only in the specified files.", True),
        ("Remove a feature flag", "Remove the retired flag and its obsolete path while preserving the chosen behavior.", True),
        ("Compare example settings", "Compare example settings against those read by the application."),
    ],
}


def _tool(category, label, instruction, mode=False):
    return Tool(re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-"), category, label, instruction,
                mode is True, mode if isinstance(mode, str) else "")


TOOLS = {t.id: t for category, rows in _GROUPS.items() for t in (_tool(category, *row) for row in rows)}


def catalog():
    return [asdict(t) for t in TOOLS.values()]


def budget(values):
    try:
        amount = float(values.get("ceilingUsd", 50))
    except (TypeError, ValueError):
        raise ValueError("Choose a positive finite chore spend ceiling.") from None
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("Choose a positive finite chore spend ceiling.")
    return amount


def validate(values):
    for key in ("repoPath", "link", "category", "tool", "description", "command"):
        if values.get(key) is not None and not isinstance(values[key], str):
            raise ValueError(f"{key} must be text.")
    budget(values)
    category, tool = values.get("category"), values.get("tool")
    if category and category not in _GROUPS:
        raise ValueError("Choose a category from the catalog.")
    if tool and (tool not in TOOLS or category and TOOLS[tool].category != category):
        raise ValueError("Choose a tool from the selected category.")
    if not any(str(values.get(k) or "").strip() for k in ("tool", "description", "command")):
        raise ValueError("Choose a tool, enter a command, or describe your chore.")
    if tool == "run-an-exact-command" and not str(values.get("command") or "").strip():
        raise ValueError("Enter the exact command to run.")
    if tool and values.get("command") and not (tool == "run-an-exact-command" or TOOLS[tool].command):
        raise ValueError("Use the exact command tool to execute a command, or describe the work for this tool.")
    if values.get("command") and not shlex.split(values["command"]):
        raise ValueError("Enter a command with an executable.")


async def select(values, choose):
    validate(values)
    request = str(values.get("description") or "").strip()
    category = values.get("category")
    candidates = [t for t in TOOLS.values() if not category or t.category == category]
    tool = TOOLS.get(values.get("tool"))
    command = str(values.get("command") or "").strip()
    if not tool and not command:
        # Explicitly quoted commands from the request have the same meaning as the command field.
        literal = re.fullmatch(r"(?i:run|execute)\s+`([^`\n]+)`[.!]?", request)
        if literal and shlex.split(literal[1]):
            command = literal[1]
        # A named runner and an unambiguous selector are already an exact command.
        targeted = re.fullmatch(r"(?:[Rr]un )?(pytest|python -m pytest|go test|cargo test|"
                                r"npm test|\./gradlew test|\./mvnw test) ((?:[./\w:-]+/|[-:])[\w./:-]+)", request)
        if targeted:
            command = targeted[1] + " " + targeted[2]
    if not tool and not command:
        tool = next((t for t in candidates if request.casefold() == t.label.casefold()
                     or (t.command and request in (t.command, "run " + t.command))), None)
    direct = command or (tool.command if tool else "")
    # The console hides the description for exact commands, but API callers can supply both.
    # Keep the command in the assignment when there is also work to do after it.
    compound = bool(direct and request and request.casefold() not in {
        direct.casefold(), "run " + direct.casefold(), "run `" + direct.casefold() + "`",
        tool.label.casefold() if tool else ""} and not (
        not values.get("command") and not values.get("tool") and command))
    if compound:
        request = f"Run this exact command: {direct}\nAdditional request: {request}"
        command, tool, candidates = "", None, []
    routed = not tool and not command
    custom_title = ""
    custom_writes = False
    execution = False
    if routed:
        decision = await choose(request, candidates)
        selected = decision["tool"]
        if selected != "custom" and selected not in {t.id for t in candidates}:
            raise ValueError("The router returned an unknown chore tool.")
        tool = TOOLS.get(selected)
        custom_title = str(decision.get("title") or request)[:120]
        execution = compound or decision.get("requiresExecution") is True
        custom_writes = decision.get("changesFiles") is True
        if tool and custom_writes and not tool.writes:
            tool = None
    # A model chooses an ID. Only a checked-in command or the user's explicit command
    # field can become argv for direct execution.
    command = command or (tool.command if tool else "")
    return {"tool": tool.id if tool else "run-an-exact-command" if command else "custom",
            "category": tool.category if tool else category or "Custom", "routed": bool(routed),
            "title": tool.label if tool else custom_title or "Run an exact command",
            "instruction": tool.instruction if tool else request, "description": request,
            "requiresExecution": bool(command or execution or tool and (tool.category in {"Run tests", "Build and package", "Check code"}
                                       or tool.id == "reproduce-a-ci-step")),
            "writes": tool.writes if tool else custom_writes, "command": command}


def requests_all_examples(plan):
    request = plan["description"].strip()
    return (plan["tool"] == "run-the-examples" and (not request or request.casefold() == TOOLS["run-the-examples"].label.casefold())
            or bool(re.search(r"\b(?:all|every|each)\s+(?:the\s+)?(?:documented\s+)?(?:samples?|examples?)\b", request, re.I)))


def documented_examples(repo, revision):
    """Read executable examples from tracked Markdown at the original commit, before the lead can edit it."""
    from common import git

    names = git.git(repo, "ls-tree", "-rz", "--name-only", revision).stdout.split("\0")
    commands = set()
    for path in names:
        lower = path.lower()
        if not lower.endswith(".md") or not (lower == "readme.md" or "example" in lower or "sample" in lower):
            continue
        content = git.git(repo, "show", f"{revision}:{path}").stdout
        example_doc = "example" in lower or "sample" in lower
        section = example_doc
        fence = None
        for raw in content.splitlines():
            line = raw.strip()
            if line.startswith("```"):
                fence = None if fence is not None else line[3:].lower()
                continue
            if fence is None and line.startswith("#"):
                section = example_doc or bool(re.search(r"\b(examples?|samples?)\b", line, re.I))
            if not section or fence is None or not line or line.startswith("#"):
                continue
            # Explicit shell fences can use any project runner. In transcripts only the
            # prompt is a command; the following lines are its captured output.
            if fence in {"sh", "shell", "bash", "zsh"} or (fence in {"console", ""} and line.startswith("$ ")):
                commands.add(line.removeprefix("$ ").strip())
            elif fence == "" and re.match(r"^(?:python[\d.]* |node |go run |cargo run |java |npm run |\./)", line):
                commands.add(line)
    return sorted(commands)


def example_gaps(expected, witnessed):
    if not expected:
        return "No independently enumerable example commands were found in the tracked Markdown."
    missing = [cmd for cmd in expected if cmd not in witnessed]
    return "Missing execution receipts for:\n" + "\n".join("- " + c for c in missing) if missing else ""

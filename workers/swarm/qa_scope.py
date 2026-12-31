"""Resolve the QA selection once. Run R213 planned server risks for a two-file documentation change."""
from __future__ import annotations

import json
import re
from pathlib import Path

from common import git, qa

MANIFEST = ".cc-cache/qa-scope.json"


class ScopeError(ValueError):
    """The requested Git range cannot be tested by retrying setup."""


def load(work):
    path = Path(work, MANIFEST)
    return json.loads(path.read_text()) if path.is_file() else {}


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40,64}", value)


def _previous_test(work, repo, head):
    refs = git.git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname)", "refs/heads/qa/").stdout.splitlines()
    for ref in [*refs, "HEAD"]:
        raw = git.git(repo, "show", f"{ref}:{qa.REPORT_JSON}", check=False)
        if raw.code:
            continue
        try:
            report = json.loads(raw.stdout)
        except ValueError:
            continue
        if not isinstance(report, dict) or not report.get("complete") or report.get("verdict") == "NO_CHANGES":
            continue
        candidate = report.get("testedCommit")
        if not candidate and ref != "HEAD":
            # Legacy QA branches commit only their report and tests after the tested product tree.
            candidate = git.git(repo, "log", "-1", "--format=%H", ref, "--", ".", ":(exclude).cc/qa").stdout.strip()
        if _sha(candidate) and git.git(work, "merge-base", "--is-ancestor", candidate, head, check=False).code == 0:
            return candidate
    return ""


def unfinished(prior):
    """Recover the original selection even across a legacy empty retry (R076)."""
    from common import conductor_config
    seen = set()
    while (prior.get("workflowName") or prior.get("workflowType")) == "qa":
        output = prior.get("output") or {}
        inputs = prior.get("input") or {}
        if output.get("verdict") == "NO_CHANGES":
            parent = inputs.get("continueFrom")
            if not parent or parent in seen:
                return {}
            seen.add(parent)
            prior = conductor_config.api("GET", f"/workflow/{parent}?includeTasks=true") or {}
            continue
        if str(output.get("delivered")).lower() == "true":
            return {}
        tasks = prior.get("tasks") or []
        setup = next((t for t in reversed(tasks) if t.get("referenceTaskName") == "setup"
                      and (t.get("outputData") or {}).get("workdir")), {})
        report = next((t["outputData"]["qa"] for t in reversed(tasks)
                       if isinstance((t.get("outputData") or {}).get("qa"), dict)), {})
        scope = report.get("scope")
        if not isinstance(scope, dict):
            scope = {}
        if not scope and setup:
            scope = load(setup["outputData"]["workdir"])
        if not scope:
            # No trustworthy baseline is left. A report-only diff cannot settle outstanding QA.
            scope = {"mode": "full"}
        harness = scope.get("harness")
        if not harness and inputs.get("restoreHarnessFrom"):
            # Legacy runs pinned a separate ref even when they tested the full project.
            harness = inputs["restoreHarnessFrom"]
        return {**scope, "harness": harness or ""}
    return {}


def resolve(work, repo, mode, earlier, target, *, continuation=False):
    head = git.head(work)
    mode = mode or ("changes" if continuation or target.get("kind") == "pull" else "full")
    if mode == "full":
        return {"mode": mode, "head": head, "label": "Full project"}
    if mode != "changes":
        raise ScopeError("Choose Changes only or Full project for QA.")
    pending = earlier.get("pendingQA") or {}
    if pending and pending.get("mode") != "changes":
        return {"mode": "full", "head": head, "label": "Full project (unfinished QA)"}
    end = origin = head
    if target.get("kind") == "pull":
        from common import github
        git.git(work, "fetch", "--quiet", "--no-tags", github.clone_url(target["slug"]), f"refs/heads/{target['base']}")
        base = git.git(work, "merge-base", "FETCH_HEAD", head).stdout.strip()
        reason = "pull request"
    elif continuation:
        base = earlier.get("base")
        if pending:
            base = pending.get("base")
            end = pending.get("end")
            origin = pending.get("origin") or pending.get("head")
        elif earlier.get("kind") != "qa":
            end = earlier.get("commit")
        if not _sha(origin) or not _sha(end) or not (_sha(base) or (pending and base == "")):
            raise ScopeError("The selected run has no recorded commit range. Choose Full project to test this checkout.")
        for revision in {base, end, origin} - {""}:
            if git.git(work, "cat-file", "-e", revision, check=False).code:
                if git.git(work, "fetch", "--quiet", "--no-tags", repo, revision, check=False).code:
                    raise ScopeError(f"The selected run commit {revision[:8]} is unavailable. Choose Full project to test this checkout.")
        reason = "selected run" if earlier.get("kind") != "qa" else "previous QA"
    else:
        base = _previous_test(work, repo, head)
        reason = "last completed QA"
        if not base:
            base = git.git(work, "rev-parse", "--verify", "HEAD^1", check=False).stdout.strip()
            reason = "latest commit"
    if base:
        paths = git.git(work, "diff", "--no-renames", "--name-only", "-z", base, end, "--").stdout
    else:
        if git.git(work, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
            raise ScopeError("Changes-only QA needs the parent commit. Fetch the branch history or choose Full project.")
        paths = git.git(work, "diff-tree", "--root", "-r", "--no-renames", "--no-commit-id", "--name-only", "-z", end).stdout
    if pending and target.get("kind") != "pull":
        reason = "unfinished QA"
        # Include product edits made since the failed attempt, excluding the report commit itself.
        if origin != head:
            paths += git.git(work, "diff", "--no-renames", "--name-only", "-z", origin, head, "--").stdout
    files = [p for p in dict.fromkeys(paths.split("\0")) if p and not p.startswith((".cc/qa/", ".cc-cache/"))]
    if pending and not files:
        return {"mode": "full", "head": head, "label": "Full project (unfinished QA)"}
    return {"mode": mode, "head": head, "base": base, "end": end, "origin": origin, "files": files,
            "label": f"Changes only · {reason} · {base[:8] or 'empty tree'}…{end[:8]} · {len(files)} changed files"}


def guide(scope):
    if scope.get("mode") != "changes":
        return "Full project QA. All repository paths are available. Apply the requested scope within the selected suites." if scope else ""
    paths = sorted(scope["files"], key=lambda path: (path.startswith("."), path))
    return (f"{scope['label']}. Limit QA to the behavior changed by these paths, including deleted paths and their "
            "direct consumers. Every risk must name the exact changed path in files and each charter must cite "
            "a matching risk ID. Skip unrelated specs, suite sweeps, coverage and prior findings. "
            f"The full range is recorded in {MANIFEST}. Changed paths: " + ", ".join(paths[:30])[:2500])


def restrict(plan, scope, known=()):
    if scope.get("mode") != "changes":
        return plan
    paths = set(scope["files"])
    risks = [r for r in plan.get("risks", []) if paths.intersection(r.get("files", []))]
    ids = {r["id"] for r in [*known, *risks]}
    return {**plan, "risks": risks, "items": [c for c in plan.get("items", []) if ids.intersection(c.get("risks", []))]}


def scoped_charters(items, scope):
    """Routine suite prompts otherwise tell testers to exercise the entire project even after a scoped plan."""
    covered_suites = {suite for item in items if item.get("from") != "suite" for suite in item["suites"]}
    items = [item for item in items if item.get("from") != "suite" or item["suites"][0] not in covered_suites]
    for item in items:
        if item.get("from") == "suite":
            item["title"] = f"{item['suites'][0].capitalize()} checks for the changeset"
            item["brief"] = ("Test the changed behavior using this suite. Read its diff, verify the intended "
                             "effects, and keep the checks specific to these changes.")
        item["brief"] += "\n" + guide(scope)
    return items

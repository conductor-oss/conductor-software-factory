"""Assemble the architect's evidence locally before asking for a round verdict."""
from __future__ import annotations

from collections import Counter, deque
import json
import re
import shlex
from pathlib import Path

from common import context_pack, git, permissions

EDITS = {"type": "array", "items": {"type": "object", "required": ["path", "firstLine", "lastLine", "after"],
         "properties": {"path": {"type": "string"}, "firstLine": {"type": "integer", "minimum": 1},
                        "lastLine": {"type": "integer", "minimum": 1}, "after": {"type": "string"}}}}


def retired_script_targets(work, run):
    """182286dc compiled cleanly with a package script pointing at a deleted worker.

    Compare the actual handoff with the graph's starting tree. Report only
    literal direct script commands that used to have a tracked entry point.
    Never invoke package scripts or assume build outputs should be tracked.
    """
    if not re.fullmatch(r"[\w-]+", run or ""):
        return []
    diff = git.git(work, "diff", "--name-only", "--no-renames", "--diff-filter=D", "-z",
                   "refs/csf/coder/" + run, "HEAD", "--", check=False)
    if diff.code or not diff.stdout:
        return []
    deleted = set(diff.stdout.split("\0")) - {""}
    manifests = {str(parent / "package.json") for path in deleted for parent in Path(path).parents}
    tracked = set(git.git(work, "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", *sorted(manifests)).stdout.split("\0"))
    findings = []
    for path in sorted(tracked & manifests):
        try:
            package = json.loads(git.git(work, "show", "HEAD:" + path).stdout)
        except ValueError:
            continue
        scripts = package.get("scripts") if isinstance(package, dict) else None
        if not isinstance(scripts, dict):
            continue
        for name, cmd in scripts.items():
            if not isinstance(cmd, str) or "pre" + name in scripts:
                continue
            match = re.fullmatch(r"\s*(?:node|tsx|ts-node|bun|sh|bash|python3?)\s+(?:\./)?([\w./-]+)\s*", cmd)
            if match and (target := str(Path(path).parent / match[1])) in deleted:
                findings.append({"manifest": path, "script": name, "deletedTarget": target})
    return findings


def packet(work, inputs):
    reuse = inputs.get("reuse") or {}
    checks = reuse.get("checks") or []
    reports = reuse.get("reports") or []
    tracked = set(git.git(work, "ls-files", "-z").stdout.split("\0")) - {""}
    selected = {}
    for row in checks:
        if row.get("exitCode") != 0:
            try:
                selected.update(dict.fromkeys(shlex.split(row.get("command") or "")))
            except ValueError:
                pass
    for report in reports:
        for path in report.get("files") or []:
            if isinstance(path, str):
                selected[path] = None
    manifest, _ = context_pack._source_text(work, ".cc/build.json", context_pack.DOC_BUDGET * 8)
    try:
        deps = json.loads(manifest).get("dependencies", [])
    except (ValueError, AttributeError):
        deps = []
    failed = {c.get("id") for c in checks if c.get("exitCode") != 0}
    producers = {c.get("failedProducer") for c in checks if c.get("id") in failed}
    for dep in deps:
        if dep.get("id") in producers or failed.intersection(dep.get("consumers", [])):
            selected.update(dict.fromkeys(shlex.split(dep.get("command", ""))))
            selected.update(dict.fromkeys(dep.get("inputs", [])))
    manifests = {".cc/build.json", ".cc/checks.json", ".cc/design.md"}
    files, omitted = {}, []
    children = {}
    for name in sorted(tracked):
        children.setdefault(name.rpartition("/")[0], []).append(name)
    room = context_pack.ROUND_BUDGET + context_pack.ITEM_BUDGET
    seen = set()
    queue = deque((p, 0) for p in selected)
    while queue:
        path, depth = queue.popleft()
        path = path.rstrip("/")
        if path in seen:
            continue
        if path in children and path:
            seen.add(path)
            queue.extend((child, depth) for child in children[path])
            continue
        if path not in tracked or path in manifests:
            continue
        seen.add(path)
        if re.search(r"(?:^|/)(?:\.env(?:\.|$)|credentials|secrets?|private[-_]?key)|\.(?:pem|key|p12)$", path, re.I):
            continue
        value, partial = context_pack._source_text(work, path, min(room, context_pack.FILE_BUDGET * 2))
        if partial or not value:
            omitted.append(path)
            continue
        files[path] = value
        room -= len(value.encode())
        # Follow concrete repository paths cited by a check or producer, without a model turn.
        if depth or path.endswith(".md"):
            continue
        for ref in re.findall(r"[\w.-]+(?:/[\w.-]+)+", value):
            ref = ref.removeprefix("./")
            if (ref in tracked or ref in children) and ref not in seen:
                queue.append((ref, depth + 1))
    for path in sorted(manifests - files.keys()):
        value, partial = context_pack._source_text(work, path, context_pack.ROUND_BUDGET)
        if value and not partial:
            files[path] = value
        elif partial:
            omitted.append(path)
    counts = dict(Counter(str(row.get("outcome") or "unclassified") for row in checks))
    numbered = {path: "".join(f"{n}|{line}" for n, line in enumerate(value.splitlines(keepends=True), 1))
                if permissions._lead_owned(path) else value for path, value in files.items()}
    # Put the exact emitting branch beside each red. Negative controls and historical
    # examples in the same file are instructions, not observations from this execution.
    failure_sites = {}
    for row in checks:
        if row.get("exitCode") == 0:
            continue
        output = str(row.get("output") or "")
        for path in files:
            if path not in str(row.get("command") or ""):
                continue
            lines = files[path].splitlines()
            for n, line in enumerate(lines):
                if any(literal in output for literal in re.findall(r"""["']([^"']{14,})["']""", line)):
                    failure_sites.setdefault(row["id"], []).append({
                        "path": path, "emittedAtLine": n + 1,
                        "controlFlowBeforeOutput": "\n".join(lines[max(0, n-24):n+1])})
    body = json.dumps(dict(total=len(checks), outcomes=counts, measurement=checks, reports=reports,
                           files=numbered, omittedFiles=omitted, failureSites=failure_sites),
                      ensure_ascii=False, separators=(",", ":"))
    return body, files


def apply_edits(work, supplied, edits):
    """Apply only unambiguous corrections to lead-owned files that still match the supplied snapshot."""
    import os
    import tempfile
    by_path = {}
    for edit in edits:
        path = edit["path"]
        if path not in supplied or not permissions._lead_owned(path):
            raise ValueError(f"Review correction outside supplied lead files: {path}")
        by_path.setdefault(path, []).append(edit)
    updated = {}
    for path, group in by_path.items():
        lines = supplied[path].splitlines(keepends=True)
        boundary = len(lines) + 1
        for edit in sorted(group, key=lambda x: x["firstLine"], reverse=True):
            start, end = edit["firstLine"], edit["lastLine"]
            if not 1 <= start <= end < boundary:
                raise ValueError(f"Invalid or overlapping review correction: {path}")
            replacement = edit["after"]
            if replacement and not replacement.endswith("\n") and (end < len(lines) or lines[end-1].endswith("\n")):
                replacement += "\n"
            lines[start-1:end] = [replacement]
            boundary = start
        updated[path] = "".join(lines)
    for path in updated:
        current, partial = context_pack._source_text(work, path, len(supplied[path].encode()))
        if partial or current != supplied[path]:
            raise ValueError(f"Round review input changed: {path}")
    for path, content in updated.items():
        dest = Path(work).resolve() / path
        if dest.resolve(strict=True) != dest:
            raise ValueError(f"Redirected round review correction: {path}")
        with tempfile.NamedTemporaryFile(dir=dest.parent, mode="w", encoding="utf-8", delete=False) as out:
            out.write(content)
        try:
            os.chmod(out.name, dest.stat().st_mode & 0o777)
            os.replace(out.name, dest)
        finally:
            Path(out.name).unlink(missing_ok=True)

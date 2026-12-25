"""Every input a worker task reads is one some workflow gives it; no outcome is a fixed value in a workflow.

A build-only filter read `flow` from swarm_dispatch's input, and no workflow ever
passed `flow`. The guard never fired, product run bf20759d's `screens-contract` item was dropped as QA's work in two
rounds, and the run ended INCOMPLETE. The product workflow gave its finish step `delivered: "true"` whatever the run
decided. Hand-built test inputs (`fake_task_input(flow=...)`) agreed with the assumption; only the workflow definitions
can say what a step is really given.
"""
from __future__ import annotations

import ast
import glob
import json
import os
import re
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # workers/

# Inputs a task reads that no workflow passes, each on purpose: a default the code states, or a caller that is not a
# workflow (a test, a script, the console). A new entry needs the same: why no workflow passes it.
OPTIONAL = {
    "git_clone": {"branch": "defaults to the remote's default branch", "depth": "full clone unless given"},
    "git_push": {"destinationBranch": "the current branch", "forceWithLease": "off", "remoteUrl": "origin",
                 "setUpstream": "off"},
    "pr_checkout": {"branch": "the PR's own head", "force": "off"},
    "pr_comments": {"repoUrl": "read from the checkout"}, "pr_diff": {"repoUrl": "read from the checkout"},
    "pr_submit_review": {"repoUrl": "read from the checkout"},
    "pr_create": {"body": "made from the summary", "fill": "never (Pull Request Description Policy)",
                  "issueBody": "issue-backed runs only", "issueNumber": "issue-backed runs only",
                  "summaryFallback": "made from the run"},
    "qa_measure_plan": {"reports": "tests call it without a run; with a run the reports come from its board"},
    "qa_round": {"plan": "tests call it without a run; with a run the plan comes from its board"},
    "swarm_ci": {"waitMinutes": "45 minutes for CI, a display window"},
    "swarm_round": {"flow": "its decision part runs only in the build, where there is no flow to pass"},
}


def _worker_reads() -> dict[str, set]:
    """task name -> input keys its function (and the module's helpers it calls with `i`) reads."""
    reads: dict[str, set] = defaultdict(set)
    for path in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
        if "/tests/" in path or "/.venv" in path:
            continue
        src = open(path, encoding="utf-8").read()
        tree = ast.parse(src)
        funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        for fn in funcs.values():
            name = next((kw.value.value for d in fn.decorator_list if isinstance(d, ast.Call)
                         and getattr(d.func, "id", "") == "worker_task" for kw in d.keywords
                         if kw.arg == "task_definition_name" and isinstance(kw.value, ast.Constant)), None)
            if not name:
                continue
            body = ast.get_source_segment(src, fn) or ""
            texts = [body] + [ast.get_source_segment(src, funcs[c]) or ""
                              for c in set(re.findall(r"\b(_?\w+)\(\s*i\b", body)) if c in funcs]
            for t in texts:
                reads[name] |= set(re.findall(r"""\bi\.get\(\s*["']([A-Za-z_]\w*)["']""", t))
                reads[name] |= set(re.findall(r"""\bi\[\s*["']([A-Za-z_]\w*)["']\s*\]""", t))
    return reads


def _walk(tasks):
    for t in tasks:
        yield t
        for k in ("loopOver", "defaultCase"):
            yield from _walk(t.get(k) or [])
        for b in (t.get("decisionCases") or {}).values():
            yield from _walk(b)
        for b in t.get("forkTasks") or []:
            yield from _walk(b)


def _workflows():
    for p in sorted(glob.glob(os.path.join(ROOT, "workflows", "*.json"))):
        yield os.path.basename(p)[:-5], json.load(open(p, encoding="utf-8"))


def test_every_input_a_task_reads_is_given_by_a_workflow_or_is_optional_on_purpose():
    reads = _worker_reads()
    given: dict[str, set] = defaultdict(set)
    for _name, wf in _workflows():
        for t in _walk(wf.get("tasks") or []):
            if t.get("name") in reads and t.get("type") in (None, "SIMPLE"):
                given[t["name"]] |= set((t.get("inputParameters") or {}).keys())
    never = {task: sorted(k for k in keys if k not in given[task] and k not in OPTIONAL.get(task, {}))
             for task, keys in reads.items() if task in given}
    never = {t: ks for t, ks in never.items() if ks}
    # Not a list to grow: wire the input from the workflow, or name it in OPTIONAL with why no workflow passes it.
    assert never == {}, never


def test_no_outcome_is_a_fixed_value_in_a_workflow():
    """`delivered`, `verdict`, `accepted`, `allGreen`, `stop`: a step's decision, never a literal (product.json gave its
    finish `delivered: "true"`). A round's seed may start empty."""
    outcome = {"delivered", "accepted", "allGreen", "stop", "done", "passed"}
    fixed = [f"{name}: {t['taskReferenceName']}.{k} = {v!r}"
             for name, wf in _workflows() for t in _walk(wf.get("tasks") or [])
             for k, v in (t.get("inputParameters") or {}).items()
             if k in outcome and not (isinstance(v, str) and ("${" in v or v == ""))]
    assert fixed == [], fixed

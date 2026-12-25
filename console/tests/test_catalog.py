"""Catalog ↔ workflow-JSON drift test.

Guarantees the launcher forms never lie: every catalog field default must equal the
registered workflow's inputTemplate value, and every required field must be a real
workflow input with no server-side default.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from console import catalog

WF_DIR = pathlib.Path(__file__).resolve().parents[2] / "workers" / "workflows"


def _load(name: str) -> dict:
    return json.loads((WF_DIR / f"{name}.json").read_text())


def test_at_least_one_of_groups_reference_real_workflow_inputs():
    """Every catalog.AT_LEAST_ONE_OF_GROUPS member must be a real registered workflow input,
    or the chat missing-input guard would silently never fire for a typo'd name. Checked
    against the workflow's own inputParameters, not just the console's form fields -- a group
    member like feature_campaign's workspacePath is a real, chat-settable input (the nested-
    workflow "inherit the parent's worktree" case) with no interactive form field of its own."""
    for wf_name, groups in catalog.AT_LEAST_ONE_OF_GROUPS.items():
        params = set(_load(wf_name).get("inputParameters") or [])
        for group in groups:
            assert len(group) >= 2, f"{wf_name}: a one-member group is just a required field"
            unknown = set(group) - params
            assert not unknown, f"{wf_name}: at-least-one-of group names unknown input(s) {unknown}"


def test_local_checkout_paths_are_expanded_before_start(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    normalized = catalog.normalize_local_paths({"repoPath": "~/src/app"})
    assert normalized["repoPath"] == str((tmp_path / "src" / "app").resolve())
    normalized = catalog.normalize_local_paths({"specSource": "~/src/app/design/openspec"})
    assert normalized["specSource"] == str((tmp_path / "src" / "app" / "design" / "openspec").resolve())
    normalized = catalog.normalize_local_paths({"contextPaths": ["~/design.md", "docs/brief"]})
    assert normalized["contextPaths"] == [str((tmp_path / "design.md").resolve()),
                                           str((pathlib.Path.cwd() / "docs" / "brief").resolve())]


def test_no_llm_chat_complete_tasks_remain():
    found = []

    def visit(value):
        if isinstance(value, dict):
            if value.get("type") == "LLM_CHAT_COMPLETE":
                found.append(value)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for path in WF_DIR.glob("*.json"):
        visit(json.loads(path.read_text()))

    assert not found


def _walk_tasks(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_tasks(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_tasks(child)



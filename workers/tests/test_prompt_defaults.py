"""Every agent step of every workflow runs from a shipped default prompt of its own.

Steps without one fell through to whatever ``code.md`` said: planners, classifiers and reviewers got
coding instructions appended, and a step passing ``{"subtask": description}`` lost its whole composed
prompt, which is how team implementers ran without their target files or frozen contract."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from common import retrospective, templating as t

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
DEFAULTS = Path(__file__).resolve().parents[1] / "defaults" / "prompts"
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def _steps():
    def walk(tasks, name):
        for task in tasks:
            if task.get("name") == "coding_agent":
                yield name, task
            for branch in (task.get("decisionCases") or {}).values():
                yield from walk(branch, name)
            for key in ("defaultCase", "loopOver"):
                yield from walk(task.get(key) or [], name)
            for fork in task.get("forkTasks") or []:
                yield from walk(fork, name)
    for path in sorted(WORKFLOWS.glob("*.json")):
        definition = json.loads(path.read_text())
        yield from walk(definition.get("tasks", []), definition["name"])


STEPS = list(_steps())


def test_the_inventory_is_real():
    assert {"swarm", "swarm_item", "pr_review"} <= {w for w, _ in STEPS}


@pytest.mark.parametrize("workflow,task", STEPS, ids=[f"{w}.{s['taskReferenceName']}" for w, s in STEPS])
def test_every_placeholder_of_a_steps_default_is_supplied(workflow, task):
    params = task["inputParameters"]
    key, context = params.get("templateKey"), params.get("promptContext")
    if str(key).startswith("${") or isinstance(context, str):
        return  # the context is computed at run time; the code-built tests below cover those
    wanted = set(PLACEHOLDER.findall(t.bundled_default(key))) - {"subtask", "context"}  # `context`: the task fills it
    assert wanted <= set(context or {}), f"{key} needs {sorted(wanted - set(context or {}))}"


def test_a_repository_can_override_a_swarm_step(tmp_path):
    (tmp_path / ".conductor").mkdir()
    (tmp_path / ".conductor" / "swarm_review_item.md").write_text("Review {{item}} for security only.")
    res = t.resolve_prompt_details("inline", template="", template_key="swarm_review_item",
                                   context={"item": "a"}, worktree=str(tmp_path))
    assert res.prompt == "Review a for security only." and res.source == "repo:.conductor/swarm_review_item.md"


def test_rendering_is_one_pass_and_context_values_are_never_placeholders():
    out = t.render_template("A={{a}} B={{b}}", {"a": "{{b}}", "b": "bee"})
    assert out == "A={{b}} B=bee"
    assert t.render_template("{{x}}", {"x": ["a", "b"]}) == '["a", "b"]'


def test_a_value_the_engine_dropped_is_blank_in_a_shipped_default():
    res = t.resolve_prompt_details("inline", template="", template_key="pr_review",
                                   context={}, worktree="/nonexistent")
    assert "{{" not in res.prompt and res.source == "bundled:pr_review"


@pytest.mark.parametrize("workflow,task", STEPS, ids=[f"{w}.{s['taskReferenceName']}" for w, s in STEPS])
def test_every_agent_step_has_a_shipped_default(workflow, task):
    key = task["inputParameters"].get("templateKey")
    assert key, "no templateKey, so no default, repository override or Settings entry can reach this step"
    if str(key).startswith("${"):
        # chosen by each caller; a swarm item's by swarm_item_prep: swarm_work, or swarm_design for a design item,
        # and for a QA charter (flow "qa") its tester's and its challenger's
        assert (workflow, task["taskReferenceName"]) in (("code_subtask", "code"), ("swarm_item", "work"),
                                                         ("swarm_item", "review"))
        if workflow == "swarm_item":
            for name in ("swarm_work", "swarm_design", "swarm_review_item", "qa_work", "qa_challenge"):
                assert t.bundled_default(name), name
        return
    assert t.bundled_default(key), f"no workers/defaults/prompts/{key}.md"

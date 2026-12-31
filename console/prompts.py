"""The built-in prompts the console lists: each shipped default, the workflows that run it, and how a
repository replaces it.

The canonical prompts live in ``workers/defaults/prompts/<templateKey>.md``, the same files the workers
render at run time; a repository replaces one by committing ``.conductor/<templateKey>.md``.
"""

from __future__ import annotations

from pathlib import Path

_DEFAULTS_DIR = Path(__file__).resolve().parents[1] / "workers" / "defaults" / "prompts"


_CODE_BUILT_USES = {
    "swarm_coder_section": ("swarm_coder",), "swarm_coder_task": ("swarm_coder",),
    "swarm_coder_work": ("swarm_coder",),
    "swarm_work": ("swarm",), "swarm_author_check": ("swarm",), "swarm_author_adapter": ("swarm",),
    # The verifiers are forked dynamically by swarm_verify_fork, one per focus.
    "swarm_verify": ("swarm",), "swarm_design": ("swarm",),
    # `board decide` runs the Architect's tie-break session from the team channel (architect_decide.py).
    "architect_decide": ("swarm",),
    # The rules for writing a check, given by swarm_setup to the plan, the review, check authors and architect_decide.
    "check_rules": ("swarm",),
    # An item's reviewer is chosen by swarm_item_prep: the build's item reviewer, or a QA charter's challenger.
    "swarm_review_item": ("swarm_item",), "qa_work": ("qa",), "qa_challenge": ("qa",),
    # A product run's lens and its skeptic (common/product.prep).
    "product_work": ("product",), "product_challenge": ("product",),
}


def _workflow_prompt_uses() -> dict[str, list[str]]:
    """Which workflows run each templateKey, read from the workflow definitions."""
    import json
    uses: dict[str, set[str]] = {}

    def walk(tasks, name):
        for task in tasks:
            key = (task.get("inputParameters") or {}).get("templateKey") if task.get("name") == "coding_agent" else None
            if isinstance(key, str) and key and not key.startswith("${"):
                uses.setdefault(key, set()).add(name)
            for branch in (task.get("decisionCases") or {}).values():
                walk(branch, name)
            for field_name in ("defaultCase", "loopOver"):
                walk(task.get(field_name) or [], name)
            for branch in task.get("forkTasks") or []:
                walk(branch, name)
    for path in sorted((_DEFAULTS_DIR.parents[1] / "workflows").glob("*.json")):
        try:
            definition = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        walk(definition.get("tasks") or [], str(definition.get("name") or path.stem))
    return {key: sorted(names) for key, names in uses.items()}


def builtins() -> list[dict]:
    """Every shipped default prompt: the text, the workflows that run it, and the file that replaces it
    for one repository (``.conductor/<key>.md``)."""
    from common.templating import bundled_default
    uses = _workflow_prompt_uses()
    out = []
    for path in sorted(_DEFAULTS_DIR.glob("*.md")):
        key = path.stem
        names = sorted(set(uses.get(key, [])) | set(_CODE_BUILT_USES.get(key, ())))
        out.append({"key": key, "usedBy": names, "repoOverride": f".conductor/{key}.md", "body": bundled_default(key)})
    return out

"""Discovery and text intake for the factory agents."""

import os
import re

import catalog
from common import chores, worker_domain

EXTENSION = "urn:conductor-software-factory:a2a:launch-input:v1"
EXAMPLES = {
    "chore": "In /work/shop, run `git ls-files`",
    worker_domain.BUILD: "In /work/shop, build a cart with a quantity selector.",
    "qa": "Test checkout on https://github.com/example/shop and focus on refunds.",
    "product": "In /work/shop, write a product brief for guest checkout.",
    "pr_review": "Review https://github.com/example/shop/pull/12 and focus on refund rounding.",
    "deploy": "GCP project: example-project\nRegion: us-central1\nDeploy https://github.com/example/shop",
}
_LOCATION = re.compile(
    r"""(?:^|\b(?:in|inside|under|from|on|at|for|test|deploy|inspect|repository|repo|folder|directory|checkout)\s*[:=]?\s+)"""
    r"""(?:`([/~][^`\n]+)`|"([/~][^"\n]+)"|'([/~][^'\n]+)'|((?:/|~/)[^\s,;`"'<>]+))""", re.I | re.M)
_LINK = re.compile(r"(?<![\w./])https://(?:www\.)?github\.com/[^\s<>`\x22']+", re.I)
_PR = re.compile(r"(?<![\w./])[-\w.]+/[-\w.]+#\d+\b")


def message_schema():
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object", "title": "message/send params.message",
        "required": ["kind", "role", "messageId", "parts"],
        "properties": {"kind": {"const": "message"}, "role": {"const": "user"},
                       "messageId": {"type": "string", "pattern": r"\S"},
                       "contextId": {"type": "string"},
                       "parts": {"type": "array", "minItems": 1, "items": {"oneOf": [
                           {"type": "object", "required": ["kind", "text"],
                            "properties": {"kind": {"const": "text"}, "text": {"type": "string"}}},
                           {"type": "object", "required": ["kind", "data"],
                            "properties": {"kind": {"const": "data"}, "data": {"type": "object",
                                "description": "Use fields from inputSchema. Required alternatives apply to the combined message."}}},
                       ]}}},
        "not": {"anyOf": [{"required": ["taskId"]}, {"required": ["referenceTaskIds"]}]},
    }


def brief_field(workflow):
    return "reviewGuidance" if workflow == "pr_review" else "description"


def apply_text(workflow, text, values):
    """Route an explicit target on the worker. Keep prose as the downstream agent's brief."""
    if not text.strip():
        raise ValueError("Supply a nonblank text part.")
    if not (values.get("repoPath") or values.get("link")):
        paths = [] if workflow == "pr_review" else list(_LOCATION.finditer(text))
        links = [m.group().rstrip(".,;:!)]}") for m in _LINK.finditer(text)]
        if workflow == "pr_review" and not links:
            links = _PR.findall(text)
        targets = {("repoPath", m[1] or m[2] or m[3] or m[4].rstrip(".,;:!?)")) for m in paths}
        targets.update(("link", link) for link in links)
        if len(targets) != 1:
            raise ValueError("Specify one target in the text or in a data part. Example: " + EXAMPLES[workflow])
        key, target = targets.pop()
        values[key] = target
        # Remove a leading routing phrase so an exact chore still takes its command-only path.
        if (paths and not text[:paths[0].start()].strip()
                and not re.match(r"(test|deploy|inspect)\b", paths[0].group(), re.I)
                and text[paths[0].end():].startswith((",", "\n"))):
            text = text[paths[0].end():].lstrip(", \t\r\n")
    if workflow == "deploy":
        for field, label in (("gcpProject", "GCP project"), ("gcpRegion", "(?:GCP )?region")):
            for value in re.findall(rf"^{label}\s*:\s*([\w.-]+)[ \t]*$", text, re.M | re.I):
                if field in values and value != values[field]:
                    raise ValueError(f"Conflicting values for {field}.")
                values[field] = value
    field = brief_field(workflow)
    if field in values:
        raise ValueError(f"Supply either text or the {field} field.")
    values[field] = text.strip()


def _present(name):
    return {"required": [name], "properties": {name: {"type": "string", "pattern": r"\S"}}}


def contract(workflow):
    spec = catalog.CATALOG[workflow]
    properties = {"worker": {"type": "string", "description": "Optional worker domain."}}
    required = []
    for f in spec.fields:
        kind = {"bool": "boolean", "int": "integer", "float": "number"}.get(f.kind, "string")
        prop = {"type": kind, "title": f.label}
        if f.help:
            prop["description"] = f.help
        if f.choices:
            prop["enum"] = list(f.choices)
        if f.default is not None:
            prop["default"] = f.form_default
        if f.must_fill:
            required.append(f.name)
        if f.name in ("skills", "roleSkills", "suites", "contextFiles"):
            prop["type"] = {"skills": ["string", "array", "object"], "roleSkills": ["string", "object"],
                            "suites": ["string", "array"], "contextFiles": ["string", "array"]}[f.name]
        properties[f.name] = prop

    groups = catalog.AT_LEAST_ONE_OF_GROUPS.get(workflow, ())
    rules = [{"anyOf": [_present(n) for n in group]} for group in groups]
    if workflow == "chore":
        properties["tool"]["enum"] = ["", *sorted(chores.TOOLS)]
        properties["category"]["enum"] = ["", *sorted({t.category for t in chores.TOOLS.values()})]
        rules.append({"if": {"required": ["tool"], "properties": {"tool": {"const": "run-an-exact-command"}}},
                      "then": _present("command")})
    if workflow == "deploy":
        for n, env in (("gcpProject", "DEPLOY_GCP_PROJECT"), ("gcpRegion", "DEPLOY_GCP_REGION")):
            if not os.getenv(env, "").strip():
                required.append(n)
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
              "title": spec.action, "additionalProperties": False, "properties": properties}
    if required:
        schema["required"] = required
        for n in required:
            properties[n]["pattern"] = r"\S"
    if rules:
        schema["allOf"] = rules
    requirements = [" or ".join(g) for g in groups] + required
    return schema, "Supply " + " and ".join(f"({r})" if " or " in r else r for r in requirements) + "."

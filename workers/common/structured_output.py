"""Salvage a structured output the agent submitted but the CLI's validator rejected.

A session that must return JSON (``output_format: json_schema``) ends ``error_max_structured_output_retries``
after five rejected StructuredOutput calls, and the task fails although the agent wrote the answer. Two
mangled shapes were seen live (runs a062184f and a33d7061, the retrospective and the program planner):

- the whole payload emitted as tagged text inside ONE property's string —
  ``{"summary": "...</summary>\\n<subtasks>[{...}]</subtasks>"}`` — so the required property is "missing";
- the raw tool input the CLI could not parse — ``{"__unparsedToolInput": {"raw": "{...}"}}``;
- a property emitted as the tool call's own markup inside the one before it —
  ``{"assessment": "...</parameter>\n<parameter name=\"items\">[]"}`` (the lead's review of run 9928d456, three
  times: it then sent ``{"assessment": "test", "items": [{"id": "x", ...}]}``, and round 2 built item ``x``).

``salvage`` untangles each submitted payload (the runner keeps them whole as ``structured_attempts``) and
returns the newest one that validates against the schema, so the session's answer is kept instead of the
task failing or the agent sending a placeholder to get past the validator.
"""

from __future__ import annotations

import json
import re
from typing import Any


def _mapping(v) -> dict:
    return {str(k): val for k, val in v.items()} if isinstance(v, dict) else {}


def _parse(text: str, prop_schema: dict) -> Any:
    """A tagged segment's value, typed by the property's schema."""
    text = text.strip()
    kind = prop_schema.get("type")
    if kind in ("array", "object", "number", "integer", "boolean") or (kind is None and text[:1] in "[{"):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


# A property as the tool call's own markup: ``<parameter name="items">``.
_PARAM = r"""<parameter\s+name=["']{}["']\s*>"""


def untangle(payload, schema) -> dict:
    """The payload with any property emitted as tagged text restored to a real property, and an
    unparsed raw tool input parsed. A payload needing neither is returned unchanged."""
    x = _mapping(payload)
    props = _mapping(_mapping(schema).get("properties"))
    unparsed = _mapping(x.get("__unparsedToolInput"))
    if unparsed and isinstance(unparsed.get("raw"), str):
        try:
            parsed = json.loads(unparsed["raw"])
        except ValueError:
            return x
        return _mapping(parsed) if isinstance(parsed, dict) else x
    names = [n for n in props]
    out = dict(x)
    for key, val in x.items():
        if not isinstance(val, str) or "<" not in val:
            continue
        found: dict[str, Any] = {}
        for name in names:
            if name == key or name in x:
                continue
            n = re.escape(name)
            m = (re.search(rf"<{n}>(.*?)(?:</{n}>|$)", val, flags=re.S)
                 or re.search(_PARAM.format(n) + r"(.*?)(?:</parameter>|<parameter\s+name=|$)", val, flags=re.S))
            if m:
                found[name] = _parse(m.group(1), _mapping(props.get(name)))
        if not found:
            continue
        opens = "|".join(rf"<{re.escape(n)}>|" + _PARAM.format(re.escape(n)) for n in found)
        head = re.split(r"\s*</" + re.escape(key) + r">|\s*</parameter>|\s*(?:" + opens + r")", val, maxsplit=1)[0]
        out[key] = _parse(re.sub(rf"^\s*<{re.escape(key)}>\s*", "", head), _mapping(props.get(key)))
        out.update(found)
    return out


def validates(obj, schema) -> bool:
    try:
        import jsonschema
    except ImportError:  # the shape checks that matter without the library
        s = _mapping(schema)
        return isinstance(obj, dict) and all(k in obj for k in s.get("required") or [])
    try:
        jsonschema.validate(obj, _mapping(schema))
        return True
    except jsonschema.ValidationError:
        return False


def salvage(attempts: list, schema) -> dict | None:
    """The newest submitted payload that, untangled, satisfies the schema; None when none does."""
    for raw in reversed(list(attempts or [])):
        fixed = untangle(raw, schema)
        if fixed and validates(fixed, schema):
            return fixed
    return None


# Twice the size, not four times: the lead's real review of run 9928d456 was 3.7 times its placeholder (745
# characters to 203) and was not kept. An answer sent again in the right shape is about the size it was.
PLACEHOLDER_RATIO = 2


def prefer_substantive(accepted, attempts: list, schema) -> dict | None:
    """The payload the validator rejected that the agent actually meant, when the one it accepted is a
    placeholder sent to get past it. The program planner wrote a six-subsystem plan twice as tagged text
    inside 'summary' (rejected: no 'subtasks' property), then sent ``{"subtasks": [{"id": "design",
    "description": "test", "acceptanceCriteria": ["ok"]}]}``, which validated; the program built one
    document and reported itself delivered (run b8dc259b). A rejected payload that untangles into a
    schema-valid one at least ``PLACEHOLDER_RATIO`` times the size of the accepted one is that answer;
    None when the accepted payload stands."""
    base = json.dumps(_mapping(accepted), sort_keys=True, default=str)
    best, best_len = None, 0
    for raw in attempts or []:
        if _mapping(raw) == _mapping(accepted):
            continue
        fixed = untangle(raw, schema)
        if not fixed or fixed == _mapping(accepted) or not validates(fixed, schema):
            continue
        size = len(json.dumps(fixed, sort_keys=True, default=str))
        if size > best_len:
            best, best_len = fixed, size
    if best is not None and best_len >= PLACEHOLDER_RATIO * len(base):
        return best
    return None

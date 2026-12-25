"""Business rules as decision tables (rules/*.json): the first rule whose conditions all hold gives the outcome."""
import json
import operator
import re

from harness.paths import RULES

_OPS = {">=": operator.ge, "<=": operator.le, "!=": operator.ne, ">": operator.gt, "<": operator.lt, "==": operator.eq}


def load(table: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", table or ""):
        raise ValueError(f"no decision table {table!r}")
    path = RULES / f"{table}.json"
    if not path.is_file():
        raise ValueError(f"no decision table {table!r} in rules/")
    return json.loads(path.read_text(encoding="utf-8"))


def holds(condition, value) -> bool:
    if condition in ("*", None):
        return True
    if isinstance(condition, str):
        m = re.fullmatch(r"\s*(>=|<=|!=|==|>|<)\s*(-?\d+(?:\.\d+)?)\s*", condition)
        if m:
            try:
                return _OPS[m.group(1)](float(value), float(m.group(2)))
            except (TypeError, ValueError):
                return False
    return condition == value


def evaluate(table: dict, facts: dict) -> dict:
    """The outcome of the first matching rule (hit policy FIRST), or every match (COLLECT)."""
    matches = [r["then"] for r in table["rules"] if all(holds(c, (facts or {}).get(k)) for k, c in r["when"].items())]
    if table.get("hitPolicy", "FIRST") == "COLLECT":
        return {"matches": matches}
    return dict(matches[0]) if matches else {}

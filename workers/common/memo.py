"""Same inputs, same answer: a host-wide store of what a deterministic step (or a model session whose inputs did not
change) produced, keyed by a hash of exactly the inputs that decide it. A step asks before it works and records after.

Each user names its inputs where it asks, so a key never misses one that matters, nor includes one that does not:
- the QA plan (`qa-plan`): the code under test, the request, the suites, the target and the team's width. It was kept
  in a file inside the tree, keyed by the code alone: a run on a branch without the earlier run's unmerged plan never
  found it, and a run with a new focus would have been handed a plan made for another one.
- the lead's review of a round that brought no work (`lead-review`): the tree, the measurement, the request, the
  model rung, the schema and the people's feedback. A resumed run on an unchanged tree paid for a review whose answer
  it already had (common/coding_agent.py).

What it does not hold: the measurement's results (swarm/tasks.py `_measured_tree`, decided by the model-checked
planner) and files a step writes into the tree beside their source (the screen renders, common/product.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time

from common import csf_home


def home() -> str:
    return os.path.expanduser(os.environ.get("SWARM_MEMO_DIR") or str(csf_home.home() / "memo"))


def key(*parts) -> str:
    """The key of these inputs: their canonical JSON, hashed."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()[:40]


def _path(kind: str, k: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in kind)
    return os.path.join(home(), safe, f"{k}.json")


def get(kind: str, k: str) -> dict | None:
    """What was recorded for these inputs, or None."""
    if not k:
        return None
    try:
        with open(_path(kind, k), encoding="utf-8") as fh:
            found = json.load(fh)
    except (OSError, ValueError):
        return None
    return found.get("value") if isinstance(found, dict) and isinstance(found.get("value"), dict) else None


def put(kind: str, k: str, value: dict, *, source: str = "") -> None:
    """Record ``value`` for these inputs (written whole or not at all)."""
    if not k or not isinstance(value, dict):
        return
    path = _path(kind, k)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"value": value, "source": source, "ts": time.time()}, fh)
    os.replace(tmp, path)


def forget(kind: str, k: str) -> None:
    """Drop what was recorded for these inputs: an answer that turned out unusable must not be handed out again."""
    try:
        os.remove(_path(kind, k))
    except OSError:
        pass

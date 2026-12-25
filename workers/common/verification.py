"""Deterministic, read-only build discovery and candidate verification.

Coding agents may suggest commands, but they never get authority to execute a
verification command.  This module derives a small argv-only command set from
repository evidence and runs it in a detached disposable worktree at an exact
commit.  It deliberately has no shell fallback.
"""

from __future__ import annotations

from pathlib import Path


_GENERATED_PARTS = {".gradle", ".gradle-local", ".conductor-verify-build", "build", "target", "dist",
                    "out", "coverage", "__pycache__", ".pytest_cache", ".ruff_cache", ".tox"}


def is_generated_path(path: str) -> bool:
    parts = Path(path).parts
    return any(part in _GENERATED_PARTS for part in parts)



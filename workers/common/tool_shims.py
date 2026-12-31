"""Shared installation and executable lookup for the factory's standalone PATH wrappers."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile

BIN_REL = os.path.join(".cc-cache", "bin")

# R091 put both /private/var/.../bin and /var/.../bin on PATH. pnpm spent
# 37 minutes exec'ing itself. Compare files, including hard links, and skip
# wrappers copied from other worktrees which would delegate back to this one.
# The scripts run in project sandboxes with no import path to the factory.
LOOKUP = r'''
def real_tool(tool):
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(directory, tool)
        if not directory or not os.path.isfile(candidate) or not os.access(candidate, os.X_OK):
            continue
        try:
            if os.path.samefile(candidate, __file__):
                continue
            with open(candidate, "rb") as stream:
                header = stream.read(192)
            if header.startswith(b"#!/usr/bin/env python3\n") and (
                    b"(workers/common/test_budget.py)" in header or b"(workers/common/docker_relay.py)" in header):
                continue
        except PermissionError:
            pass  # An execute-only binary is still a valid command.
        except OSError:
            continue  # A PATH entry may disappear during an install.
        return candidate
    return ""
'''


def install_port(worktree: str) -> None:
    """Make the same allocator available inside a project-only sandbox."""
    install(worktree, ("csf-port",), Path(__file__).with_name("csf_port.py").read_text(encoding="utf-8"))


def install(worktree: str, names: tuple[str, ...], text: str) -> list[str]:
    """Concurrent sessions must see a complete executable, even during a worker handover."""
    folder = Path(worktree, BIN_REL)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    content = text.encode()
    for name in names:
        path = folder / name
        paths.append(str(path))
        if not path.is_symlink() and path.is_file() and path.read_bytes() == content and os.access(path, os.X_OK):
            continue
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(content)
            os.fchmod(tmp.fileno(), 0o755)
        try:
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return paths

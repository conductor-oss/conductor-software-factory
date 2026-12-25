"""Deleting a directory tree the harness made, read-only parts included.

A copy of a run's tree carries the tool caches the run filled (``.cc-cache``). Go writes its module cache
read-only (directories ``0555``, files ``0444``), and ``shutil.rmtree(..., ignore_errors=True)`` leaves such
a tree in place without a word. The verification gate then copied the next reproduction into a directory
that still existed and failed with ``[Errno 17] File exists`` on every attempt (run 83d2d3c2, a Go
project: four attempts of ``swarm_gate``, the run FAILED after its third round).
"""

from __future__ import annotations

import logging
import os
import shutil

log = logging.getLogger("coding-harness.fs")


def remove_tree(path: str | None, *, must: bool = True) -> None:
    """Delete ``path`` and everything under it. A tree with read-only directories is made writable and
    deleted. If it still cannot go, ``must`` decides: raise with the reason (the caller is about to write
    there), or log it (the caller is tidying up after work whose result must not be lost)."""
    if not path or not os.path.lexists(path):
        return
    try:
        if os.path.islink(path) or not os.path.isdir(path):
            os.remove(path)
            return
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            return
        # What is left could not be deleted: an entry is removed through its directory, so every directory
        # is made writable (and listable), parents before children.
        os.chmod(path, 0o700)
        for parent, dirs, _files in os.walk(path):
            for name in dirs:
                full = os.path.join(parent, name)
                if not os.path.islink(full):
                    try:
                        os.chmod(full, 0o700)
                    except OSError:
                        pass
        shutil.rmtree(path)
    except OSError as e:
        if must:
            raise
        log.warning("left in place, could not be deleted: %s (%s)", path, e)

"""Removes what agent sessions leave in the sandbox's shared temporary folder.

Inside the Claude sandbox every command's TMPDIR is ``/tmp/claude-<uid>``, one folder for every session on the host.
What a session's own commands leave there stays: a QA test that made a folder on each run and never removed it left
51,831 of them, millions of files, and 16 GB were there in all (run 71c482cb, 2026-11-23). The commands the harness
runs get a TMPDIR of their own that goes when they end (check_execution.execute, qa_run.run); this removes the rest
once nothing has touched it for a day.

Never removed: the Claude session folders of projects outside the factory's clones (a person's own sessions in other
repositories), only those of sessions that worked in a factory clone (`.cc-worktrees` in the folder's name).
"""
from __future__ import annotations

import logging
import os
import shutil
import stat
import threading
import time

log = logging.getLogger("coding-harness.workers.tmp_janitor")

STALE_S = 24 * 3600          # untouched this long, an entry is left over
SWEEP_EVERY_S = 3600.0       # how often the fleet looks (a polling interval)


def sandbox_tmp() -> str:
    return os.path.realpath(f"/tmp/claude-{os.getuid()}")


def _kept(name: str) -> bool:
    """A Claude session folder (its name is the session's working directory, slashes made dashes or underscores) of a
    project that is not a factory clone."""
    session_folder = name.startswith(("-Users-", "_Users_", "-home-", "_home_", "-private-", "_private_"))
    return session_folder and ".cc-worktrees" not in name.replace("-cc-worktrees-", ".cc-worktrees")


def _newest_mtime(path: str, budget: int = 2000) -> float:
    """The latest change in an entry, looking at up to ``budget`` items: a folder's own time does not move when a file
    deep inside it is written."""
    try:
        newest = os.lstat(path).st_mtime
    except OSError:
        return time.time()
    if not os.path.isdir(path) or os.path.islink(path):
        return newest
    seen = 0
    for root, dirs, files in os.walk(path):
        for n in dirs + files:
            try:
                newest = max(newest, os.lstat(os.path.join(root, n)).st_mtime)
            except OSError:
                pass
            seen += 1
            if seen >= budget:
                return newest
    return newest


def _writable(func, path, _exc) -> None:
    # Go's module cache and some build outputs are read-only by design: make the item writable and try again.
    try:
        os.chmod(os.path.dirname(path), stat.S_IRWXU)
        os.chmod(path, stat.S_IRWXU)
        func(path)
    except OSError:
        pass


def sweep(root: str | None = None, *, now: float | None = None, stale_s: float = STALE_S) -> list[str]:
    """Remove the entries of ``root`` nobody has touched for ``stale_s``. Returns their names."""
    root = root or sandbox_tmp()
    now = time.time() if now is None else now
    removed = []
    try:
        names = os.listdir(root)
    except OSError:
        return removed
    for name in names:
        if _kept(name):
            continue
        path = os.path.join(root, name)
        if now - _newest_mtime(path) < stale_s:
            continue
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path, onerror=_writable)
            else:
                os.unlink(path)
            removed.append(name)
        except OSError as e:
            log.warning("could not remove %s: %s", path, e)
    if removed:
        log.info("removed %d left-over entr%s from %s", len(removed), "y" if len(removed) == 1 else "ies", root)
    return removed


def start() -> threading.Thread:
    """Sweep now and every hour, in the background, for as long as the fleet runs."""
    def _loop() -> None:
        while True:
            try:
                sweep()
            except Exception:  # noqa: BLE001 - a sweep that fails is tried again next hour; it never stops the fleet
                log.exception("the temporary-folder sweep failed")
            time.sleep(SWEEP_EVERY_S)
    thread = threading.Thread(target=_loop, name="tmp-janitor", daemon=True)
    thread.start()
    return thread

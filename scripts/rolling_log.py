"""Write stdin to a log file that rolls over at a size limit, keeping a few old files.

The worker fleet's output (the supervisor, every poller, every agent CLI they start) went wherever the operator
redirected it, and grew without bound: `~/.conductor-harness/verification-workers.log` reached 118 MB, and a fleet
running for days writes gigabytes. `workers/run_workers.sh` pipes its whole output through this, so the log is
`WORKER_LOG_FILE` and never more than `WORKER_LOG_MAX_MB` (1024) plus `WORKER_LOG_KEEP` (3) older files beside it:
`workers.log.1` is the newest of those, the oldest is deleted at the next roll.

    rolling_log.py <path> [max-bytes] [keep]

Lines are also shown on the terminal when there is one. Ctrl-C does not stop this: it ends when the fleet's output
closes, so the fleet's last lines (its shutdown) are kept.
"""
from __future__ import annotations

import os
import signal
import sys


def rotate(path: str, keep: int) -> None:
    """workers.log -> .1 -> .2 ... -> .keep; the oldest is dropped. With keep 0 the full file is just removed."""
    if keep <= 0:
        os.remove(path)
        return
    oldest = f"{path}.{keep}"
    if os.path.exists(oldest):
        os.remove(oldest)
    for n in range(keep - 1, 0, -1):
        if os.path.exists(f"{path}.{n}"):
            os.replace(f"{path}.{n}", f"{path}.{n + 1}")
    os.replace(path, f"{path}.1")


def copy(source, path: str, max_bytes: int, keep: int, echo=None) -> int:
    """Copy ``source`` line by line into ``path``, rolling before a line would take it past ``max_bytes``.
    Returns the number of rolls."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    out = open(path, "ab")
    size, rolls = out.tell(), 0
    for line in source:
        if size and size + len(line) > max_bytes:
            out.close()
            rotate(path, keep)
            out = open(path, "ab")
            size, rolls = 0, rolls + 1
        out.write(line)
        out.flush()
        size += len(line)
        if echo is not None:
            try:
                echo.write(line)
                echo.flush()
            except OSError:
                echo = None  # the terminal went away; the file still gets every line
    out.close()
    return rolls


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    path = os.path.expanduser(argv[0])
    max_bytes = int(argv[1]) if len(argv) > 1 else 1024 * 1024 * 1024
    keep = int(argv[2]) if len(argv) > 2 else 3
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # the fleet's own shutdown output still arrives after Ctrl-C
    echo = sys.stdout.buffer if sys.stdout.isatty() else None
    copy(sys.stdin.buffer, path, max(max_bytes, 1), keep, echo)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

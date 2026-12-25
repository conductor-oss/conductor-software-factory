"""Initialize the factory home before any shell reads settings. Never execute a migration source."""
from contextlib import closing
import fcntl
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile


def copy_missing(src, dst):
    # Never follow a link into a different tree or resurrect deleted database sidecars.
    if src.is_symlink() or dst.is_symlink() or src.name.endswith(("-wal", "-shm", "-journal")):
        return
    if src.is_dir():
        dst.mkdir(mode=0o700, exist_ok=True)
        for item in src.iterdir():
            copy_missing(item, dst / item.name)
    elif src.is_file() and not dst.exists():
        with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
            staged = Path(tmp) / "copy"
            with src.open("rb") as stream:
                database = stream.read(16) == b"SQLite format 3\0"
            if database:
                # Include committed WAL pages without copying a live WAL or lock file.
                with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as old, \
                        closing(sqlite3.connect(staged)) as new:
                    old.backup(new)
            else:
                shutil.copyfile(src, staged)
            staged.chmod(0o700 if src.stat().st_mode & 0o100 else 0o600)
            os.link(staged, dst)


def migrate(root, target, *, include_database=True):
    legacy = Path.home() / ".conductor-harness"
    copy_missing(root / ".env", target / ".env")
    copy_missing(root / "workers/state", target / "state")
    for name in ("actors.json", "actors.json.people.db", "actors.json.roles.db"):
        copy_missing(Path.home() / ".conductor-code" / name, target / name)
    for path in legacy.glob("*.log*"):
        copy_missing(path, target / "logs" / path.name)
    for name in ("a2a.db", "turn-history.sqlite3", "model-profiles", "permissions", "skills",
                 "measurements", "memo", "deploy", "opened", "templates", "antigravity", "state"):
        copy_missing(legacy / name, target / name)
    if include_database:
        copy_missing(legacy / "factory.sqlite3", target / "factory.sqlite3")


def prepare(root, default, migrate_data=migrate, marker=".migrated-v1"):
    os.umask(0o077)
    override = os.getenv("CSF_HOME") or os.getenv("CONDUCTOR_HARNESS_HOME")
    target = Path(override).expanduser() if override else default
    if not target.is_absolute():
        sys.exit("CSF_HOME must be an absolute path")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.stat().st_uid != os.getuid() or target.stat().st_mode & 0o077:
        sys.exit(f"Use a private directory owned by this account for CSF_HOME ({target}, mode 0700)")
    with (target / ".setup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for name in ("logs", "cache", "skills", "state", "memo", "deploy"):
            (target / name).mkdir(mode=0o700, exist_ok=True)
        # A custom home is independent, including when used by an isolated worker.
        if target == default and not (target / marker).exists():
            migrate_data(root, target)
            (target / marker).touch()
    print(target)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), Path.home() / ".csf")

"""Applies every numbered SQL file in migrations/ not applied yet, in order, each in its own transaction, on SQLite
or PostgreSQL alike.

The schema changes only by adding the next file (002_..., 003_...); an applied file is never edited. The files are
written in the SQL both databases speak; the one thing they spell differently, a table's generated key, is written
`{{id}}` and becomes `integer primary key autoincrement` (SQLite) or `bigint generated always as identity primary
key` (PostgreSQL). gunicorn's master applies them once when it starts, before any worker serves (gunicorn.conf.py,
`on_starting`); `app-migrate` applies them on their own (a release step).
"""

import logging
import sqlite3
from pathlib import Path

from app import logs
from app.db import Database, sqlite_path
from app.settings import Settings

MIGRATIONS = Path(__file__).parent / "migrations"
IDENTITY = {
    "sqlite": "integer primary key autoincrement",
    "postgres": "bigint generated always as identity primary key",
}
_TABLE = (
    "create table if not exists schema_migrations "
    "(name text primary key, applied_at timestamptz not null default current_timestamp)"
)
# Two instances starting together on PostgreSQL take turns: the second sees what the first applied.
_LOCK = 7_270_001
log = logging.getLogger(__name__)


def render(sql: str, dialect: str) -> str:
    return sql.replace("{{id}}", IDENTITY[dialect])


def apply(database_url: str, directory: Path = MIGRATIONS) -> list[str]:
    db = Database(database_url)
    files = sorted(directory.glob("*.sql"))
    applied = _apply_postgres(database_url, files) if db.dialect == "postgres" else _apply_sqlite(database_url, files)
    for name in applied:
        log.info("migration applied", extra={"migration": name})
    return applied


def _apply_sqlite(url: str, files: list[Path]) -> list[str]:
    path = sqlite_path(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    applied: list[str] = []
    # autocommit=True: no implicit transactions, so each file runs inside the begin/commit written here.
    conn = sqlite3.connect(path, autocommit=True)
    try:
        conn.execute(_TABLE)
        for f in files:
            # Read what is applied inside the write lock: two processes starting together take turns.
            conn.execute("begin immediate")
            if conn.execute("select 1 from schema_migrations where name = ?", (f.name,)).fetchone():
                conn.execute("rollback")
                continue
            try:
                conn.executescript(render(f.read_text(), "sqlite"))
                conn.execute("insert into schema_migrations (name) values (?)", (f.name,))
                conn.execute("commit")
            except BaseException:
                conn.execute("rollback")
                raise
            applied.append(f.name)
    finally:
        conn.close()
    return applied


def _apply_postgres(url: str, files: list[Path]) -> list[str]:
    import psycopg

    applied: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(_TABLE)
        conn.execute("select pg_advisory_lock(%s)", (_LOCK,))
        try:
            done = {row[0] for row in conn.execute("select name from schema_migrations")}
            for f in files:
                if f.name in done:
                    continue
                with conn.transaction():
                    conn.execute(render(f.read_text(), "postgres").encode())
                    conn.execute("insert into schema_migrations (name) values (%s)", (f.name,))
                applied.append(f.name)
        finally:
            conn.execute("select pg_advisory_unlock(%s)", (_LOCK,))
    return applied


def main() -> None:
    settings = Settings()
    logs.configure(settings.log_level)
    apply(settings.database())

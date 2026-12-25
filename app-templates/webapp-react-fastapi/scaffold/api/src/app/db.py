"""The database: SQLite by default (a file under DATA_DIR, created on first start, no setup), PostgreSQL when
DATABASE_URL names one (postgres://... or postgresql://...).

Both are spoken in the same explicit SQL with %s placeholders and bound parameters; for SQLite the placeholders
become `?`. One connection per unit of work, committed when the block ends without an error and rolled back when it
raises. A constraint the database refuses is raised as IntegrityError, whichever database refused it.
"""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

Row = tuple[Any, ...]
Params = Sequence[Any]


class IntegrityError(Exception):
    """The database refused a write: a check, unique or not-null constraint."""


def dialect_of(url: str) -> str:
    if url.startswith(("postgres://", "postgresql://")):
        return "postgres"
    if url.startswith("sqlite:///"):
        return "sqlite"
    raise ValueError(f"DATABASE_URL must be sqlite:///<path> or postgres://...: got {url.split('://')[0]}://")


def sqlite_path(url: str) -> Path:
    return Path(url.removeprefix("sqlite:///"))


def timestamp(value: Any) -> datetime:
    """A timestamp column as an aware datetime: PostgreSQL returns one, SQLite stores `YYYY-MM-DD HH:MM:SS` in UTC."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class Session:
    """One unit of work on one connection: `run` a statement, read `one` row or `all` rows."""

    def __init__(self, conn: Any, dialect: str) -> None:
        self._conn = conn
        self._dialect = dialect

    def _execute(self, sql: str, params: Params) -> Any:
        if self._dialect == "sqlite":
            sql = sql.replace("%s", "?")
        try:
            return self._conn.execute(sql, tuple(params))
        except sqlite3.IntegrityError as e:
            raise IntegrityError(str(e)) from e
        except Exception as e:
            if self._dialect == "postgres":
                import psycopg

                if isinstance(e, psycopg.IntegrityError):
                    raise IntegrityError(str(e)) from e
            raise

    def run(self, sql: str, params: Params = ()) -> None:
        self._execute(sql, params)

    def one(self, sql: str, params: Params = ()) -> Row | None:
        row = self._execute(sql, params).fetchone()
        return tuple(row) if row is not None else None

    def all(self, sql: str, params: Params = ()) -> list[Row]:
        return [tuple(r) for r in self._execute(sql, params).fetchall()]


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        self.dialect = dialect_of(url)

    @contextmanager
    def connect(self) -> Iterator[Session]:
        if self.dialect == "postgres":
            # Imported only for PostgreSQL: the default (SQLite) needs nothing beyond the standard library.
            import psycopg

            with psycopg.connect(self.url) as pg:
                yield Session(pg, self.dialect)
            return
        path = sqlite_path(self.url)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, autocommit=False)
        try:
            conn.execute("pragma foreign_keys = on")
            yield Session(conn, self.dialect)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def ping(self) -> None:
        """Raises unless the database answers."""
        with self.connect() as s:
            s.one("select 1")

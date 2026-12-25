"""Resolve factory state identically in the launcher, workers and console."""
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


def _configured_dsn():
    return os.getenv("FACTORY_PG_DSN") or os.getenv("SWARM_BLACKBOARD_PG_DSN")


def backend():
    # A DSN alone selected PostgreSQL before SQLite became the local default.
    choice = os.getenv("FACTORY_STORAGE") or ("postgres" if _configured_dsn() else "sqlite")
    if choice not in {"sqlite", "postgres", "files"}:
        raise ValueError("FACTORY_STORAGE must be sqlite, postgres or files")
    return choice


def dsn():
    if backend() == "postgres":
        return _configured_dsn() or "postgresql://localhost/software_factory"
    return None


def sqlite_path():
    home = Path(os.getenv("CONDUCTOR_HARNESS_HOME") or "~/.conductor-harness").expanduser()
    if not home.is_absolute():
        raise ValueError("Use an absolute CONDUCTOR_HARNESS_HOME so workers and console share storage")
    return home / "factory.sqlite3"


@contextmanager
def sqlite_db(path=None, *, write=False):
    path = path or sqlite_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Protect the file even when the harness directory already exists.
    if not path.exists():
        try:
            path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass  # A concurrent worker created it first.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            db.execute("PRAGMA journal_mode=WAL")
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db


def connect():
    import psycopg
    target = dsn()
    if not target:
        raise ValueError("PostgreSQL storage is not selected")
    return psycopg.connect(target, application_name='software-factory')


def description():
    if backend() == "sqlite":
        with sqlite_db(write=True):
            return f"SQLite {sqlite_path()}"
    if not dsn():
        return 'offline files'
    with connect() as db:
        return 'PostgreSQL database ' + db.execute('SELECT current_database()').fetchone()[0]


@contextmanager
def scoped(schema, *, initialize=False, write_lock=False, mapping=False):
    from psycopg import sql
    from psycopg.rows import dict_row
    with connect() as db:
        if initialize or write_lock:
            db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (schema,))
        if initialize:
            db.execute(sql.SQL('CREATE SCHEMA IF NOT EXISTS {}').format(sql.Identifier(schema)))
        db.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(schema)))
        if mapping:
            def factory(cursor):
                make = dict_row(cursor)
                return lambda values: IndexedRow(make(values))
            db.row_factory = factory
        yield db


class IndexedRow(dict):
    def __getitem__(self, key):
        return tuple(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


class QueryStore:
    def __init__(self, schema, ddl):
        self.schema = schema
        with scoped(schema, initialize=True) as db:
            db.execute(ddl)

    def _query(self, statement, *params):
        with scoped(self.schema, write_lock=statement.startswith('CREATE ')) as db:
            result = db.execute(statement.replace('?', '%s').replace('unixepoch()', 'floor(extract(epoch from now()))::bigint'), params)
            return result.fetchall() if result.description else []

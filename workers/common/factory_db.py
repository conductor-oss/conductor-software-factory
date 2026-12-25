"""Shared factory database. Local files are an explicit offline/test mode."""
import os
from contextlib import contextmanager


def dsn():
    backend = os.getenv('FACTORY_STORAGE','postgres')
    if backend == 'files':
        return None
    if backend != 'postgres':
        raise ValueError('FACTORY_STORAGE must be postgres or files')
    return os.getenv('FACTORY_PG_DSN') or os.getenv('SWARM_BLACKBOARD_PG_DSN') or 'postgresql://localhost/software_factory'


def connect():
    import psycopg
    return psycopg.connect(dsn(), application_name='software-factory')


def description():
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

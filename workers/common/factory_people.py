"""One user identity per issuer and subject, shared by the console and workers."""
from contextlib import contextmanager
from functools import lru_cache
import json

from common import factory_db


def initialize(dsn=None):
    _initialize(dsn or factory_db.dsn() or factory_db.sqlite_path())


@lru_cache(maxsize=8)
def _initialize(database):
    if factory_db.backend() == "sqlite":
        with factory_db.sqlite_db(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS factory_people(
                author TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1, role_override TEXT CHECK(role_override IN ('USER','ADMIN')))""")
            db.execute("CREATE TABLE IF NOT EXISTS factory_admins(email TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS factory_actor_tokens(digest TEXT PRIMARY KEY, actor TEXT NOT NULL)")
            db.execute("""CREATE VIEW IF NOT EXISTS factory_users AS SELECT p.author,p.name,p.email,p.enabled,
                COALESCE(p.role_override, CASE WHEN a.email IS NULL THEN 'USER' ELSE 'ADMIN' END) AS role
                FROM factory_people p LEFT JOIN factory_admins a ON p.email=a.email""")
        return
    with factory_db.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext('factory_users_schema'))")
        db.execute('''CREATE TABLE IF NOT EXISTS factory_people(author text PRIMARY KEY, name text NOT NULL,
                   email text NOT NULL DEFAULT '', enabled integer NOT NULL DEFAULT 1);
                   ALTER TABLE factory_people ADD COLUMN IF NOT EXISTS role_override text
                       CHECK (role_override IN ('USER','ADMIN'));
                   CREATE TABLE IF NOT EXISTS factory_admins(email text PRIMARY KEY);
                   CREATE TABLE IF NOT EXISTS factory_actor_tokens(digest text PRIMARY KEY, actor jsonb NOT NULL);
                   CREATE INDEX IF NOT EXISTS factory_people_name_page ON factory_people ((lower(name) COLLATE "C"), author);
                   CREATE INDEX IF NOT EXISTS factory_people_email_search ON factory_people ((lower(email) COLLATE "C"));
                   DO $$ BEGIN IF to_regclass('factory_users') IS NULL THEN
                   CREATE VIEW factory_users AS SELECT p.author,p.name,p.email,p.enabled,
                   COALESCE(p.role_override, CASE WHEN a.email IS NULL THEN 'USER' ELSE 'ADMIN' END) AS role
                   FROM factory_people p LEFT JOIN factory_admins a ON p.email=a.email;
                   END IF; END $$''')


def query(statement, *values):
    initialize()
    if factory_db.backend() == "sqlite":
        with factory_db.sqlite_db() as db:
            result = db.execute(statement.replace("%s", "?"), values)
            return result.fetchall() if result.description else []
    with factory_db.connect() as db:
        result = db.execute(statement, values)
        return result.fetchall() if result.description else []


def actor_data(value):
    return json.loads(value) if isinstance(value, str) else value


@contextmanager
def token_writer():
    initialize()
    if factory_db.backend() == "sqlite":
        with factory_db.sqlite_db(write=True) as db:
            yield db, "?", "?"
    else:
        with factory_db.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtext('factory_actor_tokens'))")
            yield db, "%s", "%s::jsonb"


def admins(emails):
    initialize()
    if factory_db.backend() == "sqlite":
        with factory_db.sqlite_db(write=True) as db:
            db.execute("DELETE FROM factory_admins")
            db.executemany("INSERT INTO factory_admins VALUES(?)", [(email,) for email in emails])
        return
    with factory_db.connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext('factory_admins'))")
        db.execute('DELETE FROM factory_admins')
        db.execute('INSERT INTO factory_admins SELECT unnest(%s::text[])', (list(emails),))

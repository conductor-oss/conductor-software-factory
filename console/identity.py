"""Local operator and persistent, independently revocable A2A credentials."""
import hashlib
import os
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from common import actors, factory_db


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class ApiKeys:
    def initialize_keys(self):
        self.query("""CREATE TABLE IF NOT EXISTS a2a_api_keys (
            id TEXT PRIMARY KEY, secret_hash TEXT UNIQUE NOT NULL, subject TEXT NOT NULL,
            author TEXT NOT NULL, name TEXT NOT NULL, created BIGINT NOT NULL)""")
        if isinstance(self.store, factory_db.QueryStore):
            self.query("ALTER TABLE a2a_api_keys ADD COLUMN IF NOT EXISTS expires BIGINT")
        else:
            with closing(sqlite3.connect(self.store.filename)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if "expires" not in {row[1] for row in db.execute("PRAGMA table_info(a2a_api_keys)")}:
                    db.execute("ALTER TABLE a2a_api_keys ADD COLUMN expires BIGINT")
        self.query("CREATE INDEX IF NOT EXISTS a2a_keys_owner ON a2a_api_keys(subject, author, created)")

    def query(self, sql, *args):
        if isinstance(self.store, factory_db.QueryStore):
            return self.store._query(sql, *args)
        with closing(sqlite3.connect(self.store.filename)) as db, db:
            return db.execute(sql, args).fetchall()

    def api_keys(self, subject, author):
        rows = self.query("""SELECT id, name, created, expires FROM a2a_api_keys
            WHERE subject=? AND author=? ORDER BY created DESC, id""", subject, author)
        return [{"id": row[0], "name": row[1], "created": row[2], "expires": row[3]} for row in rows]

    def create_api_key(self, subject, author, name, ttl_seconds=None):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.strip().isprintable():
            raise ValueError("Enter a key name of 1 to 80 printable characters.")
        if ttl_seconds is not None and (type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 2147483647):
            raise ValueError("ttlSeconds must be a positive 32-bit integer or null.")
        key = "csf_a2a_" + secrets.token_urlsafe(32)
        key_id = secrets.token_hex(16)
        (created, expires), = self.query("""INSERT INTO a2a_api_keys (id, secret_hash, subject, author, name, created, expires)
            VALUES (?, ?, ?, ?, ?, unixepoch(), unixepoch()+?) RETURNING created, expires""",
            key_id, digest(key), subject, author, name.strip(), ttl_seconds)
        return {"id": key_id, "name": name.strip(), "created": created, "expires": expires, "key": key}

    def revoke_api_key(self, subject, author, key_id):
        return bool(self.query("DELETE FROM a2a_api_keys WHERE subject=? AND author=? AND id=? RETURNING id",
                               subject, author, key_id))

    def key_owner(self, authorization):
        token = re.fullmatch(r"(?i:Bearer) (csf_a2a_[A-Za-z0-9_-]{43})", authorization)
        if token:
            rows = self.query("""SELECT subject, author FROM a2a_api_keys WHERE secret_hash=?
                AND (expires IS NULL OR expires>unixepoch())""", digest(token[1]))
            if rows:
                return rows[0]
        return None


class LocalOperator(ApiKeys):
    def __init__(self):
        self.actor = actors.local_operator()
        if factory_db.dsn():
            self.store = factory_db.QueryStore("factory_local", "SELECT 1")
        elif factory_db.backend() == "sqlite":
            self.store = SimpleNamespace(filename=factory_db.sqlite_path())
        else:
            folder = Path(os.getenv("CONDUCTOR_HARNESS_HOME", "~/.conductor-harness")).expanduser()
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = folder / "a2a.db"
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
            self.store = SimpleNamespace(filename=path)
        self.initialize_keys()

    def origin_for(self, headers, port):
        # Compare the entire authority, including port. Never resolve a caller-supplied hostname.
        if any(k.lower() == "forwarded" or k.lower().startswith("x-forwarded-") for k in headers):
            return None
        hosts = headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0] not in (f"localhost:{port}", f"127.0.0.1:{port}"):
            return None
        origin = "http://" + hosts[0]
        if headers.get_all("Origin", []) not in ([], [origin]):
            return None
        return origin

    def session(self, headers):
        return self.actor["email"], self.actor

    def a2a_actor(self, authorization):
        if self.key_owner(authorization) == (self.actor["email"], self.actor["author"]):
            return self.actor
        return None

    def a2a_token(self, headers):
        return self.create_api_key(self.actor["email"], self.actor["author"], "Temporary token", 3600)["key"]

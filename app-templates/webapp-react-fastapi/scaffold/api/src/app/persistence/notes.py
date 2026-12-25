"""The notes table. Every statement is written out whole with bound parameters, never built from strings, in the
SQL that SQLite and PostgreSQL both speak (src/app/db.py)."""

from typing import Any

from app.db import Database, timestamp
from app.domain.notes import Note


def _note(row: tuple[Any, ...]) -> Note:
    return Note(id=row[0], title=row[1], body=row[2], created_at=timestamp(row[3]))


class SqlNoteRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, title: str, body: str) -> Note:
        with self._db.connect() as s:
            row = s.one(
                "insert into notes (title, body) values (%s, %s) returning id, title, body, created_at", (title, body)
            )
        if row is None:
            raise RuntimeError("insert returned no row")
        return _note(row)

    def get(self, note_id: int) -> Note | None:
        with self._db.connect() as s:
            row = s.one("select id, title, body, created_at from notes where id = %s", (note_id,))
        return _note(row) if row else None

    def page(self, limit: int, offset: int) -> list[Note]:
        with self._db.connect() as s:
            rows = s.all(
                "select id, title, body, created_at from notes order by created_at desc, id desc limit %s offset %s",
                (limit, offset),
            )
        return [_note(r) for r in rows]

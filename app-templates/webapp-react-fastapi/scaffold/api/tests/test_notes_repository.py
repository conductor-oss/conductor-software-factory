"""The repository and the migrations on both databases: SQLite always (a file in a temporary folder), PostgreSQL
too when DATABASE_URL names one (scripts/check.sh runs these under scripts/with-postgres.sh)."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import migrate
from app.db import Database, IntegrityError
from app.persistence.notes import SqlNoteRepository

PG = os.environ.get("DATABASE_URL", "")
BACKENDS = ["sqlite"] + (["postgres"] if PG.startswith(("postgres://", "postgresql://")) else [])


@pytest.fixture(params=BACKENDS)
def url(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[str]:
    if request.param == "sqlite":
        yield f"sqlite:///{tmp_path / 'app.db'}"
        return
    migrate.apply(PG)
    with Database(PG).connect() as s:
        s.run("truncate notes restart identity")
    yield PG


@pytest.fixture
def repository(url: str) -> SqlNoteRepository:
    migrate.apply(url)
    return SqlNoteRepository(Database(url))


def test_migrations_apply_once(url: str) -> None:
    migrate.apply(url)
    assert migrate.apply(url) == []


def test_a_fresh_sqlite_file_is_created_and_migrated(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'new' / 'app.db'}"
    assert migrate.apply(url) == ["001_init.sql"]
    assert (tmp_path / "new" / "app.db").read_bytes()[:16] == b"SQLite format 3\x00"


def test_a_note_is_stored_and_read_back(repository: SqlNoteRepository) -> None:
    note = repository.add("Plan", "one two")
    assert repository.get(note.id) == note
    assert note.created_at.tzinfo is not None
    assert repository.get(note.id + 1) is None


def test_a_page_is_newest_first(repository: SqlNoteRepository) -> None:
    first = repository.add("first", "")
    second = repository.add("second", "")
    assert [n.id for n in repository.page(10, 0)] == [second.id, first.id]
    assert [n.id for n in repository.page(1, 1)] == [first.id]


def test_the_database_refuses_a_blank_title(repository: SqlNoteRepository) -> None:
    with pytest.raises(IntegrityError):
        repository.add("", "")


def test_a_refused_write_leaves_nothing_behind(repository: SqlNoteRepository) -> None:
    with pytest.raises(IntegrityError):
        repository.add("x" * 201, "")
    assert repository.page(10, 0) == []

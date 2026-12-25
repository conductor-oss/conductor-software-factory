"""The repository on SQLite (always) and on PostgreSQL (when DATABASE_URL names one: scripts/with-postgres.sh)."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import migrate
from app.db import Database, IntegrityError
from app.persistence.notes import SqlNoteRepository

PG_URL = os.environ.get("DATABASE_URL", "")
HAS_PG = PG_URL.startswith(("postgres://", "postgresql://"))


@pytest.fixture(params=["sqlite", "postgres"])
def url(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    if request.param == "sqlite":
        return f"sqlite:///{tmp_path / 'app.db'}"
    if not HAS_PG:
        pytest.skip("needs a PostgreSQL DATABASE_URL: run under scripts/with-postgres.sh")
    migrate.apply(PG_URL)
    with Database(PG_URL).connect() as s:
        s.run("truncate notes restart identity")
    return PG_URL


@pytest.fixture
def repository(url: str) -> Iterator[SqlNoteRepository]:
    migrate.apply(url)
    yield SqlNoteRepository(Database(url))


def test_migrations_apply_once(url: str) -> None:
    migrate.apply(url)
    assert migrate.apply(url) == []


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


def test_with_no_database_url_the_data_is_a_sqlite_file_under_data_dir(tmp_path: Path) -> None:
    from app.settings import Settings

    url = Settings(database_url="", data_dir=str(tmp_path / "data")).database()
    assert url == f"sqlite:///{tmp_path / 'data' / 'app.db'}"
    migrate.apply(url)
    assert (tmp_path / "data" / "app.db").read_bytes()[:16] == b"SQLite format 3\x00"

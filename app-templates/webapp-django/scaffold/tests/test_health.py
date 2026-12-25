from pathlib import Path

import pytest
from django.test import Client

from config.settings.base import database


def test_healthz_answers_while_the_process_runs(client: Client) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


@pytest.mark.django_db
def test_readyz_answers_while_the_database_answers(client: Client) -> None:
    assert client.get("/readyz").json() == {"status": "ready"}


def test_with_no_database_url_the_data_is_sqlite_under_data_dir_and_a_postgres_url_is_postgres() -> None:
    assert database("", Path("/data")) == {"ENGINE": "django.db.backends.sqlite3", "NAME": Path("/data/app.db")}
    pg = database("postgres://app:pw@db:5432/app", Path("/data"))
    assert (pg["ENGINE"], pg["HOST"], pg["PORT"], pg["NAME"]) == ("django.db.backends.postgresql", "db", "5432", "app")

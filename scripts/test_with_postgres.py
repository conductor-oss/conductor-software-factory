"""Run the unit tests with the Postgres tests on (`make test-pg`; AGENTS.md, Postgres Policy).

Creates a scratch database on the local Postgres (`PGHOST`, default 127.0.0.1), points
`SWARM_TEST_PG_DSN` at it, runs pytest with the arguments given, and drops that database whatever the
result. It only ever drops the database it created in this process.
"""
from __future__ import annotations

import os
import sys

import psycopg
import pytest
from psycopg import sql


def main(argv: list[str]) -> int:
    host = os.environ.get("PGHOST") or "127.0.0.1"
    name = f"factory_test_{os.getpid()}"
    try:
        admin = psycopg.connect(f"postgresql://{host}/postgres", autocommit=True)
    except psycopg.OperationalError as e:
        print(f"test-pg needs a Postgres it can create a database on; connecting to {host} failed: {e}", file=sys.stderr)
        return 2
    with admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            os.environ["SWARM_TEST_PG_DSN"] = f"postgresql://{host}/{name}"
            return int(pytest.main(argv))
        finally:
            # The tests' stores keep a connection per thread; FORCE closes them so the drop cannot be refused.
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

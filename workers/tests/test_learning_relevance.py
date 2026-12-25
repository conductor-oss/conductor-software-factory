"""Each role's learnings ranked by relevance to its task in Postgres (pgvector), and ranked by shared task terms,
with one warning, wherever they cannot be ranked: on files, without the `vector` extension, without a key."""
import hashlib
import logging
import math
import os
import re

import pytest

import common  # noqa: F401 -- sys.path shim
from conftest import learning_brief
from common import blackboard as bb, relevance, retrospective as retro

THRESHOLD = ("When a check guards a numeric threshold, give it inputs straddling the boundary, one just below and one "
             "at the threshold.")
GRADLE = "When writing a Gradle task path in this build, name the subproject as :example-project-<module>:."
FLYWAY = "When adding a Postgres schema migration, place a date-versioned Flyway file in migration_archive_postgres."
TASK = "Write the unit tests for the minimum secret length threshold: values below and at the boundary."


def fake_embed(texts):
    """A deterministic embedder: each word adds to one of the dimensions, so texts sharing words are close."""
    out = []
    for text in texts:
        v = [0.0] * relevance.DIMENSIONS
        for word in re.findall(r"[a-z]+", text.lower()):
            v[int(hashlib.sha1(word.encode()).hexdigest(), 16) % relevance.DIMENSIONS] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append([x / norm for x in v])
    return out


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    monkeypatch.setattr(relevance, "_warned", set())
    monkeypatch.setattr(relevance, "_tables", set())
    monkeypatch.setattr(bb, "_PG", {})
    monkeypatch.setattr(retro, "host", lambda: "h")
    monkeypatch.setattr(retro, "repo_key", lambda path: "/mine")
    monkeypatch.setattr(retro, "detect_languages", lambda path: [])


def _record():
    # Recorded oldest first: the threshold rule, the one the task is about, is the oldest on its list.
    for n, text in enumerate((THRESHOLD, GRADLE, FLYWAY)):
        retro.record([{"scope": "repo", "text": text, "evidence": "e"}], repo="/mine", languages=[], host_name="h",
                     run=f"r{n}")


def _handed(role="implementer"):
    return [line.split(" [repo] ", 1)[1] for line in learning_brief("/mine", role=role, task=TASK).splitlines()[1:]]


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "coding-harness.relevance"]


def test_on_files_each_role_gets_its_matching_lessons_and_one_warning(fresh, caplog):
    _record()
    with caplog.at_level(logging.WARNING, logger="coding-harness.relevance"):
        assert _handed() == [THRESHOLD]  # unrelated advice is withheld
        assert _handed("reviewer") == [THRESHOLD]
    assert len(_warnings(caplog)) == 1 and "not in Postgres" in _warnings(caplog)[0]


def _postgres(monkeypatch, dsn):
    monkeypatch.setenv(retro.STORE_ENV, dsn)
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        bb.postgres(dsn)
        conn.execute("DELETE FROM swarm_blackboard WHERE cid = %s", (retro.LEARNINGS_RUN,))
        conn.execute("DROP TABLE IF EXISTS learning_embeddings")


def _pg_dsn():
    dsn = os.environ.get("SWARM_TEST_PG_DSN")
    if not dsn:
        pytest.skip("SWARM_TEST_PG_DSN not set; learnings ranked in Postgres are not exercised")
    return dsn


def _with_vector(dsn):
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'").fetchone():
            pytest.skip("pgvector is not installed on the test Postgres server")
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")  # the operator's one step, as a superuser


def test_in_postgres_each_role_gets_its_learnings_most_relevant_first(fresh, monkeypatch, caplog):
    """The order follows the task, not the time a learning was recorded; each learning is embedded once, in a side
    table, and the learning facts keep their bytes."""
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    calls = []
    monkeypatch.setattr(relevance, "embedder", lambda: lambda texts: calls.append(len(texts)) or fake_embed(texts))
    _record()
    import psycopg
    with psycopg.connect(dsn) as conn:
        facts = sorted(conn.execute("SELECT key, body FROM swarm_blackboard WHERE cid = %s",
                                    (retro.LEARNINGS_RUN,)).fetchall())
        with caplog.at_level(logging.WARNING, logger="coding-harness.relevance"):
            handed = _handed()
            assert handed == [THRESHOLD]
            assert _handed("verifier")[0] == THRESHOLD
        assert _warnings(caplog) == []
        assert calls == [4, 1]  # the task and the three learnings, then the second task alone
        rows = conn.execute("SELECT id, model FROM learning_embeddings ORDER BY id").fetchall()
        assert rows == sorted((retro.learning_id(t), relevance.MODEL) for t in (THRESHOLD, GRADLE, FLYWAY))
        assert sorted(conn.execute("SELECT key, body FROM swarm_blackboard WHERE cid = %s",
                                   (retro.LEARNINGS_RUN,)).fetchall()) == facts
        # Roles still decide who may be given a learning; relevance only orders what a role may be given.
        retro.record([{"scope": "repo", "text": "A reviewer checks threshold tests straddle the boundary at the threshold.",
                       "evidence": "e", "roles": ["reviewer"]}], repo="/mine", languages=[], host_name="h", run="r9")
        assert "A reviewer checks threshold" not in " ".join(_handed("implementer"))
        assert _handed("reviewer")[0].startswith("A reviewer checks threshold")


def test_in_postgres_without_an_embedding_key_each_role_gets_matching_lessons_and_one_warning(fresh, monkeypatch, caplog):
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    monkeypatch.delenv(relevance.KEY_ENV, raising=False)
    _record()
    with caplog.at_level(logging.WARNING, logger="coding-harness.relevance"):
        assert _handed() == [THRESHOLD]
        assert _handed("reviewer") == [THRESHOLD]
    assert len(_warnings(caplog)) == 1 and relevance.KEY_ENV in _warnings(caplog)[0]


def test_in_postgres_without_the_vector_extension_each_role_gets_matching_lessons_and_one_warning(fresh, monkeypatch, caplog):
    """The factory never creates the extension (its login is not a superuser); it says how to install it."""
    import psycopg
    from psycopg import sql
    base = _pg_dsn()
    name = f"factory_test_novector_{os.getpid()}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            dsn = psycopg.conninfo.make_conninfo(base, dbname=name)
            _postgres(monkeypatch, dsn)
            monkeypatch.setattr(relevance, "embedder", lambda: fake_embed)
            _record()
            with caplog.at_level(logging.WARNING, logger="coding-harness.relevance"):
                assert _handed() == [THRESHOLD]
                assert _handed("verifier") == [THRESHOLD]
            assert len(_warnings(caplog)) == 1 and "CREATE EXTENSION vector" in _warnings(caplog)[0]
        finally:
            bb._PG.pop(dsn, None)
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def test_in_postgres_roles_that_share_a_task_have_it_embedded_once(fresh, monkeypatch):
    """An item's implementer and reviewer, and the lead and the round's evaluator, are read in one step on one task."""
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    calls = []
    monkeypatch.setattr(relevance, "embedder", lambda: lambda texts: calls.append(list(texts)) or fake_embed(texts))
    _record()
    got = {r: h["text"] for r, h in retro.handouts("/mine", roles=("implementer", "reviewer"), tasks=[TASK])[0].items()}
    assert len(calls) == 1 and calls[0][0] == TASK and sorted(calls[0][1:]) == sorted([THRESHOLD, GRADLE, FLYWAY])
    for role in ("implementer", "reviewer"):
        assert got[role] == learning_brief("/mine", role=role, task=TASK)
        assert got[role].splitlines()[1].endswith(f" [repo] {THRESHOLD}")


def test_in_postgres_many_tasks_are_ranked_with_one_embedding_request_in_the_order_each_gets_alone(fresh, monkeypatch):
    """A step that hands each of its check authors its learnings ranks one pool for many tasks: one request for every
    task and every learning not yet embedded, and each task's order is the one it gets ranked alone."""
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    calls = []
    monkeypatch.setattr(relevance, "embedder", lambda: lambda texts: calls.append(len(texts)) or fake_embed(texts))
    _record()
    pool = retro.everything()
    tasks = [TASK, "Name the Gradle subproject in the task path", "Add a Flyway migration for the archive"]
    backend = bb.backend_from_env(retro.store())
    together = relevance.rank_each(pool, tasks, backend=backend)
    assert calls == [len(tasks) + 3]  # three tasks and three learnings, in one request
    assert [[x["text"] for x in r][0] for r in together] == [THRESHOLD, GRADLE, FLYWAY]
    alone = [relevance.rank(pool, t, backend=backend) for t in tasks]
    assert [[x["id"] for x in r] for r in together] == [[x["id"] for x in r] for r in alone]


def test_in_postgres_many_tasks_are_ranked_in_one_statement_and_sent_in_batches(fresh, monkeypatch):
    """A statement per task was 170 round trips for a 170-check plan, and one request for every text could pass the
    provider's limit on a cold board (2026-12-08 review): the order is the same either way."""
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    sizes = []
    monkeypatch.setattr(relevance, "embedder", lambda: lambda texts: sizes.append(len(texts)) or fake_embed(texts))
    _record()
    pool = retro.everything()
    backend = bb.backend_from_env(retro.store())
    tasks = [TASK, "Name the Gradle subproject in the task path", "Add a Flyway migration for the archive"] * 3
    monkeypatch.setattr(relevance, "EMBED_BATCH", 4)
    statements = []
    real = backend.query
    monkeypatch.setattr(backend, "query", lambda *a, **k: statements.append(a[0]) or real(*a, **k))
    batched = relevance.rank_each(pool, tasks, backend=backend)
    assert sizes == [4, 4, 4]  # nine tasks and three learnings not yet embedded, four at a time
    assert sum("ORDER BY t.n" in s for s in statements) == 1 and len(statements) == 4  # extension, have, insert, rank
    monkeypatch.setattr(relevance, "EMBED_BATCH", 100)
    assert [[x["id"] for x in r] for r in batched] == [[x["id"] for x in relevance.rank(pool, t, backend=backend)]
                                                       for t in tasks]


CHECKS = [TASK, "Name the Gradle subproject in the task path", "Add a Flyway migration for the archive"]


def _reads(monkeypatch):
    """Count the reads of the run's lists."""
    reads = []
    real = retro.lists
    monkeypatch.setattr(retro, "lists", lambda **kw: reads.append(1) or real(**kw))
    return reads


def test_on_files_each_check_author_gets_what_it_would_alone_from_one_read_of_the_board(fresh, monkeypatch):
    """A plan's check authors are handed their learnings in one step (2026-12-08 review: one read of the whole board
    per check, 170 for a 170-check plan)."""
    _record()
    alone = [retro.handouts("/mine", roles=("check-author",), tasks=[t])[0]["check-author"] for t in CHECKS]
    reads = _reads(monkeypatch)
    assert [h["check-author"] for h in retro.handouts("/mine", roles=("check-author",), tasks=CHECKS)] == alone and len(reads) == 1


def test_in_postgres_each_check_author_gets_what_it_would_alone_from_one_read_and_one_request(fresh, monkeypatch):
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    calls = []
    monkeypatch.setattr(relevance, "embedder", lambda: lambda texts: calls.append(len(texts)) or fake_embed(texts))
    _record()
    alone = [retro.handouts("/mine", roles=("check-author",), tasks=[t])[0]["check-author"] for t in CHECKS]
    calls.clear()
    reads = _reads(monkeypatch)
    together = [h["check-author"] for h in retro.handouts("/mine", roles=("check-author",), tasks=CHECKS)]
    assert together == alone and len(reads) == 1 and calls == [len(CHECKS)]  # every learning already embedded
    assert [h["given"]["ids"][0] for h in together] == [retro.learning_id(t) for t in (THRESHOLD, GRADLE, FLYWAY)]


def test_in_postgres_a_failed_embedding_request_uses_local_matching_and_stores_nothing(fresh, monkeypatch,
                                                                                             caplog):
    """The request fails after the learnings are read: each role gets local matches, the warning names the failure with
    no connection string or key in it, nothing half-stored, and the next ranking embeds what is still missing."""
    import httpx
    import psycopg
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    monkeypatch.setenv(relevance.KEY_ENV, "sk-test-secret-key")

    def refused(texts):
        raise httpx.ConnectError(f"cannot reach the API from {dsn} with sk-test-secret-key")

    monkeypatch.setattr(relevance, "embedder", lambda: refused)
    _record()
    with caplog.at_level(logging.WARNING, logger="coding-harness.relevance"):
        assert _handed() == [THRESHOLD]
        assert _handed("reviewer") == [THRESHOLD]
    # A failure is said every time, naming whose learnings went unranked (2026-12-08 review: once per process, the
    # second failure said nothing and the first named no run or role).
    first, second = _warnings(caplog)
    assert "roles implementer" in first and "roles reviewer" in second and TASK[:40] in first
    for warning in (first, second):
        assert "ConnectError: cannot reach the API from ***" in warning
        assert dsn not in warning and "sk-test-secret-key" not in warning
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM learning_embeddings").fetchone()[0] == 0
    calls = []
    monkeypatch.setattr(relevance, "embedder", lambda: lambda texts: calls.append(len(texts)) or fake_embed(texts))
    assert _handed()[0] == THRESHOLD and calls == [4]


def test_in_postgres_an_embedding_answer_short_of_vectors_ranks_nothing_and_stores_nothing(fresh, monkeypatch, caplog):
    """Some learnings embedded and the rest not: zipped short, the ones left out would vanish from the ranking."""
    import psycopg
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    monkeypatch.setattr(relevance, "embedder", lambda: lambda texts: fake_embed(texts)[:2])
    _record()
    with caplog.at_level(logging.WARNING, logger="coding-harness.relevance"):
        assert _handed() == [THRESHOLD]
    assert len(_warnings(caplog)) == 1 and "2 vectors for 4 texts" in _warnings(caplog)[0]
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM learning_embeddings").fetchone()[0] == 0


def test_in_postgres_a_secret_where_the_warning_is_cut_is_still_blanked(fresh, monkeypatch, caplog):
    """The warning keeps 300 characters of the error: blanked first, so a cut through a secret leaves no part of it."""
    dsn = _pg_dsn()
    _with_vector(dsn)
    _postgres(monkeypatch, dsn)
    key = "sk-" + "k" * 60
    monkeypatch.setenv(relevance.KEY_ENV, key)

    def refused(texts):
        raise ValueError("x" * (300 - len("ValueError: ") - 30) + key)  # the cut lands 30 characters into the key

    monkeypatch.setattr(relevance, "embedder", lambda: refused)
    _record()
    with caplog.at_level(logging.WARNING, logger="coding-harness.relevance"):
        _handed()
    [warning] = _warnings(caplog)
    assert "***" in warning and "sk-kkk" not in warning

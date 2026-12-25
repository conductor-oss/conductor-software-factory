"""Hosted embedding release check, using only the synthetic corpus in a freshly created scratch Postgres."""
import os

import psycopg
import pytest

from common import blackboard, relevance, retrospective
from cases import DISTRACTORS, FAMILIES, brief, handout, seed


def test_hosted_embeddings_retrieve_each_relevant_lesson_and_withhold_unrelated_advice(tmp_path, monkeypatch):
    dsn = os.environ["SWARM_TEST_PG_DSN"]
    assert os.environ.get(relevance.KEY_ENV), "An OpenAI embedding key is required for the hosted ranking check"
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    store = seed(blackboard.postgres(dsn), [case.lesson for case in FAMILIES.values()], repo=retrospective.repo_key(str(tmp_path)))
    def fallback_used(*_):
        pytest.fail("Postgres semantic selection fell back to local term ranking")

    monkeypatch.setattr(relevance, "lexical_orders", fallback_used)
    for family, case in FAMILIES.items():
        selected = handout(store, tmp_path, case.role, brief(family, 0))
        assert selected["given"]["ids"] == [retrospective.learning_id(case.lesson)]
    assert handout(store, tmp_path, "verifier", "Compile a Rust JVM JIT")["given"]["ids"] == []
    # A silent fallback could also pass the selections. Require all fixture embeddings to have reached Postgres.
    assert store.query("SELECT count(*) FROM learning_embeddings WHERE model=%s", (relevance.MODEL,)) == [(len(DISTRACTORS) + len(FAMILIES),)]

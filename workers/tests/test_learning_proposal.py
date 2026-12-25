"""Retrospectives keep learning usage on the board, including across retries."""
import os

import pytest

import common  # noqa: F401 -- sys.path shim
from common import blackboard as bb, retrospective as retro


RULE = "When a check guards a numeric threshold, give it inputs one just below and one at the threshold."


@pytest.fixture(params=["files", "postgres"])
def boards(request, monkeypatch, tmp_path):
    """The learnings board on files, or in a real Postgres (``SWARM_TEST_PG_DSN``, ``make test-pg``)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    if request.param == "postgres":
        dsn = os.environ.get("SWARM_TEST_PG_DSN")
        if not dsn:
            pytest.skip("SWARM_TEST_PG_DSN not set; learnings in Postgres are not exercised")
        import psycopg
        monkeypatch.setattr(bb, "_PG", {})
        bb.postgres(dsn)  # creates the table
        wipe = "DELETE FROM swarm_blackboard WHERE cid = %s"
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(wipe, (retro.LEARNINGS_RUN,))
            monkeypatch.setenv(retro.STORE_ENV, dsn)
            yield
            conn.execute(wipe, (retro.LEARNINGS_RUN,))
        return
    yield


def _learn(text, roles=None):
    retro.record([{"scope": "process", "text": text, "evidence": "e", **({"roles": roles} if roles else {})}],
                 repo="/mine", languages=[], host_name="h", run="r0")
    return retro.learning_id(text)


def _ran(run, lid, *, role="check-author", prompt="swarm_author_check", applied=True):
    """One run whose agent of ``role`` was handed ``lid`` through ``prompt`` and listed it as applied (or not)."""
    retro.note_use(run, role=role, agent="a", prompt=prompt, given=[lid],
                   structured={"learningsApplied": [lid] if applied else []})
    retro.note_applied(run)


def test_a_retried_retrospective_copies_nothing_twice_and_never_reads_every_runs_copies(boards, monkeypatch):
    """What a run copied is read from its own board: the learnings board's copies are every run's, and only grow
    (2026-12-08 review)."""
    lid = _learn(RULE)
    _ran("run-a", lid)
    _ran("run-b", lid)
    before = len(retro._facts(retro.APPLIED_KIND))
    real = retro._facts
    monkeypatch.setattr(retro, "_facts", lambda kind, backend=None: pytest.fail("read every run's copies")
                        if kind == retro.APPLIED_KIND else real(kind, backend))
    assert retro.note_applied("run-a") == [lid]
    monkeypatch.setattr(retro, "_facts", real)
    assert len(retro._facts(retro.APPLIED_KIND)) == before
    # A use the run had not copied yet is copied, and only that one.
    retro.note_use("run-a", role="lead", agent="a", prompt="swarm_plan", given=[lid], structured={"learningsApplied": [lid]})
    retro.note_applied("run-a")
    assert len(retro._facts(retro.APPLIED_KIND)) == before + 1


def test_the_retrospective_copies_what_its_run_applied_to_the_learnings_board(monkeypatch, tmp_path, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.retro import retro_record
    lid = _learn(RULE)
    for run in ("run-a", "run-b"):
        retro.note_use(run, role="implementer", agent="a", prompt="swarm_work", given=[lid],
                       structured={"learningsApplied": [lid]})
        assert retro_record(fake_task_input(runId=run, repoKey="/mine", languages=[], host="h",
                                            retro={"structured": {"summary": "s", "learnings": []}})).status == "COMPLETED"
    assert {f["data"]["run"] for f in retro._facts(retro.APPLIED_KIND) if f["data"]["id"] == lid} == {"run-a", "run-b"}


def test_old_workflows_cannot_publish_lessons_even_with_a_configured_checkout(monkeypatch, tmp_path, fake_task_input):
    from swarm.retro import retro_propose
    from gitops.tasks import pr_create
    monkeypatch.setenv("FACTORY_PROMPTS_REPO", str(tmp_path))
    assert retro_propose(fake_task_input(runId="example")).output_data["propose"] == "no"
    queued = fake_task_input(head="learning/Lexample", title="Evaluate learning Lexample")
    assert pr_create(queued).output_data["publicationState"] == "skipped"

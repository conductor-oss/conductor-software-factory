"""Which learnings each agent of a run was given and which it says it applied (common/retrospective.py ``handed``,
``note_use``, ``usage``). In 14 audited runs no agent output cited a learning, so nobody could tell whether one was
used: each learning is now shown with its id, the agent is asked for the ids it applied, and both lists are kept on
the run's board for the retrospective and the console."""
import os

import pytest

import common  # noqa: F401 -- sys.path shim
from conftest import learning_brief
from common import blackboard as bb, git, retrospective as retro


def _iso(monkeypatch, tmp_path):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    monkeypatch.setattr(retro, "host", lambda: "h")
    monkeypatch.setattr(retro, "repo_key", lambda path: "/mine")
    monkeypatch.setattr(retro, "detect_languages", lambda path: [])


def _learn(*texts, roles=None):
    retro.record([{"scope": "process", "text": t, "evidence": "e", **({"roles": roles} if roles else {})}
                  for t in texts], repo="/mine", languages=[], host_name="h", run="r0")
    return {x["text"]: x["id"] for x in retro.everything()}


@pytest.fixture(params=["files", "postgres"])
def run_board(request, monkeypatch, tmp_path):
    """The store a run's board is kept in: files, or a real Postgres (``SWARM_TEST_PG_DSN``, ``make test-pg``)."""
    _iso(monkeypatch, tmp_path)
    if request.param == "files":
        yield None
        return
    dsn = os.environ.get("SWARM_TEST_PG_DSN")
    if not dsn:
        pytest.skip("SWARM_TEST_PG_DSN not set; a run's board in Postgres is not exercised")
    monkeypatch.setattr(bb, "_PG", {})
    store = bb.postgres(dsn)
    store.execute("DELETE FROM swarm_blackboard WHERE cid LIKE 'use-%'")
    yield store
    store.execute("DELETE FROM swarm_blackboard WHERE cid LIKE 'use-%'")


def test_each_learning_an_agent_is_handed_shows_its_id_and_the_step_declares_what_it_handed(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    ids = _learn("state the acceptance command in every brief", "open the item's own tests before its code")
    handed = retro.handouts("/mine", roles=("reviewer",), tasks=[""])[0]["reviewer"]
    assert handed["text"] == learning_brief("/mine", role="reviewer") and "for you as the reviewer" in handed["text"]
    for learning, lid in ids.items():
        assert f"- {lid} " in handed["text"] and learning in handed["text"]
    assert handed["given"]["role"] == "reviewer" and sorted(handed["given"]["ids"]) == sorted(ids.values())
    assert retro.given_by(handed["given"]) == ("reviewer", handed["given"]["ids"])
    # What a step declares is read, never the words of a prompt: none, or a role that is not one, is nothing.
    assert retro.given_by(None) == ("", []) and retro.given_by({"role": "planner", "ids": ["L1a2b3c"]}) == ("", [])
    assert retro.given_by({"role": "reviewer", "ids": []}) == ("", [])


def test_an_agent_given_learnings_is_asked_for_the_ids_it_applied():
    schema = {"type": "object", "properties": {"accepted": {"type": "boolean"}}, "required": ["accepted"]}
    asked = retro.asking_applied(schema)
    assert asked["properties"]["learningsApplied"]["type"] == "array" and "learningsApplied" in asked["required"]
    assert schema["required"] == ["accepted"]  # the caller's schema is left as it was
    assert "learningsApplied" in retro.APPLIED_TEXT


def test_the_runs_board_shows_per_role_the_ids_given_and_the_ids_applied(run_board):
    ids = list(_learn("state the acceptance command in every brief", "open the item's own tests before its code",
                      "run go vet before go test").values())
    retro.note_use("use-run", role="implementer", agent="parser", given=ids[:2], structured={"learningsApplied": [ids[0]]},
                   backend=run_board)
    # An id it was not given, and words that are no id, are ignored; nothing listed is a valid answer.
    retro.note_use("use-run", role="implementer", agent="cli", given=ids[1:], structured={
        "learningsApplied": [ids[2], ids[0], "L000000", "the go one"]}, backend=run_board)
    retro.note_use("use-run", role="reviewer", agent="parser", given=ids, structured={"learningsApplied": []},
                   backend=run_board)
    retro.note_use("use-run", role="lead", agent="architect", given=ids[:1], structured=None, backend=run_board)
    retro.note_use("use-run", role="verifier", agent="v", given=ids[:1], structured={"learningsApplied": "L1"},
                   backend=run_board)
    assert retro.usage("use-run", backend=run_board) == {
        "implementer": {"given": ids, "applied": [ids[0], ids[2]]},
        "reviewer": {"given": ids, "applied": []},
        "lead": {"given": ids[:1], "applied": []},
        "verifier": {"given": ids[:1], "applied": []},
    }
    assert retro.usage("use-nothing", backend=run_board) == {}


def test_the_retrospective_reads_both_lists_in_its_evidence(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    ids = list(_learn("state the acceptance command in every brief", "open the item's own tests before its code").values())
    retro.note_use("use-ev", role="check-author", agent="author:parse", given=ids, structured={"learningsApplied": ids[1:]})
    ev = retro.evidence("use-ev", {"status": "COMPLETED"})
    assert ev["learningsUsed"] == {"check-author": {"given": ids, "applied": ids[1:]}}
    assert "learningsUsed" in retro.prompt_context(ev, languages=[], host_name="h")["evidence"]
    prompt = open(os.path.join(os.path.dirname(__file__), "..", "defaults", "prompts", "retrospective.md")).read()
    assert "learningsUsed" in prompt


def _session(structured, seen):
    async def fake_run(prompt, **kw):
        seen.update(kw, prompt=prompt)
        return {"ok": True, "status": "success", "result": "done", "structured": structured, "session_id": "s",
                "num_turns": 1, "turns": [], "tokens": 1, "cost_usd": 0.01, "denials": [], "denied_writes": [],
                "turn_log": [], "error": None, "model": "m"}
    return fake_run


def test_every_agent_session_handed_learnings_records_what_it_applied(monkeypatch, tmp_path, fake_task_input):
    """The coding agent worker runs every agent, so it records the use for all of them: the lead, the evaluator,
    the check authors, an item's implementer and reviewer, and the verifiers, in every workflow."""
    import coding_agent.tasks as worker
    _iso(monkeypatch, tmp_path)
    ids = list(_learn("state the acceptance command in every brief", "open the item's own tests before its code").values())
    repo = tmp_path / "repo"
    repo.mkdir()
    git.ensure_repo(str(repo))
    seen = {}
    monkeypatch.setattr(worker, "run_coding_agent", _session({"accepted": True, "learningsApplied": ids[:1]}, seen))
    schema = {"type": "object", "properties": {"accepted": {"type": "boolean"}}, "required": ["accepted"]}
    handed = retro.handouts("/mine", roles=("reviewer",), tasks=[""])[0]["reviewer"]
    # The head's words are not what the worker reads: a reworded head records the same.
    task = fake_task_input(worktreePath=str(repo), templateKey="swarm_review_item", modelRole="review",
                           promptContext={"learnings": handed["text"].replace("WHAT EARLIER RUNS LEARNED", "Lessons")},
                           learningsGiven=handed["given"], schema=schema, feedbackRunId="use-agent", feedbackItem="parser")
    task.task_id = "learning-use-1"
    out = worker.coding_agent(task)
    assert out.status == "COMPLETED"
    assert "learningsApplied" in seen["output_schema"]["required"] and retro.APPLIED_TEXT in seen["prompt"]
    assert retro.usage("use-agent") == {"reviewer": {"given": ids, "applied": ids[:1]}}
    assert bb.read_facts("use-agent", kind=retro.USE_KIND)[-1]["data"]["agent"] == "parser"
    # A session handed no learnings is asked nothing and records nothing.
    monkeypatch.setattr(worker, "run_coding_agent", _session({"accepted": True}, seen))
    task = fake_task_input(worktreePath=str(repo), prompt="review", modelRole="review", schema=schema,
                           feedbackRunId="use-none")
    task.task_id = "learning-use-2"
    assert worker.coding_agent(task).status == "COMPLETED"
    assert "learningsApplied" not in seen["output_schema"]["properties"] and retro.usage("use-none") == {}
    # A session with no answer schema cannot be asked which it applied, so its use is not recorded as none applied.
    task = fake_task_input(worktreePath=str(repo), templateKey="swarm_work", modelRole="code",
                           promptContext={"learnings": handed["text"]}, learningsGiven=handed["given"],
                           feedbackRunId="use-unasked")
    task.task_id = "learning-use-3"
    assert worker.coding_agent(task).status == "COMPLETED"
    assert retro.APPLIED_TEXT not in seen["prompt"] and retro.usage("use-unasked") == {}
    # A repository's own prompt for that step may leave the learnings out: its session is neither asked nor recorded.
    os.makedirs(repo / ".conductor")
    (repo / ".conductor" / "swarm_review_item.md").write_text("Review the item. No learnings here.\n")
    monkeypatch.setattr(worker, "run_coding_agent", _session({"accepted": True, "learningsApplied": ids[:1]}, seen))
    task = fake_task_input(worktreePath=str(repo), templateKey="swarm_review_item", modelRole="review", schema=schema,
                           promptContext={"learnings": handed["text"]}, learningsGiven=handed["given"],
                           feedbackRunId="use-override")
    task.task_id = "learning-use-4"
    assert worker.coding_agent(task).status == "COMPLETED"
    assert retro.APPLIED_TEXT not in seen["prompt"] and retro.usage("use-override") == {}


def _agents(value):
    if isinstance(value, dict):
        if value.get("name") == "coding_agent":
            yield value
        for child in value.values():
            yield from _agents(child)
    elif isinstance(value, list):
        for child in value:
            yield from _agents(child)


def test_every_agent_a_workflow_hands_learnings_is_told_which_ones_by_its_step():
    """A step's input is a contract (AGENTS.md): every coding agent whose prompt carries learnings declares them in
    ``learningsGiven``, from the step that picked them, for the role it picked them for."""
    import json
    wf_dir = os.path.join(os.path.dirname(__file__), "..", "workflows")
    found = {}
    for name in sorted(os.listdir(wf_dir)):
        if not name.endswith(".json"):
            continue
        for agent in _agents(json.load(open(os.path.join(wf_dir, name)))):
            inputs = agent.get("inputParameters") or {}
            ctx = inputs.get("promptContext") if isinstance(inputs.get("promptContext"), dict) else {}
            carried = str(ctx.get("memory") or ctx.get("learnings") or "")
            if not carried:
                continue
            given = str(inputs.get("learningsGiven") or "")
            found[f"{name}:{agent['taskReferenceName']}"] = given
            assert given, f"{name}:{agent['taskReferenceName']} carries learnings and declares none"
            if "evaluatorDigest" in carried:
                assert given == "${memory_read.output.evaluatorGiven}", name
            elif "memory_read.output.digest" in carried:
                assert given == "${memory_read.output.leadGiven}", name
    assert found["swarm_item.json:review"] == "${attempt.output.result.prep.reviewLearningsGiven}"
    assert len(found) == 9  # 8 leads and evaluators across five workflows, and the item's reviewer
    # The item's own agent reads its whole context from prep, and declares from it too.
    work = next(a for a in _agents(json.load(open(os.path.join(wf_dir, "swarm_item.json"))))
                if a["taskReferenceName"] == "work")
    assert work["inputParameters"]["learningsGiven"] == "${prep.output.learningsGiven}"

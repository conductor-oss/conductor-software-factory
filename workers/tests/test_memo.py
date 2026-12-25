"""Same inputs, same answer (common/memo.py): the QA plan and a lead's review of a round with no work are taken from
the host-wide store when exactly their inputs are unchanged; the template's Conductor side is deployed; every
sandboxed backend gets the tree's tools."""
import os

import pytest

from common import cloud_run, deploy, git, memo


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_MEMO_DIR", str(tmp_path / "memo"))
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))


def _repo(tmp_path, name="repo"):
    work = str(tmp_path / name)
    git.ensure_ready(work)
    with open(os.path.join(work, "app.py"), "w") as fh:
        fh.write("print(1)\n")
    git.git(work, "add", "-A")
    git.git(work, "commit", "-qm", "code")
    return work


def test_a_value_is_found_only_under_exactly_its_inputs():
    k = memo.key("qa-plan", "tree1", "focus on auth")
    assert memo.get("qa-plan", k) is None
    memo.put("qa-plan", k, {"app": {"start": "npm start"}}, source="run-1")
    assert memo.get("qa-plan", k) == {"app": {"start": "npm start"}}
    assert memo.get("qa-plan", memo.key("qa-plan", "tree1", "focus on billing")) is None
    assert memo.get("lead-review", k) is None  # kinds never share an answer


def test_a_qa_plan_is_reused_on_the_same_code_and_ask_and_never_for_another_focus(tmp_path):
    """The plan was kept in the tree and keyed by the code alone: a branch without the earlier run's plan never found
    it, and a new focus would have been handed the old plan."""
    from swarm import qa as qa_tasks
    work = _repo(tmp_path)
    inputs = {"suites": "functional", "target": "", "maxWidth": "12"}
    assert qa_tasks.reusable_plan(work, request="focus on auth", inputs=inputs) == {}
    memo.put("qa-plan", qa_tasks.plan_key(work, request="focus on auth", inputs=inputs), {"summary": "auth plan"})
    other_clone = _repo(tmp_path, "clone")  # the same code in another tree, with no plan file of its own
    assert qa_tasks.reusable_plan(other_clone, request="focus on auth", inputs=inputs) == {"summary": "auth plan"}
    assert qa_tasks.reusable_plan(work, request="focus on billing", inputs=inputs) == {}
    assert qa_tasks.reusable_plan(work, request="focus on auth", inputs={**inputs, "suites": "load"}) == {}
    with open(os.path.join(work, "app.py"), "w") as fh:
        fh.write("print(2)\n")
    git.git(work, "commit", "-qam", "changed code")
    assert qa_tasks.reusable_plan(work, request="focus on auth", inputs=inputs) == {}


def _review_task(fake_task_input, work, *, reports, checks=None, tier=0):
    import uuid
    task = fake_task_input(worktreePath=work, templateKey="swarm_evaluate", modelTier=tier, schema={"type": "object"},
                           feedbackRunId="run-r", promptContext={"request": "build notes", "spec": "", "permissions": ""},
                           reuse={"kind": "lead-review", "checks": checks or [{"id": "suite", "exitCode": 0}],
                                  "reports": reports})
    task.task_id = uuid.uuid4().hex  # each round's review is its own task (the worker answers a repeated id from cache)
    return task


def test_a_round_with_no_work_on_a_tree_the_lead_already_reviewed_starts_no_session(tmp_path, fake_task_input,
                                                                                   monkeypatch):
    from coding_agent import tasks as ca
    work = _repo(tmp_path)
    sessions = []

    async def session(task):
        sessions.append(task)
        return ca.ok(task, {"structured": {"delivered": True, "items": []}, "filesChanged": [], "session_id": "s1",
                            "cost_usd": 1.25})
    monkeypatch.setattr(ca, "_coding_agent", session)
    first = ca.coding_agent(_review_task(fake_task_input, work, reports=[{"item": "a"}]))
    assert len(sessions) == 1 and first.output_data["cost_usd"] == 1.25
    again = ca.coding_agent(_review_task(fake_task_input, work, reports=[]))
    assert len(sessions) == 1, "a round with no work on the reviewed tree reuses the review"
    assert again.output_data["reused"] == "lead-review" and again.output_data["cost_usd"] == 0.0
    assert again.output_data["structured"] == {"delivered": True, "items": []}
    # Anything that decides the review changes the answer: a check's result, the model's rung, people's feedback.
    ca.coding_agent(_review_task(fake_task_input, work, reports=[], checks=[{"id": "suite", "exitCode": 1}]))
    ca.coding_agent(_review_task(fake_task_input, work, reports=[], tier=1))
    from common import blackboard as bb
    bb.post_fact("run-r", "human:a@b.c", "directive", {"id": "d1", "text": "use the blue theme"})
    ca.coding_agent(_review_task(fake_task_input, work, reports=[]))
    assert len(sessions) == 4


def test_a_review_that_edited_files_is_never_replayed(tmp_path, fake_task_input, monkeypatch):
    from coding_agent import tasks as ca
    work = _repo(tmp_path)
    sessions = []

    async def session(task):
        sessions.append(task)
        with open(os.path.join(work, "app.py"), "a") as fh:  # the review edits a file and the tree changes
            fh.write("# reviewed\n")
        return ca.ok(task, {"structured": {"delivered": False}, "filesChanged": ["app.py"]})
    monkeypatch.setattr(ca, "_coding_agent", session)
    ca.coding_agent(_review_task(fake_task_input, work, reports=[]))
    git.git(work, "checkout", "--", "app.py")  # the next round starts from the same tree
    ca.coding_agent(_review_task(fake_task_input, work, reports=[]))
    assert len(sessions) == 2


def test_the_harness_own_report_does_not_make_a_round_count_as_one_with_work(tmp_path, fake_task_input, monkeypatch):
    """Run 7868639a: a round with no items still carried the harness's test-time report, so its review never reused."""
    from coding_agent import tasks as ca
    work = _repo(tmp_path)
    task = _review_task(fake_task_input, work, reports=[{"item": "harness", "testTime": "no test runs"}])
    assert ca._review_reuse(task)[1] is True


def test_the_template_s_worker_registration_and_conductor_address_reach_the_release(tmp_path):
    """The recipe read the template's health, database and migration but not its worker, and copied its secrets as
    bare names no step read."""
    from common import app_templates as T, deploy_recipes
    work = str(tmp_path / "app")
    os.makedirs(work)
    T.apply(work, T.resolve(work, "webapp-nextjs"), scaffold=True)
    release = deploy_recipes.choose(work)["release"]
    assert release["worker"] == "npm run worker" and release["register"] == "npm run workflows:register"
    assert release["database"] == "postgres" and release["migrate"] == "npm run migrate"
    assert deploy.provided_secrets(release) == ["CONDUCTOR_SERVER_URL"]  # DATABASE_URL is the harness's own
    n = deploy.names({"project": "proj-1", "region": "us-central1"}, "notes")
    asked = deploy.permission_request(n, release, public=False)
    assert "+worker" in asked["target"] and "+secrets:CONDUCTOR_SERVER_URL" in asked["target"]
    assert "worker pool `notes-worker`" in asked["why"] and "always on, about $" in asked["why"]


def test_the_worker_pool_runs_the_command_from_the_release_image_with_its_secrets_and_database():
    calls = []

    def fake(argv):
        calls.append(argv)
        return 0, "{}", ""
    n = deploy.names({"project": "proj-1", "region": "us-central1"}, "notes")
    cloud_run.Cloud(n, runner=fake).deploy_worker_pool(
        "notes-worker", "img@sha256:1", "npm run worker", release=3, commit="abc1234def", run="run12345",
        env={"NODE_ENV": "production"}, secrets={"CONDUCTOR_SERVER_URL": "notes-production-conductor-server-url"},
        sql=True)
    call = calls[0]
    assert call[1:5] == ["run", "worker-pools", "deploy", "notes-worker"]
    assert "--command=npm" in call and "--args=^@@^run@@worker" in call and "--instances=1" in call
    assert "--set-secrets=CONDUCTOR_SERVER_URL=notes-production-conductor-server-url:latest" in call
    assert "--set-cloudsql-instances=proj-1:us-central1:notes-db" in call and "--project=proj-1" in call


def test_an_antigravity_write_session_gets_the_trees_tools(tmp_path, monkeypatch):
    import asyncio
    import common.coding_agent as ca
    from common import antigravity
    seen = {}

    async def fake(prompt, **kw):
        seen.update(kw)
        return {"ok": True, "status": "success", "result": "", "structured": None, "denials": [], "turn_log": []}
    monkeypatch.setattr(antigravity, "run_antigravity_agent", fake)
    work = _repo(tmp_path)
    asyncio.run(ca.run_coding_agent("p", worktree=work, backend="antigravity", tools=["Read", "Write", "Bash"]))
    assert seen["write"] is True and seen["extra_env"]["DOCKER_BY_HARNESS"] == "1"
    assert seen["extra_env"]["CONDUCTOR_PATH_PREPEND"].startswith(os.path.join(os.path.realpath(work), ".cc-cache", "bin"))

def test_a_file_a_check_rewrote_before_the_review_neither_blocks_nor_changes_the_reuse(tmp_path, fake_task_input,
                                                                                     monkeypatch):
    """Runs 7868639a and edfd5cfd: a check's `next build` left next-env.d.ts rewritten, and no review was ever reused."""
    from coding_agent import tasks as ca
    work = _repo(tmp_path)
    sessions = []

    async def session(task):
        sessions.append(task)
        return ca.ok(task, {"structured": {"delivered": True, "items": []}, "filesChanged": []})
    monkeypatch.setattr(ca, "_coding_agent", session)
    with open(os.path.join(work, "app.py"), "w") as fh:  # what a check's tool left uncommitted
        fh.write("print(1)  # rewritten by a build\n")
    ca.coding_agent(_review_task(fake_task_input, work, reports=[{"item": "a"}]))
    git.git(work, "checkout", "--", "app.py")  # the next run starts clean, on the same commit
    again = ca.coding_agent(_review_task(fake_task_input, work, reports=[]))
    assert len(sessions) == 1 and again.output_data["reused"] == "lead-review"



def test_a_review_that_only_put_back_what_a_check_rewrote_is_recorded(tmp_path, fake_task_input, monkeypatch):
    """Run c004cdbf: the lead restored next-env.d.ts after a check's `next build` and its review was never kept."""
    from coding_agent import tasks as ca
    work = _repo(tmp_path)
    sessions = []

    async def session(task):
        sessions.append(task)
        git.git(work, "checkout", "--", "app.py")  # the lead puts the committed file back
        return ca.ok(task, {"structured": {"delivered": True, "items": []}, "filesChanged": ["app.py"]})
    monkeypatch.setattr(ca, "_coding_agent", session)
    with open(os.path.join(work, "app.py"), "w") as fh:
        fh.write("print(1)  # rewritten by a build\n")
    ca.coding_agent(_review_task(fake_task_input, work, reports=[]))
    again = ca.coding_agent(_review_task(fake_task_input, work, reports=[]))
    assert len(sessions) == 1 and again.output_data["reused"] == "lead-review"


def test_a_red_check_requires_a_fresh_review_even_when_the_tree_is_unchanged(tmp_path, fake_task_input):
    from coding_agent import tasks as ca
    task = _review_task(fake_task_input, _repo(tmp_path), reports=[], checks=[{"id": "api", "exitCode": 1}])
    assert not ca._review_reuse(task)[1]

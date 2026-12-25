"""A learning agents applied in two or more runs is proposed as a change to the role prompts that carried it, once,
as a pull request a person reviews (common/retrospective.py ``note_applied``, ``proven``; common/prompt_proposal.py).
A learning in a run's prompt did not stop a mistake recurring; one that keeps proving itself belongs in the prompt."""
import json
import os

import pytest

import common  # noqa: F401 -- sys.path shim
from common import blackboard as bb, git, prompt_proposal, retrospective as retro

WF = os.path.join(os.path.dirname(__file__), "..", "workflows")
REAL_OPEN_PROPOSAL = prompt_proposal.open_proposal


@pytest.fixture(autouse=True)
def no_open_proposal(monkeypatch):
    """No learning's pull request is open, unless a test says one is: the factories here are local bare repositories
    that `gh` cannot list, and no test reaches GitHub."""
    monkeypatch.setattr(prompt_proposal, "open_proposal", lambda factory: ("", ""))
RULE = "When a check guards a numeric threshold, give it inputs one just below and one at the threshold."
OTHER = "Open the item's own tests before its code, because the tests say what the item promised."


@pytest.fixture(params=["files", "postgres"])
def boards(request, monkeypatch, tmp_path):
    """The learnings board on files, or in a real Postgres (``SWARM_TEST_PG_DSN``, ``make test-pg``)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    if request.param == "postgres":
        dsn = os.environ.get("SWARM_TEST_PG_DSN")
        if not dsn:
            pytest.skip("SWARM_TEST_PG_DSN not set; proposals with the learnings in Postgres are not exercised")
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


def test_a_learning_applied_in_two_runs_is_proven_once_and_a_third_run_proposes_nothing(boards):
    lid = _learn(RULE, roles=["check-author", "lead"])
    _ran("run-a", lid)
    _ran("run-a", lid, role="lead", prompt="swarm_plan")  # applied twice in one run: still one run
    assert retro.proven() == []
    _ran("run-b", lid)
    proven = retro.proven()
    assert [p["id"] for p in proven] == [lid] and proven[0]["runs"] == ["run-a", "run-b"]
    assert proven[0]["prompts"] == ["swarm_author_check", "swarm_plan"]
    retro.mark_proposed(proven[0], run="run-b", branch=f"learning/{lid}")
    _ran("run-c", lid)
    assert retro.proven() == []
    # The run that proposed it is answered the same again (a retried step opens the pull request it pushed).
    assert retro.proposed_by("run-b")["id"] == lid and retro.proposed_by("run-c") is None


def test_a_learning_given_but_not_applied_or_applied_in_one_run_is_never_proposed(boards):
    lid = _learn(OTHER)
    _ran("run-a", lid)
    _ran("run-b", lid, applied=False)
    _ran("run-b", lid, applied=False)
    assert retro.proven() == []
    retro.note_applied("run-a")  # a retried retrospective copies nothing twice
    assert retro.proven() == []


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
    assert len(retro._facts(retro.APPLIED_KIND)) == before and [p["runs"] for p in retro.proven()] == [["run-a", "run-b"]]
    # A use the run had not copied yet is copied, and only that one.
    retro.note_use("run-a", role="lead", agent="a", prompt="swarm_plan", given=[lid], structured={"learningsApplied": [lid]})
    retro.note_applied("run-a")
    assert len(retro._facts(retro.APPLIED_KIND)) == before + 1
    assert retro.proven()[0]["prompts"] == ["swarm_author_check", "swarm_plan"]


def test_only_the_prompts_of_the_roles_the_learning_names_are_changed():
    learning = {"id": "L1a2b3c", "roles": ["reviewer"], "uses": [
        {"role": "reviewer", "prompt": "swarm_review_item"}, {"role": "implementer", "prompt": "swarm_work"},
        {"role": "reviewer", "prompt": "qa_challenge"}, {"role": "reviewer", "prompt": "no_such_prompt"}]}
    assert prompt_proposal.targets(learning) == ["qa_challenge", "swarm_review_item"]
    # A learning that names no roles is for every role: the prompts of the agents that applied it.
    assert prompt_proposal.targets({**learning, "roles": []}) == ["qa_challenge", "swarm_review_item", "swarm_work"]


def test_a_rule_is_added_once_under_one_heading_at_the_end_of_a_prompt():
    once = prompt_proposal.with_rule("You review one item.\n\n{{learnings}}\n", RULE)
    assert once.endswith(f"{prompt_proposal.HEAD}\n- {RULE}\n") and once.startswith("You review one item.")
    twice = prompt_proposal.with_rule(once, OTHER)
    assert twice.count(prompt_proposal.HEAD) == 1 and twice.endswith(f"- {RULE}\n- {OTHER}\n")
    assert prompt_proposal.with_rule(twice, RULE) == twice


def _factory(tmp_path):
    """A checkout of the factory with a remote, its prompts as the real ones are laid out."""
    origin = tmp_path / "origin.git"
    git.git(str(tmp_path), "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "factory"
    git.git(str(tmp_path), "clone", str(origin), str(work))
    prompts = work / "workers" / "defaults" / "prompts"
    prompts.mkdir(parents=True)
    for key in ("swarm_review_item", "swarm_work", "swarm_author_check"):
        (prompts / f"{key}.md").write_text(f"You are the {key} agent.\n\n{{{{learnings}}}}\n")
    git.git(str(work), "add", "-A")
    git.git(str(work), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "prompts")
    git.git(str(work), "push", "-q", "origin", "HEAD:main")
    return str(work), str(origin)


def test_the_proposal_is_a_branch_changing_only_the_named_role_prompts_and_never_the_default_branch(tmp_path):
    work, origin = _factory(tmp_path)
    main_before = git.git(origin, "rev-parse", "main").stdout.strip()
    learning = {"id": "L1a2b3c", "text": RULE, "roles": ["reviewer"], "runs": ["0123456789", "abcdef0123"],
                "uses": [{"role": "reviewer", "prompt": "swarm_review_item"}, {"role": "implementer", "prompt": "swarm_work"}]}
    out = prompt_proposal.propose(learning, factory=work)
    assert out["branch"] == "learning/L1a2b3c" and out["base"] == "main" and out["files"] == [
        "workers/defaults/prompts/swarm_review_item.md"]
    assert git.git(origin, "rev-parse", "main").stdout.strip() == main_before
    changed = git.git(origin, "diff", "--name-only", "main", "learning/L1a2b3c").stdout.split()
    assert changed == ["workers/defaults/prompts/swarm_review_item.md"]
    assert RULE in git.git(origin, "show", "learning/L1a2b3c:workers/defaults/prompts/swarm_review_item.md").stdout
    assert "L1a2b3c" in out["summary"] and "01234567" not in out["summary"] and "abcdef01" not in out["summary"]
    assert len(out["summary"]) <= 500 and out["title"].endswith("swarm_review_item prompt")
    two = prompt_proposal.describe(learning, ["a/swarm_plan.md", "a/swarm_work.md"])[0]
    assert two.endswith("swarm_plan, swarm_work prompts")
    # The live checkout the workers run from is left as it was.
    assert git.git(work, "status", "--porcelain").stdout.strip() == ""
    assert RULE not in open(os.path.join(work, "workers/defaults/prompts/swarm_review_item.md")).read()
    # Proposed again (a retried step): the branch already there is the proposal.
    assert prompt_proposal.propose(learning, factory=work)["branch"] == "learning/L1a2b3c"


def test_the_retrospective_proposes_a_proven_learning_through_pr_create(monkeypatch, tmp_path, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work, origin = _factory(tmp_path)
    monkeypatch.setenv(prompt_proposal.REPO_ENV, work)
    from swarm.retro import retro_propose
    lid = _learn(RULE, roles=["check-author"])
    assert retro_propose(fake_task_input(runId="run-a")).output_data["propose"] == "no"
    _ran("run-a", lid)
    _ran("run-b", lid)
    out = retro_propose(fake_task_input(runId="run-b")).output_data
    assert out["propose"] == "yes" and out["learning"] == lid and out["head"] == f"learning/{lid}"
    assert out["repoPath"] == work and out["draft"] is True and out["base"] == "main"
    # pr_create failed (it is optional): no pull request, so nothing is marked, and the next retrospective proposes it
    # again from the branch already on the origin (2026-12-08 review: marked at the push, it was never proposed again).
    from swarm.retro import retro_proposed
    assert retro_proposed(fake_task_input(runId="run-b", proposal=out["proposal"], head=out["head"], url=None)).output_data[
        "marked"] is False
    assert [p["id"] for p in retro.proven()] == [lid]
    again = retro_propose(fake_task_input(runId="run-c")).output_data
    assert again["learning"] == lid and again["head"] == out["head"]
    # The pull request opened: marked, once, from the learning retro_propose handed over, not a second read of every
    # proven learning (2026-12-08 review).
    url = "https://github.com/o/f/pull/7"
    with monkeypatch.context() as m:
        m.setattr(retro, "proven", lambda **_: pytest.fail("read every proven learning again"))
        done = retro_proposed(fake_task_input(runId="run-c", proposal=again["proposal"], head=again["head"], url=url))
        retried = retro_proposed(fake_task_input(runId="run-c", proposal=again["proposal"], head=again["head"], url=url))
    assert done.output_data["marked"] is True and retro.proven() == []
    assert retried.output_data["marked"] is True and len(retro._facts(retro.PROPOSED_KIND)) == 1  # its retry
    assert retro_propose(fake_task_input(runId="run-c")).output_data["learning"] == lid  # the same answer, retried
    assert retro_propose(fake_task_input(runId="run-d")).output_data["propose"] == "no"
    # Turned off, nothing is proposed.
    monkeypatch.setenv(prompt_proposal.REPO_ENV, "off")
    assert retro_propose(fake_task_input(runId="run-b")).output_data["propose"] == "no"
    wf = json.load(open(os.path.join(WF, "run_retrospective.json")))
    text = json.dumps(wf)
    assert '"retro_propose"' in text and '"pr_create"' in text and "${propose.output.head}" in text
    assert '"retro_proposed"' in text and "${proposal_pr.output.url}" in text
    assert wf["outputParameters"]["proposal"] == "${proposal_pr.output.url}"


def test_a_learning_is_proposed_only_when_no_learnings_pull_request_is_open(monkeypatch, tmp_path, fake_task_input):
    """Each proposal opened a pull request of its own, nobody reviewed them, and on 2026-12-18 thirteen were open: three
    one rule in other words, one a rule main already had, all appending to the same prompts (#28, #31, #38)."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work, origin = _factory(tmp_path)
    monkeypatch.setenv(prompt_proposal.REPO_ENV, work)
    from swarm.retro import retro_propose, retro_proposed
    lid = _learn(RULE, roles=["check-author"])
    _ran("run-a", lid)
    _ran("run-b", lid)
    open_pr = "https://github.com/o/f/pull/46"
    monkeypatch.setattr(prompt_proposal, "open_proposal", lambda factory: (open_pr, ""))
    out = retro_propose(fake_task_input(runId="run-b")).output_data
    assert out["propose"] == "no" and open_pr in out["reason"]
    assert git.git(origin, "branch", "--list", f"learning/{lid}").stdout.strip() == ""      # nothing pushed
    assert [p["id"] for p in retro.proven()] == [lid]                                         # it waits, still proven
    # gh cannot tell: nothing is proposed, and the reason says why.
    monkeypatch.setattr(prompt_proposal, "open_proposal", lambda factory: ("", "gh could not list: no auth"))
    assert retro_propose(fake_task_input(runId="run-b")).output_data["reason"] == "gh could not list: no auth"
    # Closed: proposed. Its own pull request is then the open one, and a retry of its step still answers the same.
    monkeypatch.setattr(prompt_proposal, "open_proposal", lambda factory: ("", ""))
    made = retro_propose(fake_task_input(runId="run-b")).output_data
    assert made["learning"] == lid
    retro_proposed(fake_task_input(runId="run-b", proposal=made["proposal"], head=made["head"], url=open_pr))
    monkeypatch.setattr(prompt_proposal, "open_proposal", lambda factory: (open_pr, ""))
    assert retro_propose(fake_task_input(runId="run-b")).output_data["learning"] == lid


def test_the_open_learning_pull_request_is_read_from_github(monkeypatch):
    from common import exec as ex
    answers = {}
    monkeypatch.setattr(ex, "run", lambda argv, cwd=None, check=True, **_: answers["now"])
    answers["now"] = ex.RunResult(json.dumps([{"headRefName": "fix/x", "url": "u1"},
                                             {"headRefName": "learning/L1", "url": "u2"}]), "", 0)
    assert REAL_OPEN_PROPOSAL("/f") == ("u2", "")
    answers["now"] = ex.RunResult(json.dumps([{"headRefName": "csf-stalled-runs", "url": "u1"}]), "", 0)
    assert REAL_OPEN_PROPOSAL("/f") == ("", "")              # a person's pull request is not a learning's
    answers["now"] = ex.RunResult("", "not logged in", 1)
    assert REAL_OPEN_PROPOSAL("/f") == ("", "gh could not list the factory's pull requests: not logged in")


def test_the_retrospective_copies_what_its_run_applied_to_the_learnings_board(monkeypatch, tmp_path, fake_task_input):
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    from swarm.retro import retro_record
    lid = _learn(RULE)
    for run in ("run-a", "run-b"):
        retro.note_use(run, role="implementer", agent="a", prompt="swarm_work", given=[lid],
                       structured={"learningsApplied": [lid]})
        assert retro_record(fake_task_input(runId=run, repoKey="/mine", languages=[], host="h",
                                            retro={"structured": {"summary": "s", "learnings": []}})).status == "COMPLETED"
    assert [p["id"] for p in retro.proven()] == [lid]


def test_the_prompts_are_found_in_the_tree_that_is_edited_not_the_workers_checkout(tmp_path):
    """The workers may run from a branch whose prompts the default branch lacks, or lack one it has: the targets are
    read from the worktree of the default branch that is edited, so neither raises nor is missed."""
    work, origin = _factory(tmp_path)
    git.git(work, "checkout", "-q", "-b", "feature")
    prompts = os.path.join(work, "workers", "defaults", "prompts")
    os.remove(os.path.join(prompts, "swarm_review_item.md"))
    open(os.path.join(prompts, "swarm_plan.md"), "w").write("You plan.\n")
    git.git(work, "add", "-A")
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "feature prompts")
    learning = {"id": "L2b3c4d", "text": RULE, "roles": [], "runs": ["r1", "r2"],
                "uses": [{"role": "lead", "prompt": "swarm_plan"}, {"role": "reviewer", "prompt": "swarm_review_item"}]}
    out = prompt_proposal.propose(learning, factory=work)
    assert out["files"] == ["workers/defaults/prompts/swarm_review_item.md"]
    only_on_feature = {**learning, "id": "L3c4d5e", "uses": [{"role": "lead", "prompt": "swarm_plan"}]}
    assert prompt_proposal.propose(only_on_feature, factory=work) == {"skip": prompt_proposal.NO_PROMPT}
    assert git.git(origin, "branch", "--list", "learning/L3c4d5e").stdout.strip() == ""


def test_a_learning_that_cannot_be_proposed_never_holds_up_the_next(boards, monkeypatch, tmp_path, fake_task_input):
    """One whose prompts already say it is marked proposed; one whose prompt is not on the default branch is passed
    over and stays proven; the next proven learning is proposed in the same step."""
    work, origin = _factory(tmp_path)
    monkeypatch.setenv(prompt_proposal.REPO_ENV, work)
    from swarm.retro import retro_propose, retro_proposed
    carried, missing, fresh = (_learn(RULE, roles=["implementer"]), _learn(OTHER, roles=["lead"]),
                               _learn("When a check names a port, read it from the environment, never a constant."))
    path = os.path.join(work, "workers", "defaults", "prompts", "swarm_work.md")
    open(path, "w").write(prompt_proposal.with_rule(open(path).read(), RULE))
    git.git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "already says it")
    git.git(work, "push", "-q", "origin", "HEAD:main")
    for run in ("run-a", "run-b", "run-c"):  # the two stuck ones top the list: applied in more runs
        _ran(run, carried, role="implementer", prompt="swarm_work")
        _ran(run, missing, role="lead", prompt="swarm_plan")
    for run in ("run-a", "run-b"):
        _ran(run, fresh, role="reviewer", prompt="swarm_review_item")
    assert [p["id"] for p in retro.proven()][2:] == [fresh]
    out = retro_propose(fake_task_input(runId="run-c")).output_data
    assert out["propose"] == "yes" and out["learning"] == fresh
    assert out["passed"] == [f"{carried}: carried", f"{missing}: no prompt"]
    retro_proposed(fake_task_input(runId="run-c", proposal=out["proposal"], head=out["head"], url="https://github.com/o/f/pull/7"))
    assert [p["id"] for p in retro.proven()] == [missing]  # still proven, for when its prompt reaches main
    out = retro_propose(fake_task_input(runId="run-d")).output_data
    assert out["propose"] == "no" and out["passed"] == [f"{missing}: no prompt"]
    assert retro_propose(fake_task_input(runId="run-c")).output_data["learning"] == fresh  # its retry, the same


def test_two_retrospectives_proposing_at_once_open_one_pull_request(boards, monkeypatch, tmp_path, fake_task_input):
    """Both read the proven list before either marked it: the second finds the first's branch and answers with it, so
    pr_create reuses the one pull request; the learning stays proposed."""
    work, origin = _factory(tmp_path)
    monkeypatch.setenv(prompt_proposal.REPO_ENV, work)
    from swarm import retro as sr
    lid = _learn(RULE, roles=["check-author"])
    _ran("run-a", lid)
    _ran("run-b", lid)
    stale = retro.proven()
    first = sr.retro_propose(fake_task_input(runId="run-a")).output_data
    with monkeypatch.context() as m:
        m.setattr(retro, "proven", lambda **_: stale)
        second = sr.retro_propose(fake_task_input(runId="run-b")).output_data
    url = "https://github.com/o/f/pull/7"
    sr.retro_proposed(fake_task_input(runId="run-a", proposal=first["proposal"], head=first["head"], url=url))
    # The second's pr_create found the same pull request: it is not marked a second time, by another run
    # (2026-12-08 review).
    again = sr.retro_proposed(fake_task_input(runId="run-b", proposal=second["proposal"], head=second["head"], url=url))
    assert again.output_data["marked"] is True and retro.proven() == []
    assert [f["data"]["run"] for f in retro._facts(retro.PROPOSED_KIND)] == ["run-a"]
    # The pull request is open but the hand-off did not arrive: it says so, not that there is no pull request.
    lost = sr.retro_proposed(fake_task_input(runId="run-b", proposal=None, head=second["head"], url=url)).output_data
    assert lost["marked"] is False and "proposal did not arrive" in lost["reason"]
    assert first["head"] == second["head"] == f"learning/{lid}" and first["files"] == second["files"]
    assert git.git(origin, "rev-list", "--count", f"main..learning/{lid}").stdout.strip() == "1"


def test_a_learning_no_agent_of_its_roles_applied_is_passed_over_without_git_and_one_fetch_serves_the_step(
        monkeypatch, tmp_path, fake_task_input):
    """Tagged for the lead and applied only by implementers, or applied through no prompt: there is nothing to change,
    which is known before any git command; it stays proven, for a run in which an agent of its roles applies it."""
    monkeypatch.setenv("SWARM_BLACKBOARD_DIR", str(tmp_path / "board"))
    work, origin = _factory(tmp_path)
    monkeypatch.setenv(prompt_proposal.REPO_ENV, work)
    from swarm.retro import retro_propose
    for_lead = _learn(OTHER, roles=["lead"])
    no_prompt = _learn("When a check reads a port, take it from the environment, never from a constant.")
    fresh = _learn(RULE, roles=["check-author"])
    for run in ("run-a", "run-b", "run-c"):
        _ran(run, for_lead, role="implementer", prompt="swarm_work")
        _ran(run, no_prompt, role="implementer", prompt="")
    for run in ("run-a", "run-b"):
        _ran(run, fresh)
    assert prompt_proposal.keys(next(p for p in retro.proven() if p["id"] == for_lead)) == []
    calls = []
    real = git.git
    monkeypatch.setattr(git, "git", lambda repo, *args, **kw: calls.append(args[0]) or real(repo, *args, **kw))
    out = retro_propose(fake_task_input(runId="run-c")).output_data
    assert out["propose"] == "yes" and out["learning"] == fresh
    assert sorted(out["passed"]) == sorted([f"{for_lead}: {prompt_proposal.NO_USE}", f"{no_prompt}: {prompt_proposal.NO_USE}"])
    assert calls.count("fetch") == 1
    from swarm.retro import retro_proposed
    retro_proposed(fake_task_input(runId="run-c", proposal=out["proposal"], head=out["head"], url="https://github.com/o/f/pull/7"))
    calls.clear()
    out = retro_propose(fake_task_input(runId="run-d")).output_data
    assert out["propose"] == "no" and calls == []  # the two left need no git at all
    assert {p["id"] for p in retro.proven()} == {for_lead, no_prompt}  # not marked: a later run can add the use


def test_a_repository_convention_cited_in_two_runs_stays_scoped_to_that_repository(boards):
    retro.record([{"scope": "repo", "text": OTHER, "evidence": "Specific to this codebase"}],
                 repo="/mine", languages=[], host_name="h", run="r0")
    lid = retro.learning_id(OTHER)
    _ran("run-a", lid)
    _ran("run-b", lid)
    assert retro.proven() == []
    assert any(x["id"] == lid for x in retro.everything())

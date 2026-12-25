"""Shared scaffolding for coding-harness worker unit tests.

Mirrors ``security-harness/tests/conftest.py``: puts ``workers/`` on ``sys.path`` so
worker modules import bare (``from common import ...``, ``import gitops``,
``import coding_agent``) with no per-test path hacks.

Contract (see CONTEXT.md): pure-logic unit tests — no live Conductor server, no
network, no real LLM, no ``gh``. The only real subprocess allowed is ``git`` against
throwaway repos created under ``tmp_path``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
import sys

import pytest


@pytest.fixture(autouse=True)
def _offline_factory(monkeypatch, tmp_path):
    monkeypatch.setenv('FACTORY_STORAGE', 'files')
    monkeypatch.setenv('FACTORY_USAGE_DIR', str(tmp_path/'usage'))
    monkeypatch.setenv('SWARM_BLACKBOARD_DIR', str(tmp_path/'board'))
    monkeypatch.delenv('SWARM_BLACKBOARD_PG_DSN', raising=False)
    monkeypatch.delenv('SWARM_BLACKBOARD_S3_BUCKET', raising=False)
    # No test reaches the model API through the harness's own calls (the judgement before planning, a completion):
    # a test that needs one passes its own client.
    from common import plan_effort
    monkeypatch.setattr(plan_effort, 'before_planning', lambda *a, **k: {})

# --- import path setup (mirror security-harness/tests/conftest.py) ----------
# conftest lives at coding-harness/workers/tests/ ; parents[1] is coding-harness/workers/.
WORKERS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKERS))

REPO = WORKERS.parent  # coding-harness/
FIXTURES = Path(__file__).resolve().parent / "fixtures"


# --- git helper -------------------------------------------------------------

def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """Run a real ``git`` command in ``repo``, failing loudly on error."""
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def tmp_git_repo(tmp_path: Path) -> Path:
    """A throwaway git repo with a single seed commit, for gitops tests.

    Real ``git``, no network. Local identity is configured and commit signing is
    disabled so the repo is usable regardless of the developer's global git config.
    Returns the repo path (``<repo>/.git`` exists).
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    # -c init.defaultBranch=main keeps the seed branch deterministic across git versions.
    _git(repo, "-c", "init.defaultBranch=main", "init")
    _git(repo, "config", "user.name", "Conductor Test")
    _git(repo, "config", "user.email", "test@conductor.local")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "README.md").write_text("# tmp git repo\n\nSeed content for gitops tests.\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "seed commit")
    return repo


@pytest.fixture
def fake_task_input():
    """Factory building the ``Task`` object a Conductor ``@worker_task`` receives.

    Worker task functions take a single ``task`` argument and read ``task.input_data``;
    on success/failure they call ``task.to_task_result(...)`` (see common/results.py),
    which needs the id fields set. This returns a real conductor ``Task`` with those
    fields populated, so task functions can be invoked directly in a test::

        def test_commit(fake_task_input, tmp_git_repo):
            task = fake_task_input(repoPath=str(tmp_git_repo), message="wip")
            result = commit(task)            # returns a real TaskResult
            assert result.output_data["commit"]

    Pass the input either as a dict, as keyword args, or both (kwargs win).
    """
    from conductor.client.http.models.task import Task

    def _make(input_data: dict | None = None, **kwargs) -> Task:
        data = dict(input_data or {})
        data.update(kwargs)
        return Task(
            input_data=data,
            task_id="test-task-id",
            workflow_instance_id="test-wf-id",
            worker_id="test-worker",
            task_def_name="test_task",
        )

    return _make


@pytest.fixture
def load_fixture():
    """Return a loader for the seed payloads under ``tests/fixtures/``.

    ``load_fixture("gh_pr_view.json")`` parses and returns JSON; any other suffix
    returns the raw file text.
    """
    def _load(name: str):
        path = FIXTURES / name
        text = path.read_text()
        return json.loads(text) if path.suffix == ".json" else text

    return _load


@pytest.fixture(autouse=True)
def _test_actor_registry(tmp_path_factory, monkeypatch):
    """Every test sees a known actor registry (closure plan WP7) and never the operator's real one:
    ``human:ops@example.com`` is the registered human, bearer token ``test-token``."""
    path = tmp_path_factory.mktemp("actors") / "actors.json"
    path.write_text(json.dumps({"tokens": {"test-token": {"name": "Ops", "email": "ops@example.com",
                                                          "authority": "human"}}}))
    monkeypatch.setenv("SWARM_ACTORS_FILE", str(path))


@pytest.fixture(autouse=True)
def _own_qa_snapshots(tmp_path_factory, monkeypatch):
    """Every test keeps prepared QA snapshots in a folder of its own, never in the operator's cache."""
    from swarm import qa as qa_tasks
    monkeypatch.setattr(qa_tasks, "SNAPSHOTS", str(tmp_path_factory.mktemp("qa-snapshots")))


@pytest.fixture(autouse=True)
def _no_conductor_server(monkeypatch):
    """No test talks to a Conductor server. A run's first step catches up on missed retrospectives through
    ``conductor_config.api``; with the operator's server up, every `make test` started a `run_retrospective` for
    each of their recent runs (19 for one run in a day, each answered "already done"). A test that needs an
    answer from the server puts its own function there."""
    from common import conductor_config

    def refused(method, path, body=None, **_):
        raise RuntimeError(f"a test reached for the Conductor server: {method} {path}")
    monkeypatch.setattr(conductor_config, "api", refused)


@pytest.fixture(autouse=True)
def _no_learnings_database(monkeypatch, tmp_path):
    """No test reads or writes the operator's learnings database, whatever the shell exports."""
    monkeypatch.delenv("SWARM_LEARNINGS_PG_DSN", raising=False)
    monkeypatch.delenv("SWARM_BLACKBOARD_PG_DSN", raising=False)  # nor its run board
    monkeypatch.setenv("SWARM_TITLES", "off")  # no model call from a test: titles are made by console/titles.py
    # Worker domains: a test sees the defaults (domains on, no shared queue) and one fixed worker name, never
    # whatever this machine is called or the operator's own settings.
    for var in ("WORKER_DOMAINS", "WORKER_DRAIN_SHARED"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("WORKER_DOMAIN", "test-worker")
    # Measurements shared by tree (swarm/tasks.py _measured_tree) go to each test's own folder, never the operator's
    # and never another test's: two tests that build the same files have the same tree.
    monkeypatch.setenv("SWARM_MEASUREMENTS_DIR", str(tmp_path / "measurements"))


@pytest.fixture(autouse=True)
def _no_host_skills(tmp_path_factory, monkeypatch):
    """Every test sees no installed skills and copies none into the operator's cache; a test that is
    about skills points ``skills.USER_ROOTS`` at its own folders."""
    from common import skills
    monkeypatch.setattr(skills, "USER_ROOTS", ())
    installed = str(tmp_path_factory.mktemp("skills-installed"))
    monkeypatch.setattr(skills, "installed_home", lambda: installed)  # never the operator's installed skills
    monkeypatch.setenv("CONDUCTOR_SKILLS_HOME", str(tmp_path_factory.mktemp("skills-home")))
    monkeypatch.delenv("CONDUCTOR_SKILL_DIRS", raising=False)
    monkeypatch.delenv("CONDUCTOR_SKILLS", raising=False)
    for role in skills.ROLES:
        monkeypatch.delenv(f"CONDUCTOR_SKILLS_{role.upper()}", raising=False)
    # Never the operator's Claude Code plugins: a test about them gives its own folder.
    nowhere = str(tmp_path_factory.mktemp("claude-home"))
    monkeypatch.setattr(skills, "claude_home", lambda: nowhere)


def measure_fork(m, workdir: str, measurement: str, tasks: list[dict], inputs: dict, ran: list | None = None) -> dict:
    """A dynamic fork of the ``measure`` workflow run as Conductor runs it, returning what its JOIN gathers: each
    ``check_run`` task's output under its reference, and each chain (a SUB_WORKFLOW: a build tool's lane, the checks
    that run alone) run one task after another, its output each task's output by reference (``chain``'s
    ``outputParameters``). ``ran`` collects the check_run references in the order they ran."""
    import re as _re
    joined = {}
    for t in tasks:
        ref = t["taskReferenceName"]
        if t["type"] == "SUB_WORKFLOW":
            wf, env, outs = t["subWorkflowParam"]["workflowDefinition"], inputs[ref], {}
            for step in wf["tasks"]:
                assert step["name"] == "check_run" and step["type"] == "SIMPLE"
                args = {}
                for k, v in step["inputParameters"].items():
                    e, key = _re.fullmatch(r"\$\{workflow\.input\.(e\d+)\.(\w+)\}", v).groups()
                    args[k] = env[e][key]
                outs[step["taskReferenceName"]] = {"results": m.run_group(workdir, measurement, args["group"])}
                if ran is not None:
                    ran.append(step["taskReferenceName"])
            joined[ref] = {name: outs[expr[2:-len(".output}")]] for name, expr in wf["outputParameters"].items()}
        else:
            assert t["name"] == "check_run"
            joined[ref] = {"results": m.run_group(workdir, measurement, inputs[ref]["group"])}
            if ran is not None:
                ran.append(ref)
    return joined


@pytest.fixture
def run_measure():
    """A round's measurement through the ``measure`` workflow's own steps (swarm/measure.py, workflows/measure.json),
    each forked group and each chain run as its tasks would run it: the first fork, the checks that run alone after it
    (measure_alone and its chain), the settle, the held checks, the ones of those that run alone, the finish.
    ``run_measure(workdir, label=..., previous=...)`` returns the workflow's output."""
    import itertools
    from swarm import measure as m
    ids = itertools.count(1)

    def run(workdir, run="test-wf-id", **inputs):
        me = f"measurement-{next(ids)}"
        prep = m.prepare({"workdir": workdir, **inputs}, run=run, measurement=me)
        m.build(workdir, me)
        first = measure_fork(m, workdir, me, prep["firstTasks"], prep["firstInputs"])
        alone_first = m.alone_step(workdir, me, "first", first)
        settled = m.settle(workdir, me, first,
                           alone=measure_fork(m, workdir, me, alone_first["aloneTasks"], alone_first["aloneInputs"]))
        held = measure_fork(m, workdir, me, settled["laterTasks"], settled["laterInputs"])
        alone_later = m.alone_step(workdir, me, "later", held)
        return m.finish(workdir, me, held,
                        alone=measure_fork(m, workdir, me, alone_later["aloneTasks"], alone_later["aloneInputs"]))
    return run


@pytest.fixture
def round_graph():
    """A dispatched round read back from its compiled graph (swarm/tasks.py ``_compile_round``, ``round_workflow``):
    ``round_graph(out, built=True)`` returns ``(before, inputs)``.

    ``before`` maps each SUB_WORKFLOW task of the graph (an item's ``item_<id>_r<n>``, and ``build_<id>_r<n>`` for an
    item something waits on) to the set of those tasks that must have finished before it starts, derived from the
    workflow's structure alone: a task in a sequence starts after what precedes it; each branch of a FORK_JOIN starts
    after what precedes the fork, and the fork's JOIN waits for every branch (nested forks included); a ``when_*``
    SWITCH takes its "true" case when ``built`` (the item's first build finished: its dependents go at once) and its
    default case otherwise, whose JOIN waits for the item's own loop. ``inputs`` is each task's input with every
    ``${workflow.input.ctx.<k>}`` and ``${workflow.input.e<n>.<k>}`` resolved from the graph's workflow input; other
    expressions (the build's output an item is given) are left as written."""
    import re as _re

    def read(out: dict, built: bool = True) -> tuple[dict[str, set[str]], dict[str, dict]]:
        if not out.get("dynamicTasks"):
            return {}, {}
        (task,) = out["dynamicTasks"]
        wf = task["subWorkflowParam"]["workflowDefinition"]
        env = out["dynamicTasksInput"][task["taskReferenceName"]]
        before: dict[str, set[str]] = {}
        inputs: dict[str, dict] = {}
        finished: dict[str, frozenset] = {}   # task ref -> what is finished once it is (itself included)

        def resolve(v):
            m = _re.fullmatch(r"\$\{workflow\.input\.(ctx|e\d+)\.(\w+)\}", v) if isinstance(v, str) else None
            return env[m.group(1)][m.group(2)] if m else v

        def run(seq: list[dict], done: frozenset) -> frozenset:
            skip = None
            for n, t in enumerate(seq):
                if n == skip:   # the JOIN of the fork just read
                    continue
                ref = t["taskReferenceName"]
                if t["type"] == "SUB_WORKFLOW":
                    inputs[ref] = {k: resolve(v) for k, v in t["inputParameters"].items()}
                    before[ref] = set(done)
                    done = done | {ref}
                elif t["type"] == "FORK_JOIN":
                    join = seq[n + 1]
                    assert join["type"] == "JOIN" and join["joinOn"] == [br[-1]["taskReferenceName"] for br in t["forkTasks"]]
                    done = done.union(*[run(br, done) for br in t["forkTasks"]])
                    skip = n + 1
                elif t["type"] == "SWITCH":
                    assert ref.startswith("when_"), ref
                    done = run(t["decisionCases"]["true"] if built else t["defaultCase"], done)
                elif t["type"] == "JOIN":   # a JOIN of its own, in a SWITCH's case: it waits for what it names
                    for j in t["joinOn"]:
                        assert j in finished, f"{ref} waits for {j}, which nothing before it runs"
                        done = done | finished[j]
                elif t["type"] != "SET_VARIABLE":
                    raise AssertionError(f"unexpected task in a round's graph: {t['type']}")
                finished[ref] = done
            return done
        run(wf["tasks"], frozenset())
        return before, inputs
    return read


def learning_brief(repo, workdir="", *, role, task="", domain=None, cap=None, backend=None):
    """The learnings text one agent of ``role`` is handed on ``task``: what ``retrospective.handouts`` puts in its
    prompt."""
    from common import retrospective
    kw = {"cap": cap} if cap is not None else {}
    return retrospective.handouts(repo, workdir, roles=(role,), tasks=[task], domain=domain, backend=backend,
                                  **kw)[0][role]["text"]

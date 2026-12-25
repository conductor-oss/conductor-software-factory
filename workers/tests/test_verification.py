from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from common import check_execution, git, polling, verification


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def test_workers_enable_lease_extension_for_server_default_response_windows():
    runner = Path(__file__).resolve().parents[1] / "run_workers.sh"
    assert "CONDUCTOR_WORKER_ALL_LEASE_EXTEND_ENABLED" in runner.read_text()
    assert "terminate_descendants" in runner.read_text()
    assert "terminate_generation" in runner.read_text()
    assert 'kill -TERM -- "-$leader_pid"' in runner.read_text()
    assert "pgrep -P" in runner.read_text()
    assert "WORKER_MODULES_WAS_SET" in runner.read_text()
    assert "REQUESTED_WORKER_MODULES" in runner.read_text()


def test_a_successor_generation_reads_env_again_and_its_log_writer_lets_go_of_the_predecessors_pipe():
    text = (Path(__file__).resolve().parents[1] / "run_workers.sh").read_text()
    handover = text.index('if [[ -n "${WORKER_HANDOVER_FROM:-}" ]]; then\n  unset CODING_HARNESS_ENV_LOADED')
    assert handover < text.index('load_harness_environment "$HARNESS_ROOT/.env"')
    assert 'exec > >(exec >"$log_out" 2>&1; exec "$PY"' in text
    assert "if [[ -t 1 ]]; then log_out=/dev/stdout; else log_out=/dev/null; fi" in text


def test_worker_main_owns_a_generation_process_group():
    worker_main = Path(__file__).resolve().parents[1] / "main.py"
    text = worker_main.read_text()

    assert "os.getpgrp() != os.getpid()" in text
    assert "os.setpgrp()" in text


def _fake_jdk(root: Path, *, exit_code: int = 0, stderr: str = "") -> Path:
    home = root / "jdk"
    java = home / "bin" / "java"
    java.parent.mkdir(parents=True)
    java.write_text(f"#!/bin/sh\necho {stderr!r} >&2\nexit {exit_code}\n")
    java.chmod(java.stat().st_mode | 0o111)
    return home


def test_worker_launcher_preflights_github_auth_for_github_backed_modules():
    runner = Path(__file__).resolve().parents[1] / "run_workers.sh"
    text = runner.read_text()

    assert "gh auth status" in text
    assert "GitHub authentication unavailable" in text


def test_harness_definitions_do_not_add_deadlines():
    workflows = Path(__file__).resolve().parents[1] / "workflows"
    for definition_path in [*sorted((workflows / "taskdefs").glob("*.json")), *sorted(workflows.glob("*.json"))]:
        definition = json.loads(definition_path.read_text())
        assert definition.get("timeoutSeconds") == 0, definition_path.name
        assert definition.get("timeoutPolicy") == "ALERT_ONLY", definition_path.name
        if definition_path.parent.name == "taskdefs":
            assert definition.get("responseTimeoutSeconds") == 0, definition_path.name
            assert definition.get("pollTimeoutSeconds") == 0, definition_path.name


def test_every_workflow_uses_current_signalable_checkpoints():
    workflows = Path(__file__).resolve().parents[1] / "workflows"
    for workflow_path in sorted(workflows.glob("*.json")):
        workflow = json.loads(workflow_path.read_text())
        def walk(task):
            if not isinstance(task, dict):
                return
            assert task.get("type") != "HUMAN", workflow_path.name
            for child in task.values():
                if isinstance(child, dict):
                    walk(child)
                elif isinstance(child, list):
                    for item in child:
                        walk(item)

        for task in workflow.get("tasks", []):
            walk(task)


def test_every_workflow_has_unique_task_references_and_bounded_explicit_loops():
    """Prevent a definition edit from silently creating an invalid/stuck path."""
    workflows = Path(__file__).resolve().parents[1] / "workflows"
    for workflow_path in sorted(workflows.glob("*.json")):
        workflow = json.loads(workflow_path.read_text())
        references: list[str] = []

        def walk(value):
            if isinstance(value, dict):
                reference = value.get("taskReferenceName")
                if reference:
                    references.append(reference)
                if value.get("type") == "DO_WHILE":
                    assert value.get("evaluatorType") == "graaljs", workflow_path.name
                    assert "iteration" in str(value.get("loopCondition") or ""), workflow_path.name
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(workflow.get("tasks", []))
        assert len(references) == len(set(references)), workflow_path.name


def _commit(repo: Path, message: str) -> str:
    git.git(str(repo), "add", "--", ".")
    git.git(str(repo), "commit", "-m", message)
    return git.head(str(repo))


def _focused_gradle_command() -> list[dict]:
    return [{"argv": ["./gradlew", "test", "--tests", "ExampleTest"],
             "source": "build-metadata:gradle:root-exact-tests", "kind": "changed-scope",
             "scope": "focused", "affectedUnit": ":", "coveredPaths": ["ExampleTest.java"]}]


class _FakeProgressReporter:
    """Records lifecycle calls without any real thread/HTTP work."""
    instances: list["_FakeProgressReporter"] = []

    def __init__(self, task, heartbeat_s=10.0):
        self.task = task
        self.heartbeat_s = heartbeat_s
        self.started = False
        self.stopped = False
        self.updates: list[dict] = []
        _FakeProgressReporter.instances.append(self)

    def start(self):
        self.started = True
        return self

    def update(self, output):
        self.updates.append(output)

    def stop(self):
        self.stopped = True


def test_vetted_staging_rejects_cache_only_and_stages_source(tmp_git_repo: Path):
    (tmp_git_repo / "src.py").write_text("value = 1\n")
    (tmp_git_repo / ".gradle-local").mkdir()
    (tmp_git_repo / ".gradle-local" / "state").write_text("cache\n")

    staged = git.stage_vetted_changes(str(tmp_git_repo))

    assert staged["staged"] == ["src.py"]
    # Untracked files are listed one by one (never a collapsed directory): the audit needs the files.
    assert staged["rejected"] == [".gradle-local/state"]


def test_cache_only_change_becomes_a_noop_commit(tmp_git_repo: Path):
    (tmp_git_repo / "build").mkdir()
    (tmp_git_repo / "build" / "output").write_text("generated\n")

    result = git.commit(str(tmp_git_repo), "cache is not a repair")

    assert result["noOp"] is True
    assert result["commit"] == git.head(str(tmp_git_repo))
    assert result["stagedPaths"] == []
    assert result["rejectedPaths"] == ["build/output"]


def test_generated_change_prevents_ambiguous_source_deletion_from_being_committed(tmp_git_repo: Path):
    (tmp_git_repo / "source.py").write_text("value = 1\n")
    _commit(tmp_git_repo, "tracked source")
    (tmp_git_repo / "source.py").unlink()
    (tmp_git_repo / "build").mkdir()
    (tmp_git_repo / "build" / "source.py").write_text("value = 1\n")

    result = git.commit(str(tmp_git_repo), "do not turn a cache move into a deletion")

    assert result["noOp"] is True
    assert "source.py" not in result["stagedPaths"]
    assert "build/source.py" in result["rejectedPaths"]
    assert "protected deletion: source.py" in result["rejectedPaths"]
    assert git.git(str(tmp_git_repo), "ls-files", "--error-unmatch", "source.py", check=False).code == 0


def test_clean_worktree_becomes_a_noop_commit(tmp_git_repo: Path):
    result = git.commit(str(tmp_git_repo), "nothing to commit")

    assert result["noOp"] is True
    assert result["commit"] == git.head(str(tmp_git_repo))
    assert result["stagedPaths"] == []


# --- Repository scope, discovery modes, and the path-aware heavy filter -------
#
# `validate_remediation_argv` refuses every repository-wide form by design, so
# before `scope="repository"` existed a full-suite run was unreachable: every
# command `_inferred_candidates` produces was rejected at execution time.


_REPOSITORY_WIDE = (
    ["pytest"],
    ["./gradlew", "test"],
    ["mvn", "test"],
    ["npm", "test", "--", "--if-present"],
    ["go", "test", "./..."],
    ["cargo", "test"],
)


# --- Worker concurrency -------------------------------------------------------
#
# A parallel fan-out asks for one verification per subtask. At the SDK default
# of thread_count=1 they queue behind each other, turning the fan-out into a
# serial test phase.


def test_thread_count_override_raises_but_never_lowers(monkeypatch):
    # A broad operator env var must not silently undo a per-task ceiling that
    # exists because that task spawns a real build toolchain.
    assert polling.worker_thread_count("test_run", 3) == 4  # never below the four-thread floor
    assert polling.worker_thread_count("commit", 1) == 4 and polling.worker_thread_count("coding_agent", 32) == 32
    monkeypatch.setenv("CONDUCTOR_WORKER_THREADS_TEST_RUN", "8")
    assert polling.worker_thread_count("test_run", 3) == 8
    monkeypatch.setenv("CONDUCTOR_WORKER_THREADS_TEST_RUN", "1")
    assert polling.worker_thread_count("test_run", 3) == 4
    monkeypatch.delenv("CONDUCTOR_WORKER_THREADS_TEST_RUN")
    monkeypatch.setenv("CONDUCTOR_WORKER_THREADS", "6")
    assert polling.worker_thread_count("test_discover", 4) == 6
    monkeypatch.setenv("CONDUCTOR_WORKER_THREADS", "not-a-number")
    assert polling.worker_thread_count("test_discover", 4) == 4


# --- Dependency preparation and Ruby -----------------------------------------
#
# verify_candidate runs in a fresh `git clone --no-local` that installs nothing.
# Gradle, Maven, Cargo and Go fetch dependencies as part of the build; Node,
# Ruby, PHP and Elixir do not, so without a prepare step their runner is simply
# not on disk.


def _ruby_repo(tmp_path: Path, *, rspec: bool = True) -> Path:
    (tmp_path / "Gemfile").write_text('source "https://rubygems.org"\nruby "3.2.2"\n')
    (tmp_path / "Gemfile.lock").write_text("\n")
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib/widget.rb").write_text("class Widget; end\n")
    if rspec:
        (tmp_path / "spec").mkdir()
        (tmp_path / "spec/widget_spec.rb").write_text("require 'widget'\n")
    else:
        (tmp_path / "Rakefile").write_text("task :test\n")
        (tmp_path / "test").mkdir()
        (tmp_path / "test/widget_test.rb").write_text("require 'widget'\n")
    return tmp_path


# --- Multi-language planners --------------------------------------------------


def _language_repo(tmp_path: Path, files: dict[str, str], changed: str) -> tuple[Path, str]:
    for relative, body in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    git.ensure_ready(str(tmp_path))
    (tmp_path / changed).write_text((tmp_path / changed).read_text() + "\n// changed\n")
    return tmp_path, _commit(tmp_path, "change")


LANGUAGE_CASES = {
    "dotnet": ({"App/App.csproj": "<Project/>",
                "App.Tests/App.Tests.csproj":
                    "<Project><PackageReference Include='Microsoft.NET.Test.Sdk'/></Project>",
                "App/Widget.cs": "class Widget {}"},
               "App/Widget.cs", ["dotnet", "test", "App.Tests/App.Tests.csproj"], "affected"),
    "php": ({"composer.json": '{"scripts":{"test":"phpunit"}}', "phpunit.xml": "<phpunit/>",
             "src/Widget.php": "<?php class Widget {}",
             "tests/WidgetTest.php": "<?php class WidgetTest {}"},
            "src/Widget.php", ["composer", "test", "--", "--filter", "WidgetTest"], "focused"),
    "elixir": ({"mix.exs": 'defmodule M do\n  def project, do: [elixir: "~> 1.15"]\nend',
                "lib/widget.ex": "defmodule Widget do\nend",
                "test/widget_test.exs": "defmodule WidgetTest do\nend"},
               "lib/widget.ex", ["mix", "test", "test/widget_test.exs"], "focused"),
    "sbt": ({"build.sbt": 'lazy val core = (project in file("core"))',
             "core/src/main/scala/W.scala": "object W"},
            "core/src/main/scala/W.scala", ["sbt", "core/test"], "affected"),
    "make": ({"Makefile": "api-test:\n\tgo test ./api\n", "api/a.go": "package api"},
             "api/a.go", ["make", "api-test"], "affected"),
}


def _browser_repo(tmp_path: Path, script: str = "playwright test") -> tuple[Path, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "playwright.config.ts").write_text("export default {};")
    (tmp_path / "package.json").write_text(json.dumps(
        {"name": "app", "scripts": {"test:e2e": script}}))
    git.ensure_ready(str(tmp_path))
    (tmp_path / "package.json").write_text(json.dumps(
        {"name": "app", "scripts": {"test:e2e": script}, "version": "1.0.1"}))
    return tmp_path, _commit(tmp_path, "bump version")


def _python_repo(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='app'\n")
    (tmp_path / "app.py").write_text("VALUE = 1\n")
    (tmp_path / "test_app.py").write_text("def test_app():\n    pass\n")
    return tmp_path


# --- Values that used to be derived by one-line jq tasks ----------------------


# --- allowAgentAuthoredTests: validate_authored_test_shape / discard_authored_test_attempt / verify_authored_test ---

_REAL_GRADLE_TEST = "#!/bin/sh\ntest \"$(cat value.txt)\" = good\n"
_VACUOUS_GRADLE_TEST = "#!/bin/sh\nexit 0\n"
_ALWAYS_FAILING_GRADLE_TEST = "#!/bin/sh\nexit 1\n"


def _author_test_commits(repo: Path, gradlew_script: str) -> tuple[str, str]:
    """Seed baseline -> pre_candidate_commit -> authored_commit for verify_authored_test tests.

    ``value.txt`` stands in for the real source change: "bad" at the baseline,
    "good" at the candidate. ``authored_commit`` adds one new test-shaped file
    on top of the candidate, changing nothing else -- exactly the shape
    validate_authored_test_shape would have already accepted.
    """
    (repo / "gradlew").write_text(gradlew_script)
    (repo / "value.txt").write_text("bad\n")
    _commit(repo, "baseline")
    (repo / "value.txt").write_text("good\n")
    pre_candidate = _commit(repo, "candidate fix")
    (repo / "NewTest.java").write_text("class NewTest {}\n")
    authored = _commit(repo, "agent-authored test")
    return pre_candidate, authored


# --- commit_and_verify_authored_test: commit + discover + redgreen in one call ---
#
# Replaces what used to be three Conductor tasks (commit, test_discover,
# test_authored_test_redgreen) plus a SWITCH between them. These tests exercise
# real discovery (not the hand-built _focused_gradle_command()), so they use a
# flat Python layout -- module.py and test_module.py as repo-root siblings --
# which pytest imports without any packaging/sys.path setup.

def _python_author_commits(repo: Path, module_bad: str, module_good: str) -> str:
    """Seed baseline (module=bad) -> pre_candidate (module=good). Returns
    pre_candidate_commit; the caller writes the uncommitted authored file."""
    (repo / "module.py").write_text(module_bad)
    _commit(repo, "baseline")
    (repo / "module.py").write_text(module_good)
    return _commit(repo, "candidate fix")


def test_the_inference_fallback_command_is_runnable_in_this_repository():
    """A bare root `pytest` must work, because discovery can still reach it.

    A candidate commit that edits AGENTS.md excludes it from that run's own
    discovery by design -- candidate-authored instructions must not grant
    command-execution authority -- and inference is then all that is left. That
    fallback used to die in collection with "No module named 'common'":
    console/tests imports common.model_policy, which needs the sys.path entry
    workers/tests/conftest.py adds, and given no arguments pytest reaches that
    conftest only after collecting console/tests. Naming both roots as testpaths
    makes them initial arguments, so both conftests load before any import.
    """
    root = Path(__file__).resolve().parents[2]
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")

    assert "[tool.pytest.ini_options]" in pyproject
    assert 'testpaths = ["console/tests", "workers/tests"]' in pyproject


def _make_only_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    git.git(str(repo.parent), "init", "-q", "-b", "main", str(repo))
    git.git(str(repo), "config", "user.name", "t")
    git.git(str(repo), "config", "user.email", "t@e")
    (repo / "Makefile").write_text("test:\n\t@true\n")
    (repo / "AGENTS.md").write_text("Run the test suite with `make test`.\n")
    (repo / "pkg" / "__init__.py").write_text("X = 1\n")
    git.git(str(repo), "add", ".")
    git.git(str(repo), "commit", "-qm", "base")
    (repo / "pkg" / "__init__.py").write_text("X = 2\n")
    git.git(str(repo), "add", ".")
    git.git(str(repo), "commit", "-qm", "change")
    return str(repo), git.git(str(repo), "rev-parse", "HEAD").stdout.strip()



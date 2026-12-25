"""The host check (swarm/approval.py ``swarm_host_check``) asks once for a toolchain the host lacks, then looks at the
host itself until it works. After a grant that left Go missing it used to ask again, was answered at once by the
decision already on record, and looked 872,082 times in 519 s (run 2bdcadb4). These tests guard the wait; the real
step with Go taken off PATH is what showed it."""
from __future__ import annotations

import pytest

from common import permissions, stacks, team_board
from swarm import approval

GO_MISSING = ["Go services and CLIs: needs Go (`go version` did not work on this host)"]


class _Reporter:
    """Stands in for the progress reporter: no thread, no server, and it keeps what the step said."""
    said: list[str] = []

    def __init__(self, task, heartbeat_s=30.0):
        type(self).said = []

    def start(self):
        return self

    def update(self, output):
        type(self).said.append(output.get("progress"))

    def ended(self):
        return False

    def stop(self):
        pass


@pytest.fixture
def host(monkeypatch, tmp_path, fake_task_input):
    """The step on a host whose Go appears when the test says so; `pauses` runs once per wait between two looks."""
    from common import progress
    state = {"missing": True, "looks": 0, "pauses": []}

    def missing_tools(packs, env=None, work=""):
        state["looks"] += 1
        return list(GO_MISSING) if state["missing"] else []

    def pause(seconds):
        assert seconds == approval.POLL_S   # a pause between two looks, never a spin
        state["pauses"].append(seconds)
        state["on_pause"](len(state["pauses"]))
    monkeypatch.setattr(progress, "ProgressReporter", _Reporter)
    monkeypatch.setattr(stacks, "missing_tools", missing_tools)
    monkeypatch.setattr(approval.time, "sleep", pause)
    state["run"] = lambda run: approval.swarm_host_check(fake_task_input(
        runId=run, workdir=str(tmp_path), planStacks=["go"], repoPath=str(tmp_path))).output_data
    return state


def _rid(run):
    return next(iter(permissions.requests(run)))


def test_a_grant_that_leaves_the_tool_missing_keeps_the_step_waiting_and_asks_nobody_again(host):
    run = "run-granted"

    def on_pause(n):
        if n == 1:
            permissions.decide(run, _rid(run), "grant", by="person")
        if n == 4:
            host["missing"] = False   # Go is installed now
    host["on_pause"] = on_pause
    out = host["run"](run)
    assert out["missing"] == [] and out["asked"] == 1
    assert len(permissions.requests(run)) == 1 and not permissions.pending(run)
    assert host["looks"] == 5 and len(host["pauses"]) == 4       # one pause between every two looks
    assert _Reporter.said[0].startswith("waiting for the host to be set up: Go")
    assert _Reporter.said[-1].startswith("granted, but this host still lacks: Go")


def test_the_tool_appearing_ends_the_wait_with_no_answer_and_the_harness_answers_its_own_request(host):
    run = "run-installed"
    host["on_pause"] = lambda n: host.update(missing=False) if n == 2 else None
    out = host["run"](run)
    assert out["missing"] == [] and out["asked"] == 1 and not permissions.pending(run)
    decision = permissions.decisions(run)[_rid(run)]
    assert decision["decision"] == "answered" and decision["by"] == "harness:host-check"
    assert not team_board.fold_board(run).get("lessons")


def test_a_denied_host_setup_builds_without_the_tool_and_tells_the_team(host):
    run = "run-denied"
    host["on_pause"] = lambda n: permissions.decide(run, _rid(run), "deny", by="person")
    out = host["run"](run)
    assert out["missing"] == GO_MISSING and out["asked"] == 1 and len(host["pauses"]) == 1
    assert permissions.decisions(run)[_rid(run)]["decision"] == "deny"
    assert any("THIS HOST LACKS" in str(x) for x in team_board.fold_board(run).get("lessons", []))


def test_a_host_with_its_tools_asks_nothing(host):
    host["missing"] = False
    host["on_pause"] = lambda n: pytest.fail("nothing to wait for")
    out = host["run"]("run-fine")
    assert out == {"stacks": ["go"], "missing": [], "asked": 0, "waitedSeconds": 0}
    assert not permissions.requests("run-fine")


def test_a_jvm_tree_whose_build_has_no_wrapper_needs_that_build_tool_from_the_host(tmp_path):
    """Run 71bc8a9e: the template's `api/pom.xml` has no mvnw, the JVM pack asked only for `java`, the host check found
    nothing missing, and every round-1 implementer reported `mvn: not found` and left its code uncompiled."""
    bare = tmp_path / "bin"
    bare.mkdir()
    env = {"PATH": str(bare)}                       # a host with no mvn and no gradle
    maven = tmp_path / "maven"
    (maven / "api").mkdir(parents=True)
    (maven / "api" / "pom.xml").write_text("<project/>")
    assert [t[0] for t in stacks._build_tools(str(maven))] == ["mvn"]
    assert any("Maven (`mvn`)" in m for m in stacks.missing_tools(["jvm"], env=env, work=str(maven)))
    (maven / "mvnw").write_text("#!/bin/sh\n")      # the wrapper at the root brings Maven itself
    assert stacks._build_tools(str(maven)) == ()
    gradle = tmp_path / "gradle"
    gradle.mkdir()
    (gradle / "build.gradle.kts").write_text("")
    assert [t[0] for t in stacks._build_tools(str(gradle))] == ["gradle"]
    (gradle / "gradlew").write_text("#!/bin/sh\n")
    assert stacks._build_tools(str(gradle)) == ()
    assert stacks._build_tools("") == ()             # no tree: the pack's own tools only


def _jdk(root, major):
    home = root / f"jdk-{major}" / "Contents" / "Home"
    (home / "bin").mkdir(parents=True)
    (home / "bin" / "java").write_text("#!/bin/sh\n")
    (home / "release").write_text(f'JAVA_VERSION="{major}.0.1"\n')
    return str(home)


def test_a_gradle_build_the_fleets_jdk_cannot_run_asks_for_the_jdk_it_declares_and_runs_on_it_once_installed(
        tmp_path, monkeypatch):
    """Runs b3d37613 and 2cd305cf: java-sdk's PR #214 branch (Gradle 8.14.3, `sourceCompatibility = 21`, CI on 21) ran on
    the fleet's JDK 25 and failed all 37 measurements with `Unsupported class file major version 69`; the host check
    asked for nothing. On JDK 21 the same check passes (replayed 2026-12-21)."""
    from common import check_execution, jvm_profile
    tree = tmp_path / "tree"
    (tree / "gradle" / "wrapper").mkdir(parents=True)
    (tree / "gradle" / "wrapper" / "gradle-wrapper.properties").write_text(
        "distributionUrl=https\\://services.gradle.org/distributions/gradle-8.14.3-bin.zip\n")
    (tree / "gradlew").write_text("#!/bin/sh\n")
    (tree / "build.gradle").write_text("java {\n    sourceCompatibility = 21\n}\n")
    monkeypatch.setattr(check_execution, "candidate_jdk_homes", lambda version="": {
        "": [fleet], "21": [str(tmp_path / "none")]}.get(version, []))
    fleet = _jdk(tmp_path, 25)
    need = jvm_profile.java_needed(str(tree))
    assert need == {"release": 21, "gradle": "8.14", "runsOn": 24, "fleet": 25, "home": ""}
    assert jvm_profile.java_env(str(tree)) == {}
    assert any("needs a JDK 21" in m for m in stacks.missing_tools(["jvm"], work=str(tree)))
    installed = _jdk(tmp_path / "installed", 21)
    monkeypatch.setattr(check_execution, "candidate_jdk_homes", lambda version="": {
        "": [fleet], "21": [installed]}.get(version, []))
    assert jvm_profile.java_env(str(tree)) == {"CONDUCTOR_JAVA_VERSION": "21", "JAVA_HOME": installed}
    env = {"PATH": "/usr/bin", **jvm_profile.java_env(str(tree))}
    check_execution.install_runtime_environment(env)
    assert env["JAVA_HOME"] == installed and env["PATH"].startswith(installed + "/bin")
    assert not any("JDK" in m for m in stacks.missing_tools(["jvm"], work=str(tree)))
    # A Gradle that runs on the fleet's JDK is left as it was.
    (tree / "gradle" / "wrapper" / "gradle-wrapper.properties").write_text(
        "distributionUrl=https\\://services.gradle.org/distributions/gradle-9.8.2-bin.zip\n")
    assert jvm_profile.java_needed(str(tree)) is None and jvm_profile.java_env(str(tree)) == {}

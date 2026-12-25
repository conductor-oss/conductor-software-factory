"""The compose stacks a run's agents and checks leave running are taken down from the run's tree (common/compose_sweep.py).
Runs 100c919e and 9ba7a2cf left 26 stacks and about 110 containers up to 20 hours old, until Docker's address pools ran
out (2026-12-03). Every test drives a fake ``runner``: no Docker."""
from __future__ import annotations

from common import compose_sweep as cs

RUN = "9ba7a2cf-1111-2222-3333-444455556666"
OTHER = "100c919e-aaaa-bbbb-cccc-ddddeeeeffff"


class FakeDocker:
    """``docker`` as the sweep calls it: projects (name -> working dir, container ids, network ids), and every call."""

    def __init__(self, projects: dict[str, tuple[str, list[str], list[str]]], fail: bool = False, raises: bool = False):
        self.projects, self.fail, self.raises, self.calls = projects, fail, raises, []

    def __call__(self, args: list[str]) -> tuple[int, str]:
        self.calls.append(list(args))
        if self.raises:
            raise OSError("docker: Cannot connect to the Docker daemon")
        if self.fail:
            return 1, "Cannot connect to the Docker daemon"
        if args[:3] == ["ps", "-a", "--format"]:
            return 0, "".join(f"{p}\t{wd}\n" for p, (wd, _, _) in self.projects.items())
        if args[:2] == ["ps", "-aq"]:
            return 0, "\n".join(self.projects[args[-1].rsplit("=", 1)[1]][1])
        if args[:2] == ["network", "ls"]:
            return 0, "\n".join(self.projects[args[-1].rsplit("=", 1)[1]][2])
        return 0, ""

    def removed(self) -> tuple[list[str], list[str]]:
        containers = [x for c in self.calls if c[:2] == ["rm", "-f"] for x in c[2:]]
        networks = [c[2] for c in self.calls if c[:2] == ["network", "rm"]]
        return sorted(containers), sorted(networks)


def test_owned_picks_only_projects_started_inside_the_tree_and_not_a_sibling_with_the_same_prefix(tmp_path):
    tree = tmp_path / ".cc-worktrees" / "swarm-a"
    found = {"smoke": str(tree / "deploy"), "root": str(tree), "sibling": str(tmp_path / ".cc-worktrees" / "swarm-ab"),
             "elsewhere": str(tmp_path / "other")}
    assert cs.owned(found, str(tree)) == ["root", "smoke"]
    assert cs.owned(found, str(tree) + "/") == ["root", "smoke"]


def test_sweep_removes_each_owned_projects_containers_and_networks_and_nothing_else(tmp_path):
    tree = tmp_path / "swarm-a"
    (tree / "deploy").mkdir(parents=True)
    docker = FakeDocker({"cci-smoke-1": (str(tree / "deploy"), ["c1", "c2"], ["n1"]),
                         "cci-db": (str(tree), ["c3"], []),
                         "theirs": (str(tmp_path / "swarm-ab"), ["c9"], ["n9"])})
    assert cs.sweep(str(tree), runner=docker) == ["cci-db", "cci-smoke-1"]
    assert docker.removed() == (["c1", "c2", "c3"], ["n1"])
    assert not any(c[0] == "volume" for c in docker.calls)          # volumes are kept


def test_sweep_of_a_missing_tree_does_nothing_and_a_failing_docker_never_raises(tmp_path):
    docker = FakeDocker({"x": (str(tmp_path / "gone"), ["c1"], ["n1"])})
    assert cs.sweep(str(tmp_path / "gone"), runner=docker) == [] and docker.calls == []
    assert cs.sweep("", runner=docker) == []
    tree = tmp_path / "swarm-a"
    tree.mkdir()
    assert cs.sweep(str(tree), runner=FakeDocker({}, fail=True)) == []
    assert cs.sweep(str(tree), runner=FakeDocker({}, raises=True)) == []


def test_stale_takes_down_only_the_stacks_of_runs_that_are_not_running_and_keeps_those_it_cannot_read(tmp_path):
    root = tmp_path / "repo" / ".cc-worktrees"
    # A follow-up's run tree nested in a continuation's: the stack belongs to the innermost swarm-<uuid> tree.
    stopped = root / "continue-x" / ".cc-worktrees" / f"swarm-{RUN}"
    running = root / f"swarm-{OTHER}"
    unknown = root / "swarm-0badf00d-0000-1111-2222-333344445555"
    paused = root / "swarm-feedface-0000-1111-2222-333344445555"
    for t in (stopped, running, unknown, paused):
        (t / "deploy" / "compose").mkdir(parents=True)
    docker = FakeDocker({"stopped-smoke": (str(stopped / "deploy" / "compose"), ["c1"], ["n1"]),
                         "running-smoke": (str(running / "deploy" / "compose"), ["c2"], ["n2"]),
                         "unknown-smoke": (str(unknown / "deploy" / "compose"), ["c3"], ["n3"]),
                         "paused-smoke": (str(paused / "deploy" / "compose"), ["c4"], ["n4"]),
                         "not-a-run": (str(tmp_path / "elsewhere"), ["c5"], ["n5"])})
    asked = []

    def status_of(run):
        asked.append(run)
        if run.startswith("0badf00d"):
            raise ConnectionError("the server did not answer")
        return {RUN: "TERMINATED", OTHER: "RUNNING"}.get(run, "PAUSED")

    out = cs.stale(status_of, runner=docker)
    assert out == {str(stopped): ["stopped-smoke"]}
    assert docker.removed() == (["c1"], ["n1"])
    assert sorted(asked) == sorted([RUN, OTHER, "0badf00d-0000-1111-2222-333344445555",
                                    "feedface-0000-1111-2222-333344445555"])
    # A status that reads as nothing is not a stopped run either.
    assert cs.stale(lambda run: "", runner=FakeDocker({"s": (str(stopped / "deploy" / "compose"), ["c1"], [])})) == {}

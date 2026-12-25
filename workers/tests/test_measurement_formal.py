"""The measurement rules (docs/MEASUREMENT.md, AGENTS.md Measurement Policy).

These guard the rules against a change that forgets them; they prove nothing about runs. Proof of a change to
measurement is `make prove-measurement`, `scripts/replay_measurements.py` and a live run (AGENTS.md)."""
from __future__ import annotations

import json
import os
import shutil
import sys

import pytest

from common import conformance, formal, measure_plan, task_watch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL = os.path.join(ROOT, "formal", "measurement")


def _tlc_here() -> bool:
    return bool(shutil.which("java")) and os.path.isfile(formal.TLA_JAR)


@pytest.mark.skipif(not _tlc_here(), reason="needs java and the TLA+ tools jar already cached (no download in tests)")
def test_the_measurement_model_holds_every_mutant_is_caught_and_the_real_planner_replays_every_trace(tmp_path, monkeypatch):
    monkeypatch.setattr(formal, "MAX_TRANSITIONS", 120000)  # the harness's own model (scripts/prove_measurement.py)
    work = tmp_path / "measurement"
    shutil.copytree(os.path.join(MODEL, ".cc", "spec"), work / ".cc" / "spec")
    proof = formal.prove(str(work))
    assert proof["ok"], proof.get("feedback")
    assert proof["mutants"] and all(m["caught"] for m in proof["mutants"])
    suite_path = work / ".cc" / "conformance" / "traces.json"
    suite = json.loads(suite_path.read_text())
    suite["adapter"] = f"{sys.executable} {os.path.join(MODEL, 'adapter.py')}"
    suite_path.write_text(json.dumps(suite))
    replay = conformance.run(str(work))
    assert replay["ok"], conformance.report(replay)
    # A replay stopped partway resumes where it stopped: the passed traces are not replayed again.
    stopped = conformance.run(str(work), should_stop=lambda: "ended", resume="t:s")
    assert not stopped["ok"] and stopped["stopped"] == "ended"
    again = conformance.run(str(work), resume="t:s")
    assert again["ok"]


def _checks(*ids):
    return [{"id": i, "command": f"run {i}"} for i in ids]


def _passed(i, tree, **kw):
    return {"id": i, "command": f"run {i}", "exitCode": 0, "ranOn": tree, **kw}


def test_the_delivery_measurement_runs_what_is_in_doubt_first_and_keeps_the_earlier_passes_when_it_fails():
    last = {"tree": "t1", "results": [_passed("a", "t1"), {"id": "red", "command": "run red", "exitCode": 1, "ranOn": "t1"}]}
    decided = measure_plan.plan(_checks("a", "red", "new"), tree="t2", incremental=False, previous=last, last=last)["decisions"]
    assert set(measure_plan.first(decided)) == {"red", "new"} and measure_plan.later(decided) == ["a"]
    after_red = measure_plan.settle(decided, first_green=False)
    assert after_red["a"]["action"] == measure_plan.CARRY and after_red["a"]["result"]["carried"]
    assert measure_plan.settle(decided, first_green=True)["a"]["action"] == measure_plan.RUN


def test_a_round_carries_what_passed_and_nothing_that_passed_on_this_tree_runs_again():
    last = {"tree": "t1", "results": [_passed("a", "t1"), _passed("b", "t2")]}
    decided = measure_plan.plan(_checks("a", "b"), tree="t2", incremental=True, last=last)["decisions"]
    assert decided["a"]["action"] == measure_plan.CARRY and decided["b"]["action"] == measure_plan.KEEP


def test_a_checkpointed_pass_is_kept_by_the_retry_and_the_unfinished_checks_keep_their_earlier_results(tmp_path):
    work = str(tmp_path)
    os.makedirs(os.path.join(work, ".cc-cache"))
    with open(os.path.join(work, measure_plan.LAST_MEASUREMENT), "w") as fh:
        json.dump({"tree": "t1", "results": [{"id": "a", "command": "run a", "exitCode": 0}]}, fh)
    measure_plan.checkpoint(work, "t2", {"id": "b", "command": "run b", "exitCode": 0, "seconds": 3})
    last = measure_plan.last_measurement(work)
    assert {r["id"]: r["ranOn"] for r in last["results"]} == {"a": "t1", "b": "t2"}
    decided = measure_plan.plan(_checks("a", "b"), tree="t2", incremental=False, last=last)["decisions"]
    assert decided["b"]["action"] == measure_plan.KEEP and decided["a"].get("later")


def test_a_check_stopped_for_overrunning_runs_with_no_budget_the_next_time():
    from swarm import tasks
    c = {"id": "ios", "command": "bash ios.sh"}
    times = {"ios|bash ios.sh": [3.1]}
    assert tasks._check_budget(times, c)[0] == 3 * 3.1 + 60
    times["ios|bash ios.sh|overran"] = True
    assert tasks._check_budget(times, c)[0] is None  # run f492707f: stopped at 70 s seven times, passed in 78 s


def test_a_step_ended_from_outside_is_seen_and_said_why():
    assert task_watch.ended_reason({"status": "SCHEDULED"}) == ""
    assert "FAILED" in task_watch.ended_reason({"status": "FAILED", "workerId": "conductor-ui"})
    import time
    watch = task_watch.Watch("t1", every_s=0.05, fetch=lambda _id: {"status": "CANCELED"}).start()
    for _ in range(100):
        if watch.reason():
            break
        time.sleep(0.02)
    assert "CANCELED" in watch.reason()

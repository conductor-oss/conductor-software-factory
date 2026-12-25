"""Cheap release regressions on the same board-to-handout path used by the live paired eval."""
import sys
from pathlib import Path

import pytest

from common import retrospective as retro

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "learnings"))
from cases import WEEK, FAMILIES, board, brief, handout, qualifies, release_accepts


@pytest.mark.parametrize("family", FAMILIES)
def test_retrieval_supplies_only_the_applicable_advice_for_each_benchmark_brief(tmp_path, family):
    store = board(tmp_path / "board", lessons=[case.lesson for case in FAMILIES.values()], repo=retro.repo_key(str(tmp_path)))
    case = FAMILIES[family]
    for variant in range(4):
        h = handout(store, tmp_path, case.role, brief(family, variant))
        assert h["given"]["ids"] == [retro.learning_id(case.lesson)]
        assert case.lesson in h["text"]


def test_an_unrelated_task_receives_no_advice_for_any_role(tmp_path):
    store = board(tmp_path / "board", lessons=[case.lesson for case in FAMILIES.values()], repo=retro.repo_key(str(tmp_path)))
    for role in retro.ROLES:
        assert handout(store, tmp_path, role, "Compile a Rust JVM JIT") == {
            "text": "", "given": {"role": role, "ids": []}}


def test_a_rule_proposed_for_a_global_prompt_has_a_paired_behavior_eval_for_that_prompt():
    covered = {(case.prompt, case.lesson) for case in FAMILIES.values() if case.scope == "process"}
    for path in (ROOT / "workers/defaults/prompts").glob("*.md"):
        for heading in (
                "PROVEN IN EARLIER RUNS (rules agents applied in several runs, reviewed by a person; follow them):",
                "LESSONS FROM EARLIER RUNS (apply when their conditions hold):"):
            _, seen, rules = path.read_text().partition(heading)
            if seen:
                for line in rules.splitlines():
                    if line.startswith("- "):
                        assert (path.stem, line[2:]) in covered, f"Add a paired release eval for {path.name}: {line}"


def test_a_candidate_without_evidence_cannot_displace_an_existing_lesson(tmp_path):
    store = board(tmp_path / "board", lessons=[WEEK])
    for merge_only in (False, True):
        refused = []
        new = {"scope": "process", "text": "Always report weeks in UTC.", "evidence": " ",
               "replaces": [retro.learning_id(WEEK)]}
        assert retro.record([new], repo="/fixture", languages=[], host_name="fixture", run="candidate",
                            merge_only=merge_only, backend=store, refused=refused) == []
        assert refused[0]["reason"] == "no observation given as evidence"
    assert WEEK in [row["text"] for row in retro.everything(backend=store)]


def test_the_same_example_task_on_another_repository_cannot_receive_the_local_contract(tmp_path):
    case = FAMILIES["example"]
    store = board(tmp_path / "board", lessons=[case.lesson], repo="/fixture")
    assert handout(store, tmp_path, case.role, brief("example", 0))["given"]["ids"] == []


def test_a_perfect_control_blocks_promotion_and_cannot_count_as_a_positive_control():
    scores = {"with": 4, "without": 4}
    case = FAMILIES["week"]
    assert not qualifies(scores)
    assert release_accepts(case, scores, promoted=False)
    assert not release_accepts(case, scores, promoted=True)
    assert not release_accepts(case, scores, promoted=False, require_lift=True)
    assert not release_accepts(FAMILIES["drawer"], scores, promoted=False)
    assert not release_accepts(case, {"with": 3, "without": 4}, promoted=False)
    assert not release_accepts(case, {"with": 2, "without": 0}, promoted=False)

"""Formal specs (common/formal + common/conformance) on the real TLC model checker."""
from __future__ import annotations

import json
import os
import shutil

import pytest

from common import conformance, formal

pytestmark = pytest.mark.skipif(not shutil.which("java") or not os.path.isfile(formal.TLA_JAR),
                                reason="TLC needs java and the TLA+ tools jar")

SPEC = r'''---- MODULE Users ----
EXTENDS Naturals, FiniteSets
CONSTANTS Ids, Names
VARIABLES users, result
vars == <<users, result>>
Init == users = [i \in {} |-> ""] /\ result = "none"
Create(i, n) ==
  \/ /\ i \notin DOMAIN users
     /\ users' = [j \in DOMAIN users \cup {i} |-> IF j = i THEN n ELSE users[j]]
     /\ result' = "created"
  \/ /\ i \in DOMAIN users /\ UNCHANGED users /\ result' = "conflict"
Delete(i) ==
  \/ /\ i \in DOMAIN users /\ users' = [j \in DOMAIN users \ {i} |-> users[j]] /\ result' = "deleted"
  \/ /\ i \notin DOMAIN users /\ UNCHANGED users /\ result' = "notfound"
LeakyDelete(i) == /\ i \in DOMAIN users /\ UNCHANGED users /\ result' = "deleted"
Next == \/ \E i \in Ids, n \in Names : Create(i, n)
        \/ \E i \in Ids : Delete(i)
NextLeaky == \/ \E i \in Ids, n \in Names : Create(i, n)
             \/ \E i \in Ids : LeakyDelete(i)
DeletedIsGone == result = "deleted" => Cardinality(DOMAIN users) < Cardinality(Ids)
Vacuous == result = "deleted" => TRUE
====
'''

ADAPTER = r'''import readline from 'node:readline';
let users = {};
const say = o => process.stdout.write(JSON.stringify(o) + '\n');
readline.createInterface({ input: process.stdin }).on('line', line => {
  const m = JSON.parse(line);
  if (m.op === 'reset') { users = {}; return say({ ok: true }); }
  if (m.op === 'state') return say({ ok: true, state: { users } });
  const [id, name] = m.args;
  if (m.action === 'Create') { if (id in users) return say({ ok: true, result: 'conflict' }); users[id] = name; return say({ ok: true, result: 'created' }); }
  if (!(id in users)) return say({ ok: true, result: process.env.BUG ? 'deleted' : 'notfound' });
  delete users[id]; return say({ ok: true, result: 'deleted' });
});
'''


def _project(tmp_path, *, invariants=("DeletedIsGone",), mutants=(("DeletedIsGone", "NextLeaky"),), spec=SPEC):
    root = tmp_path / "proj"
    d = root / formal.SPEC_DIR
    d.mkdir(parents=True)
    (d / "Users.tla").write_text(spec)
    (d / "Users.cfg").write_text('CONSTANTS\n  Ids = {"u1", "u2"}\n  Names = {"Ada", "Bob"}\nINIT Init\nNEXT Next\n'
                                 + "".join(f"INVARIANT {i}\n" for i in invariants))
    (d / "abstraction.json").write_text(json.dumps({"module": "Users", "config": "Users.cfg", "state": ["users"],
                                                    "result": "result", "adapter": "node adapter.mjs",
                                                    "mutants": [{"invariant": i, "next": n} for i, n in mutants]}))
    (root / "adapter.mjs").write_text(ADAPTER)
    return str(root)


def test_a_sound_spec_is_proven_and_its_walks_take_every_transition_in_far_fewer_traces(tmp_path):
    root = _project(tmp_path)
    proof = formal.prove(root)
    assert proof["ok"] is True and proof["states"] == 27 and proof["transitions"] > 100
    assert 0 < proof["traces"] < proof["transitions"] / 4  # walks, not one trace per transition (ee27aa05)
    suite = json.load(open(os.path.join(root, formal.OUT_DIR, "traces.json")))
    taken = {(s["from"], s["action"], json.dumps(s["args"])) for t in suite["traces"] for s in t["steps"]}
    assert len(taken) == proof["transitions"]
    assert all(m["caught"] for m in proof["mutants"])
    assert formal.prove(root)["cached"] is True  # an unchanged spec is not checked again


def test_a_violated_invariant_comes_back_with_tlcs_counterexample(tmp_path):
    root = _project(tmp_path, spec=SPEC.replace('/\\ result\' = "deleted"\n  \\/ /\\ i \\notin', '/\\ result\' = "deleted"\n  \\/ /\\ i \\notin'
                                                  ).replace("users' = [j \\in DOMAIN users \\ {i} |-> users[j]]", "UNCHANGED users"))
    proof = formal.prove(root)
    assert proof["ok"] is False and "DeletedIsGone" in proof["summary"] and "Error" in proof["feedback"]


def test_a_vacuous_invariant_is_rejected_because_its_mutant_is_not_caught(tmp_path):
    root = _project(tmp_path, invariants=("DeletedIsGone", "Vacuous"),
                    mutants=(("DeletedIsGone", "NextLeaky"), ("Vacuous", "NextLeaky")))
    proof = formal.prove(root)
    assert proof["ok"] is False and "not caught" in proof["summary"] and "Vacuous" in proof["feedback"]


def test_conformance_passes_a_correct_program_and_reports_a_wrong_one_minimally(tmp_path):
    root = _project(tmp_path)
    assert formal.prove(root)["ok"]
    good = conformance.run(root)
    assert good["ok"] and good["passed"] == good["traces"]
    bad = conformance.run(root, env={**os.environ, "BUG": "1"})
    assert not bad["ok"] and bad["failed"] > 0
    first = bad["mismatches"][0]
    assert first["path"] == ['Delete("u1")'] or first["path"] == ['Delete("u2")']  # the shortest explanation
    assert first["expected"] == "notfound" and first["actual"] == "deleted"


def test_set_valued_results_compare_unordered():
    """A spec set (a search result) equals the program's list in any order; the helper that orders
    them was once lost and every measurement with a set crashed (run dc9624ec)."""
    exp = {"$set": ["u2", "u1"]}
    assert conformance.normalize(exp, ["u1", "u2"]) == (["u1", "u2"], ["u1", "u2"])
    assert conformance.normalize(exp, ["u2", "u1"])[1] == ["u1", "u2"]
    nested = {"users": {"u1": {"emails": {"$set": ["b@x", "a@x"]}}}}
    e, a = conformance.normalize(nested, {"users": {"u1": {"emails": ["a@x", "b@x"]}}})
    assert e == a
    assert conformance.normalize(exp, ["u1"])[0] != conformance.normalize(exp, ["u1"])[1]


def test_a_symmetric_graph_cannot_reuse_the_permuted_replay_or_its_measurement(tmp_path):
    import hashlib
    from pathlib import Path
    root = _project(tmp_path)
    folder = Path(root) / formal.SPEC_DIR
    def old_digest():
        return hashlib.sha256((formal._hash(str(folder)) + formal.SUITE_FORM).encode()).hexdigest()
    assert formal.spec_digest(root) == old_digest()
    cfg = folder / 'Users.cfg'
    cfg.write_text(cfg.read_text().replace('{"u1", "u2"}', '{u1, u2}') + 'SYMMETRY Symmetry\n')
    module = folder / 'Users.tla'
    module.write_text(module.read_text().replace("EXTENDS Naturals", "EXTENDS TLC, Naturals").replace('====', 'Symmetry == Permutations(Ids)\n===='))
    assert formal.spec_digest(root) != old_digest()
    out = Path(root) / formal.OUT_DIR
    out.mkdir(exist_ok=True)
    (out / 'proof.json').write_text(json.dumps({"specHash": old_digest(), "ok": True}))
    proof = formal.prove(root)
    assert not proof.get("cached") and proof["ok"] and proof["states"] == 27, proof.get("feedback")


@pytest.mark.parametrize("failed_op", ["step", "state"])
def test_a_rejected_adapter_call_shows_its_error_even_when_the_expected_value_is_null(failed_op):
    class Adapter:
        def call(self, msg):
            if msg["op"] == failed_op:
                return {"ok": False, "error": "PATCH 400 missing If-Match"}
            return {"ok": True}
    trace = {"steps": [{"action": "EditManager", "args": ["e1"], "state": {}}]}
    failure = conformance._replay(Adapter(), trace, ["manager"], "result")
    assert failure["what"] == failed_op
    assert "PATCH 400 missing If-Match" in conformance._describe(failure)

"""Which checks a measurement runs, and which results it keeps or carries: the one place that decides it.

``swarm_measure`` (swarm/tasks.py) measures a round's tree. Every check it reports goes through :func:`plan`,
including the ones the harness adds itself (``spec-proof``, ``spec-conformance``): they once ran outside these rules
and replayed 15,331 traces for 55 minutes at every measurement of run ee27aa05, while the architect's own checks were
carried. The rules are model-checked (formal/measurement, docs/MEASUREMENT.md) and the model's traces are replayed
against this function in ``make test``: change a rule here and the model with it, never one without the other.

The rules, in order:

1. A previous measurement of this very tree that ran everything it reports (nothing carried) is the answer: the same
   code and the same commands prove the same thing (run 2bc5d0c6 ran the whole-app check 18 times in one round).
2. After a review that changed only documents and the harness's own files (``.cc/``, ``design/``, ``*.md``), a check
   that passed before it, not carried, with the same command and whose own files did not change, still passes
   (runs 28b859e5, 77137b72).
3. A check that passed on THIS tree with the same command, here or in any clone, is kept (run b8d40519 re-ran 71 checks
   for 19 minutes to retry one; run 9f92711a measured for 30 minutes a tree another run had measured).
4. A round's measurement (``incremental``) carries a check that passed when it last ran with the same command, on an
   earlier tree, and runs only the failed, new and changed ones (run 13ecebdf: 69 checks a round, rounds times checks).
5. Everything else runs. A carried result is never delivered: the delivery measurement is not incremental, so rule 4
   does not apply there and every check without a pass on the delivered tree runs.
6. In the delivery measurement, what is in doubt runs first. A check whose last run passed, with the same command, on
   an earlier tree (one a round would carry) runs ``later``: only once every other check has passed. If one of those
   fails, this measurement cannot deliver, and the later checks keep their passes, carried, unrun (:func:`settle`).
   Every delivery attempt once re-ran every check that had passed before, whatever had failed: 287 such runs in the 8
   attempts of 46 that were not green (runs since 2026-11-24, replayed 2026-11-28). A loop now does less each round,
   and the whole set runs once, on the tree that delivers.

3b. A check this clone saw fail on THIS tree with the same command, as its own answer (not stopped, not unrunnable), is
   kept failed: the same code and command fail again (run fc452278 re-ran 106 such checks on an unchanged tree).

2b. After the lead's review (``after_review``), whatever it changed: a check that passed in the measurement before it
   and was not carried there, with the same command and whose own files did not change, is carried, not run. The
   review is a targeted fix made minutes after the round's measurement ran that check: only what failed, is new or
   changed is tested again. A check that measurement carried without running it (rule 6) is not covered: it has not
   run since the round built, and runs once what is in doubt has passed. Run 818d5085's round 2 ran 41 of its 43
   checks, its lead changed two check scripts and four product files, and 100 seconds later all 43 ran (2026-12-03).
   Not after a permission was granted on the run (``env_changed``): what it depends on outside the tree changed.

A failure is never carried, and a pass from elsewhere never overrules a failure this clone saw on this tree.
"""
from __future__ import annotations

import json
import logging
import os
import threading

log = logging.getLogger("coding-harness.workers.measure-plan")

RUN, KEEP, CARRY, UNMEASURED = "run", "keep", "carry", "unmeasured"
# The last measurement of a clone: its tree and every check's result (each result names the tree it ran on, ``ranOn``).
LAST_MEASUREMENT = os.path.join(".cc-cache", "last-measurement.json")
_CHECKPOINT_LOCK = threading.Lock()
# Changes that leave every product file as it was (rule 2).
DOC_PREFIXES = (".cc/", "design/", ".conductor-code/")


def passed(r: dict | None) -> bool:
    return bool(r) and r.get("exitCode") == 0 and not r.get("stalled") and not r.get("overran")


def docs_only(paths: list[str]) -> bool:
    return bool(paths) and all(p.startswith(DOC_PREFIXES) or p.endswith(".md") for p in paths)


def reusable(previous: dict, tree: str, env_changed: bool = False) -> bool:
    """Rule 1: a measurement that left a check unmeasured is not the answer for a delivery, and neither is one with a
    failure after a permission was granted on the run (rule 3b: what the check depends on outside the tree changed)."""
    rows = previous.get("results") or []
    return (bool(tree) and previous.get("tree") == tree and previous.get("results") is not None
            and not any((r or {}).get("carried") or (r or {}).get("unmeasured") for r in rows)
            and not (env_changed and any(not passed(r) for r in rows)))


def unmeasured(check: dict, why: str) -> dict:
    """The result of a check a measurement did not run and has no answer for: not a pass, not a failure."""
    return {"id": check.get("id"), "command": check.get("command"), "exitCode": None, "seconds": 0, "stalled": False,
            "unmeasured": True, "output": why}


def plan(checks: list[dict], *, tree: str, incremental: bool, previous: dict | None = None,
         last: dict | None = None, shared: list[dict] | None = None, moved: list[str] | None = None,
         env_changed: bool = False, after_review: bool = False) -> dict:
    """``{"reuse": bool, "decisions": {check id: {"action", "result", "note"}}}`` for ``checks`` (``id``,
    ``command``) measured on ``tree``.

    ``previous``: the measurement this one follows (its ``tree`` and ``results``). ``last``: this clone's last
    measurement. ``shared``: what any clone measured on exactly ``tree``. ``moved``: the paths that differ between
    ``previous["tree"]`` and ``tree``. ``env_changed``: something outside the tree that checks depend on changed since
    the last measurement (a permission granted on the run): then a failure on this tree runs again (rule 3b).
    ``after_review``: this measurement follows the lead's review of the tree ``previous`` measured (rule 2b).
    ``result`` is the earlier result a kept or carried check reports."""
    previous, last = previous or {}, last or {}
    if reusable(previous, tree, env_changed):
        return {"reuse": True, "decisions": {}}
    commands = {str(c.get("id")): str(c.get("command")) for c in checks}
    decisions: dict[str, dict] = {}

    def same(r: dict) -> bool:
        return commands.get(str(r.get("id"))) == str(r.get("command"))

    def touched(rid: str) -> bool:
        """The check's own files changed since ``previous``: its script is named in its command or by its id."""
        return any(p in commands[rid] or p.endswith(rid) for p in moved or [])

    # Rule 2.
    if previous.get("tree") and previous.get("results") is not None and docs_only(list(moved or [])):
        for r in previous.get("results") or []:
            rid = str(r.get("id"))
            if (rid in commands and passed(r) and not r.get("carried") and same(r)
                    and not touched(rid)):
                decisions[rid] = {"action": KEEP, "result": r,
                                  "note": "passed before the review, which changed no product file"}
    # Rule 3b: a check this clone saw FAIL on this very tree with the same command fails again: the code and the
    # command are the same, and the measurement already ran it alone before calling it a failure. It is kept, failed,
    # and the measurement cannot deliver. Only a failure that was the check's own answer: one stopped (stalled,
    # overran, stopped by its step) or that the harness could not run (no exit code) may have been the machine's, and
    # runs again. Run fc452278 ran 106 failing checks a second time on an unchanged tree (335 s) after a round whose
    # sessions all ran out of budget before an edit.
    own = [r for r in last.get("results") or []]
    for r in ([] if env_changed else own):
        rid = str(r.get("id"))
        if (rid in decisions or rid not in commands or same(r) is False or passed(r) or r.get("carried")
                or r.get("exitCode") in (None, "") or r.get("stalled") or r.get("overran") or r.get("stoppedBy")):
            continue
        if str(r.get("ranOn") or last.get("tree") or "") == tree:
            decisions[rid] = {"action": KEEP, "result": {**r, "ranOn": tree},
                              "note": "failed on this same tree in the last measurement: its code and command are "
                                      "unchanged, so it fails again"}
    # Rules 3 and 4: this clone's last results first; a result from another clone only for a check it has none for.
    own_ids = {str(r.get("id")) for r in own}
    for r in [*own, *[r for r in shared or [] if str(r.get("id")) not in own_ids]]:
        rid = str(r.get("id"))
        if rid in decisions or rid not in commands or not passed(r) or not same(r):
            continue
        ran_on = str(r.get("ranOn") or ("" if r.get("carried") else last.get("tree") or ""))
        if ran_on == tree and not r.get("carried"):
            decisions[rid] = {"action": KEEP, "result": {**r, "ranOn": ran_on},
                              "note": "passed on this same tree in the last measurement"}
        elif touched(rid):
            continue  # its own files changed (its script, its data): it is in doubt, and runs first
        elif incremental or (after_review and not r.get("carried") and rid in own_ids):
            # Rule 4, and rule 2b: across the lead's review, a pass the measurement before it ran (not one it carried).
            decisions[rid] = {"action": CARRY, "result": {**r, "ranOn": ran_on, "carried": True},
                              "note": f"passed when it last ran ({ran_on[:8] or 'an earlier tree'}); not run again: "
                                      "neither it nor its own files changed"}
        else:
            # Rule 6: run, but only after everything in doubt has passed.
            decisions[rid] = {"action": RUN, "later": True, "result": {**r, "ranOn": ran_on, "carried": True},
                              "note": f"passed when it last ran ({ran_on[:8] or 'an earlier tree'}); not run: this "
                                      "measurement cannot deliver, a check in doubt failed"}
    # Rule 5.
    for c in checks:
        decisions.setdefault(str(c.get("id")), {"action": RUN, "result": None, "note": ""})
    return {"reuse": False, "decisions": decisions}


def last_measurement(work: str) -> dict:
    try:
        with open(os.path.join(work, LAST_MEASUREMENT), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def checkpoint(work: str, tree: str, result: dict) -> None:
    """Record one check's pass on ``tree`` in this clone's last measurement the moment it finishes, so that a retry of
    the measurement keeps it (rule 3) and runs only what had not finished. A measurement is one step: whatever ended it
    (a worker the OS killed, a step failed from the UI, a response the server stopped waiting for) threw every finished
    check away, and its retry ran them all again (run ee27aa05 re-ran 35 finished checks and its 25-minute replay).
    The results of the checks not run yet stay as they were, for the plan to carry or run."""
    with _CHECKPOINT_LOCK:
        last = last_measurement(work)
        prior_tree = str(last.get("tree") or "")
        rows = []
        for r in last.get("results") or []:
            if not isinstance(r, dict) or str(r.get("id")) == str(result.get("id")):
                continue
            # A result without its tree is from the last measurement's tree: say so before the file's tree moves on.
            rows.append(r if r.get("ranOn") or r.get("carried") or not prior_tree else {**r, "ranOn": prior_tree})
        rows.append({**{k: v for k, v in result.items() if k != "planned"}, "ranOn": tree})
        try:
            os.makedirs(os.path.join(work, ".cc-cache"), exist_ok=True)
            tmp = os.path.join(work, LAST_MEASUREMENT + ".ckpt.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                # ``at`` is when the clone was last measured (swarm/tasks.py _remember_measurement): a checkpoint is
                # not a measurement, and leaves it as it was.
                json.dump({"tree": prior_tree or tree, "results": rows,
                           **({"at": last["at"]} if last.get("at") else {})}, fh)
            os.replace(tmp, os.path.join(work, LAST_MEASUREMENT))
        except OSError as e:
            log.warning("could not checkpoint %s on %s: %s", result.get("id"), tree[:12], e)


def first(decisions: dict) -> list[str]:
    """The checks to run first: every one to run that is not ``later`` (rule 6)."""
    return [cid for cid, d in decisions.items() if d["action"] == RUN and not d.get("later")]


def later(decisions: dict) -> list[str]:
    return [cid for cid, d in decisions.items() if d["action"] == RUN and d.get("later")]


def settle(decisions: dict, first_green: bool) -> dict:
    """Rule 6, once the first checks have run: with all of them green, the later ones run; otherwise each keeps its
    earlier pass, carried and unrun, so the measurement reports every check and cannot deliver."""
    if first_green:
        return decisions
    return {cid: ({**d, "action": CARRY} if d["action"] == RUN and d.get("later") else d) for cid, d in decisions.items()}

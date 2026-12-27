"""Model-check the production decisions and require a counterexample for each fault."""
import itertools
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "workers"))
from common import formal, check_outcomes as policy

NAMES = ["NoRepairWithoutEvidence", "NoFalseGreen", "CorrectFailureOwnership",
         "NoUnchangedRetry", "PreserveCompletedWork"]
CASES = [(0, "ok"), (1, "AssertionError"), (2, "Test target unresolved"), (1, "ModuleNotFoundError: lib"),
         (1, "No module named 'shared'"), (2, "sources: pkg: git ref mismatch: pinned 1234, got checkout-failed"),
         (2, 'cannot find install-sh, install.sh, or shtool in "/sources/package"'),
         (126, "Permission denied"), (127, "command not found"), (3, "unknown"), (None, "")]


def observations():
    required = [{"id": "main", "command": "bash .cc/checks/test.sh"}, {"id": "other", "command": "true"}]
    item = {"id": "repair", "owns": ["src/application"], "fixes": ["main"]}
    for (code, text), sibling, change, granted in itertools.product(
            CASES, [False, True], ["same", "tree", "selector", "scope"], [False, True]):
        row = policy.annotate(dict(required[0], exitCode=code, output=text, ranOn="old"))
        rows = [dict(required[1], exitCode=0)] if sibling else []
        rows += [row] if code is not None else policy.missing(required[:1], rows)
        scope = dict(required[0], fixTarget=change == "scope")
        if change == "selector":
            scope.update(command="another")
        tree = "new" if change == "tree" else "old"
        recovery = policy.recovery_item(item, [row] if policy.blocked(row) else [], required[:1])
        yield [row["outcome"], sibling, change, granted, policy.repairable(row),
               policy.green(required, rows), row["owner"], policy.reuse_blocker(row, scope, tree, granted),
               bool(recovery.get("verificationOnly") and "src/application" not in recovery["owns"]
                    and recovery["fixes"] == item["fixes"])]


def prove(work):
    rows = list(observations())
    assert len(rows) == len(CASES) * 16 and {r[0] for r in rows} == set(policy.ROUTES)
    def literal(v):
        return str(v).upper() if isinstance(v, bool) else json.dumps(v)
    body = ",\n".join("<<" + ", ".join(map(literal, row)) + ">>" for row in rows)
    (work / "Observations.tla").write_text("---- MODULE Observations ----\nRows == {" + body + "}\n====\n")
    shutil.copy(HERE / "Verification.tla", work)
    for mutant, name in enumerate([None, *NAMES]):
        config = f"INIT Init\nNEXT Next\nCONSTANT Mutant = {mutant}\nINVARIANT " + " ".join(NAMES)
        result = formal._tlc(str(work), "Verification", config)
        if name:
            assert result["violated"] == name, result["output"]
            print("Caught", name)
        else:
            assert result["exitCode"] == 0 and result["distinct"] == 113, result["output"]
            print(len(rows), "observations,", result["distinct"], "states")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory() as folder:
        prove(Path(folder))

"""Check all bounded interleavings using tables from the production functions."""
import itertools
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "workers"))
from common import formal, run_budget


def table(name, function, *domains):
    def literal(x):
        return str(x).upper() if isinstance(x, bool) else json.dumps(x)
    rows = ["<<" + ",".join(map(literal, (*args, function(*args)))) + ">>"
            for args in itertools.product(*domains)]
    return name + " == {" + ",\n".join(rows) + "}\n"


def prove(folder):
    flags = [False, True]
    (folder / "Observations.tla").write_text("---- MODULE Observations ----\nEXTENDS Integers\n" +
        table("Answers", run_budget.decision, range(7), [0, 2, 4], flags) +
        table("Charges", run_budget.charge, range(4), flags, range(4), flags) + "====\n")
    shutil.copy(HERE / "RunBudget.tla", folder)
    names = ["AccountedOnce", "NoSessionCap", "WaitAtTotal", "HonorDenial"]
    for fault, name in enumerate([None, *names]):
        config = f"INIT Init\nNEXT Next\nCONSTANT Fault = {fault}\nINVARIANT " + " ".join(names)
        answer = formal._tlc(str(folder), "RunBudget", config)
        if name:
            assert answer["violated"] == name, answer["output"]
            print("Caught", name)
        else:
            assert answer["exitCode"] == 0 and answer["distinct"] > 100, answer["output"]
            print(answer["distinct"], "states,", answer["generated"], "generated")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory() as work:
        prove(Path(work))

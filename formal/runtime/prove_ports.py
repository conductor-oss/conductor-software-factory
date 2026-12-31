"""Check both concurrent launches and the actual implementation's observation relation."""

import itertools
import json
from pathlib import Path
import shutil
import sys
import tempfile

here = Path(__file__).resolve().parent
root = here.parents[1]
sys.path.insert(0, str(root / "workers"))
from common import csf_port, formal

names = """NoWellKnownTestPort UniqueClaims ReadyImpliesOwnedHealthy NoStaleEndpoints
NoForeignTermination NoFalsePass NoPrematureDispatch RestartSafety CancellationSafety""".split()


def replay(work, rows):
    # Project to one listener so even the full trace dump stays within the graph limit.
    (work / "Probe.tla").write_text(r"""---- MODULE Probe ----
EXTENDS Naturals, Observations
VARIABLES phase, attempt, event
Init == /\ phase = "waiting" /\ attempt = 1 /\ event = 0
ProbeEvent(i) ==
  LET row == RowsByIndex[i]
      verdict == IF row[6] THEN "cancel"
                 ELSE IF row[4] \/ row[1] = "foreign" THEN "retry"
                 ELSE IF row[3] THEN "failed"
                 ELSE IF row[5] THEN "retry"
                 ELSE IF row[1] = "owned" /\ row[2] THEN "ready" ELSE "waiting"
  IN /\ phase = "waiting"
     /\ phase' = IF verdict = "retry" /\ attempt = 3 THEN "failed" ELSE verdict
     /\ event' = i /\ UNCHANGED attempt
Advance == /\ phase = "retry" /\ phase' = "waiting"
           /\ attempt' = attempt + 1 /\ event' = 0
Next == (\E i \in DOMAIN RowsByIndex : ProbeEvent(i)) \/ Advance
         \/ (phase \in {"ready","failed","cancel"} /\ phase' = "waiting" /\ attempt' = 1 /\ event' = 0)
====
""")
    out = formal._tlc(str(work), "Probe", "INIT Init\nNEXT Next\n", dump="graph")
    assert out["exitCode"] == 0 and not out.get("tooLarge"), out["output"]
    graph = formal.parse_graph(out["graph"])
    paths = formal.traces(*graph)
    seen = set()
    for path in paths:
        attempt = path["init"]["attempt"]
        for step in path["steps"]:
            after = step["state"]
            event = after["event"]
            if event:
                seen.add(event)
                verdict = csf_port.decision(*rows[event - 1][:-1])
                if verdict == "retry" and attempt == csf_port.ATTEMPTS:
                    verdict = "failed"
                assert after["phase"] == verdict and after["attempt"] == attempt, step
            attempt = after["attempt"]
    assert len(seen) == len(rows)
    print(len(paths), "probe traces replayed,", len(graph[1]), "transitions", flush=True)


def prove(work):
    rows = []
    for case in itertools.product(("owned", "waiting", "foreign"), *([(False, True)] * 5)):
        rows.append([*case, csf_port.decision(*case)])
    body = ",\n".join(
        "<<" + ", ".join(json.dumps(v) if isinstance(v, str) else str(v).upper() for v in row) + ">>"
        for row in rows
    )
    (work / "Observations.tla").write_text("---- MODULE Observations ----\nRows == {" + body + "}\nRowsByIndex == <<" + body + ">>\n====\n")
    replay(work, rows)
    shutil.copy(here / "Ports.tla", work)
    for mutant, expected in enumerate([None, *names]):
        cfg = (
            "SPECIFICATION Spec\n"
            + ("PROPERTY Progress\n" if not mutant else "")
            + f"CONSTANT Mutant = {mutant}\nINVARIANT "
            + " ".join(names)
        )
        result = formal._tlc(str(work), "Ports", cfg)
        if expected:
            assert result["violated"] == expected, result["output"]
            print("Caught", expected, flush=True)
        else:
            assert result["exitCode"] == 0 and result["distinct"] > 100, result["output"]
            print(
                len(rows),
                "observations",
                result["distinct"],
                "states",
                result["generated"],
                "generated",
                flush=True,
            )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization")
    with tempfile.TemporaryDirectory() as folder:
        prove(Path(folder))

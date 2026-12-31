"""Session-side interface. The factory selects the command and the input tree."""
import json
import os
from pathlib import Path
import sys
import time
import uuid


def main(directory, check):
    root = Path(directory)
    token = uuid.uuid4().hex
    request = root / (token + ".json")
    tmp = request.with_suffix(".tmp")
    tmp.write_text(json.dumps(check))
    os.replace(tmp, request)
    reply = request.with_suffix(".result")
    while root.is_dir():
        if reply.exists():
            row = json.loads(reply.read_text())
            if row.get("tierHandoff"):
                print("This coding attempt is closed. Return the failing check and diagnostic. "
                      "The factory will dispatch the correction on the next model tier.")
            elif row.get("repairRequired"):
                print(f"{check}: these inputs already failed ({row['ranOn'][:12]}). "
                      "The test did not run again. Diagnose the failure and change the affected code "
                      "before retrying. If you cannot make a different fix, report the blocker.")
            print(row.get("output") or row.get("outcome"))
            return 0 if row.get("outcome") == "PASS" else 1
        time.sleep(.2)
    print("The implementation session closed before returning a test result.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))

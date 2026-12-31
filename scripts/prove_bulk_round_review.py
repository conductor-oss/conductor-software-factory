"""Exercise bulk review evidence and correction guards against a real disposable Git checkout."""
from pathlib import Path
import json
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workers"))
from common import git, round_review


def prove(root):
    git.ensure_ready(str(root))
    script = ".cc/checks/format.sh"
    target = root / script
    target.parent.mkdir(parents=True)
    target.write_text("sh src/check.sh\nexit 1\n")
    (root / "src").mkdir()
    (root / "src/check.sh").write_text("exit 0\n")
    (root / "src/link.sh").symlink_to(Path(__file__).resolve())
    git.git(str(root), "add", ".")
    rows = [dict(id="format", command="sh " + script, outcome="UNRESOLVED", exitCode=1, output="failed"),
            dict(id="passing", outcome="PASS", exitCode=0, output="passed")]
    reports = [dict(files=["src/link.sh"], item="example")]
    raw, files = round_review.packet(str(root), dict(reuse=dict(checks=rows, reports=reports)))
    packet = json.loads(raw)
    assert packet["measurement"] == rows and packet["reports"] == reports
    assert packet["total"] == 2 and packet["outcomes"] == {"PASS": 1, "UNRESOLVED": 1}
    assert set(files) == {script, "src/check.sh"}
    edit = dict(path=script, firstLine=2, lastLine=2, after="exit 0")
    round_review.apply_edits(str(root), files, [edit])
    assert target.read_text() == "sh src/check.sh\nexit 0\n"
    for bad in (edit, dict(edit, path="src/check.sh"), dict(edit, path="../outside")):
        try:
            round_review.apply_edits(str(root), files, [bad])
        except ValueError:
            continue
        raise AssertionError(bad)
    print("Complete measured rows and reports, referenced source, scoped correction and stale edit rejection verified.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        prove(Path(tmp))

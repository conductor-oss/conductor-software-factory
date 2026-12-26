"""Read an open GitLab merged-results pipeline, then reject unrelated revisions of that same evidence."""
import sys

from common import forge, links


def exercise(url):
    ref = links.parse(url)
    if ref.provider != "gitlab" or ref.kind != "pull":
        raise ValueError("Supply an open GitLab merge request URL")
    project = forge.Project(ref.as_dict())
    pr = project.pull(ref.number)
    pipeline = pr["pipeline"]
    if not pipeline or pipeline["sha"] == pr["headSha"]:
        raise ValueError("This evaluation needs a temporary merge commit")
    rows = project.checks(pr)
    if not rows or rows[0]["link"] != pipeline["web_url"]:
        raise RuntimeError("Missing live pipeline evidence")
    print(ref.url, pr["headSha"], pipeline["id"], len(rows), "checks")
    for field, replacement in [("headSha", "0" * len(pr["headSha"])),
                               ("number", ref.number + 1), ("targetProject", -1)]:
        try:
            project.checks({**pr, field: replacement})
        except links.LinkError as exc:
            if "Cannot bind GitLab pipeline" not in str(exc):
                raise
            print("Rejected mismatched", field)
        else:
            raise RuntimeError(f"Accepted unrelated {field}")


if __name__ == "__main__":
    exercise(sys.argv[1])

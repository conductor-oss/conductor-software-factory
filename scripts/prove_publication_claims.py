"""Live effect checks on one worker domain. The only destination is a local bare Git repository."""
from pathlib import Path
import subprocess
import tempfile

from prove_dispatch import api, cleanup, coder, has_hold, start, watch, worker_domain


def git(work, *args):
    return subprocess.check_output(["git", "-C", str(work), *args], text=True).strip()


def exercise(tmp, domain):
    local, remote = tmp / "local", tmp / "remote.git"
    local.mkdir()
    remote.mkdir()
    git(remote, "init", "-q", "--bare")
    git(local, "init", "-q", "-b", "example")
    (local / "message").write_text("Local publication only\n")
    git(local, "add", "message")
    git(local, "-c", "user.email=eval@example.invalid", "-c", "user.name=Evaluation",
        "commit", "-qm", "Reviewed candidate")
    head = git(local, "rev-parse", "HEAD")
    calls = tmp / "pushes"
    hook = local / ".git/hooks/pre-push"
    hook.write_text('#!/bin/sh\necho started >> "' + str(calls) + '"\n')
    hook.chmod(0o755)
    payload = dict(repoPath=str(local), remoteUrl=str(remote), branch="example",
                   expectedHead=head, setUpstream=False)
    name = "csf_local_effect_claim"
    tasks = [coder._simple("git_push", ref, payload) for ref in ("first", "duplicate")]
    wid = start(dict(name=name, version=1, schemaVersion=2, tasks=tasks), {}, domain)
    try:
        wf = watch(wid, has_hold)
        assert git(remote, "rev-parse", "refs/heads/example") == head
        assert calls.read_text().splitlines() == ["started"]
        assert wf["tasks"][0]["status"] == "COMPLETED" and wf["tasks"][1]["outputData"]["action"] == "held"
        print("One push to the reviewed commit. Duplicate held.")
    finally:
        cleanup(wid, name)

    name = "csf_review_no_checkout"
    task = coder._simple("pr_submit_review", "review", dict(repo="local.invalid", number=4,
                                                            structured=dict(verdict="approve")))
    wid = start(dict(name=name, version=1, schemaVersion=2, tasks=[task]), {}, domain)
    try:
        wf = watch(wid, has_hold)
        assert "Missing reviewed commit" in wf["tasks"][-1]["outputData"]["reason"]
        print("No reviewed commit. Submission held.")
    finally:
        cleanup(wid, name)


if __name__ == "__main__":
    domain = worker_domain.local()
    assert domain and domain in worker_domain.online(api("GET", "/tasks/queue/polldata?taskType=git_push"))
    with tempfile.TemporaryDirectory(prefix="csf-publish-") as temp:
        exercise(Path(temp), domain)

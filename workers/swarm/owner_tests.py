"""Run an owner's requested tests through the same isolated runner as graph acceptance."""
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import threading

from common import capabilities, owner_test_client, permissions
from common.feedback import FeedbackWatcher


class OwnerTests(FeedbackWatcher):
    def configure(self, groups, root, claim):
        self.groups = groups
        self.root = Path(root)
        self.claim = claim
        self.lock = threading.Lock()
        self.handoff = None
        self.awaiting = {}

    def _stopped(self):
        stopped = super()._stopped()
        if stopped or not self.handoff:
            return stopped
        self.interrupted_by = {"key": "coding-tier-handoff", "text": self.handoff["reason"], "by": "harness"}
        return self.interrupted_by

    def serve(self):
        super().serve()
        if not self.lock.acquire(blocking=False):
            return
        try:
            for path in self.root.glob("*.json"):
                if path.is_symlink() or not re.fullmatch("[0-9a-f]{32}",path.stem) or path.stat().st_size > 1024:
                    continue
                reply = path.with_suffix(".result")
                if reply.exists():
                    continue
                try:
                    name = json.loads(path.read_text())
                    group = self.groups[name]
                    pending = self.awaiting.get(path)
                    if pending and pending not in permissions.decisions(group["run"]):
                        continue
                    self.awaiting.pop(path, None)
                    row = self.run_check(group)
                except capabilities.RepositoryPermission as exc:
                    if exc.pending:
                        # The requesting process already waits for this file. Leave
                        # it waiting, without preparing the tree on each poll.
                        self.awaiting[path] = permissions.request_id("network", exc.host)
                        continue
                    row = {"outcome": "DEPENDENCY_BLOCKED", "output": str(exc)}
                except (ValueError,KeyError,TypeError,OSError) as exc:
                    row={"outcome":"UNRESOLVED","output":str(exc)}
                with tempfile.NamedTemporaryFile(dir=self.root,mode="w",delete=False) as temporary:
                    json.dump(row,temporary)
                os.replace(temporary.name,reply)
        finally:
            self.lock.release()

    def run_check(self, group):
        from swarm import coder,coder_recovery,measure
        if self.handoff:
            return self.handoff
        run = group["run"]
        owner=group["workstream"]["id"]
        with coder_recovery.record(run, owner) as ledger:
            ticket=ledger.get("issued",{}).get(ledger.get("latest"),{})
            if ticket.get("claim") != self.claim or ledger.get("latest") in ledger.get("releases",{}):
                raise ValueError("The test request belongs to a superseded assignment")
        row, = coder.run_check_group(self.worktree,dict(group,ownerRequest=True),measure._env({},self.worktree),
                                     lambda:bool(self._stop_directive()))
        check, = group["checks"]
        with coder_recovery.record(run, ["owner-tests", self.claim]) as observed:
            observed[check["id"]] = {key: row.get(key) for key in ("ranOn", "command", "outcome")}
        if row.get("outcome") == "ASSERTION_FAILED":
            with coder_recovery.record(run, owner) as ledger:
                ticket = ledger["issued"].get(ledger["latest"], {})
                failure = ticket.get("codingFailure")
                if ticket.get("claim") == self.claim and failure:
                    self.handoff = {**row, "tierHandoff": True, "reason": failure["reason"]}
                    return self.handoff
        if row.get("reused") and row.get("outcome") == "ASSERTION_FAILED":
            # Presentation only. The original diagnostic remains the runner's evidence.
            return {**row, "repairRequired": True}
        return row


def execute(task, callback):
    inputs=task.input_data
    groups=inputs.get("ownerTestGroups")
    if not groups:
        return callback(task)
    work = Path(inputs["worktreePath"]).resolve()
    cache = work / ".cc-cache"
    if cache.resolve() != cache:
        raise ValueError("Unsafe session cache")
    cache.mkdir(exist_ok=True)
    # All supported agent sandboxes share the worktree. Host TMPDIR and the
    # CLI's sandbox TMPDIR can be distinct on macOS.
    with tempfile.TemporaryDirectory(prefix="owner-tests-",dir=cache) as root:
        inputs["ownerTestDirectory"]=root
        # Copy the stdlib-only client into the session's temporary directory.
        # The worker accepts check IDs only. It never executes the session's client.
        client=Path(root,"test.py")
        client.write_bytes(Path(owner_test_client.__file__).read_bytes())
        context=inputs["promptContext"]
        context["unitTests"]={cid:shlex.join(["python3",str(client),root,cid]) for cid in groups}
        result = callback(task)
        from common.execution import record
        with record(inputs["spendRunId"], inputs["feedbackItem"]) as ledger:
            ticket = ledger["issued"].get(ledger["latest"], {})
            failure = ticket.get("codingFailure") if ticket.get("claim") == inputs["claim"] else None
        if failure and (result.output_data or {}).get("status") in ("success", "interrupted", "invalid_response"):
            from common.results import ok
            data = dict(result.output_data)
            data.update(status="test_failed", structured={**(data.get("structured") or {}), "done": False,
                        "summary": failure["reason"], "blockers": [failure["reason"]]}, codingFailure=failure)
            handoff = ok(task, data)
            handoff.logs = list(result.logs or [])
            handoff.log(f"Test {failure['id']} failed. The next coding attempt uses tier {ticket['codingRung'] + 1}.")
            return handoff
        report = (result.output_data or {}).get("structured") or {}
        if (result.output_data or {}).get("status") == "success" and report.get("done") is True:
            missing = outstanding(inputs, groups)
            if missing:
                # The named Conductor check follows this submission. It must certify the
                # same command and revision before release, including when the owner
                # ran the project command directly. Preserve the implementation verdict.
                result.output_data["pendingOwnerChecks"] = missing
        return result


def outstanding(inputs, groups):
    """Only runner observations on the final projected code can close a coding assignment."""
    from common import execution, git
    from swarm import coder
    work = inputs["worktreePath"]
    candidate = git.working_tree(work)
    if not candidate:
        return sorted(groups)
    with execution.record(inputs["spendRunId"], ["owner-tests", inputs["claim"]]) as observed:
        missing = []
        for cid, group in groups.items():
            check, = group["checks"]
            receipt = observed.get(cid, {})
            if (receipt.get("outcome") != "PASS" or receipt.get("command") != check["command"]
                    or receipt.get("ranOn") != coder._project_check_tree(work, group, candidate)):
                missing.append(cid)
    return sorted(missing)

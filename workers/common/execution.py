"""Factory action admission. A Conductor delivery is a request, never a spend grant.

A run stays on one worker domain. Claim before starting the provider or command,
then release the file lock while it runs. Concurrent pollers and replacement
generations see the same claim. A missing reply is deliberately not a fresh job.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
import tempfile

from common import csf_home
from common.results import ok, wait


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@contextmanager
def record(run, name):
    # Keep existing revision receipts readable across an in-flight upgrade.
    root = csf_home.state() / "coder-recovery" / digest(run)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / digest(name)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = path.read_text() if path.exists() else "{}"
        state = json.loads(old)
        yield state
        if state == json.loads(old):
            return
        with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as f:
            json.dump(state, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, path)
        directory = os.open(root, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def decide(flow, observation, history="fresh", gates=()):
    """Pure disposition per obligation. Kept in sync with FactoryDecision.tla."""
    if "unknownEffect" in gates:
        return "reconcileOnly"
    if "cancel" in gates:
        return "stop"
    if observation == "proved":
        return "satisfied"
    if observation == "conflict":
        return "quarantine"
    if observation == "mismatch":
        actions = {"qa": "finding", "review": "draftFinding", "exact": "commandFailed",
                   "chore": "reportUnfinished"}
        if flow in actions:
            return actions[flow]
        action = {"fresh": {"build": "repair", "product": "reviseArtifact"}.get(flow, "hold"),
                  "attempted": "diagnose"}.get(history, "hold")
    elif observation == "prerequisite":
        action = "recover" if history == "fresh" else "hold"
    elif observation == "stale":
        action = "refreshEvidence"
    elif observation == "gap":
        if flow == "exact" or (history == "diagnosed" and flow in ("qa", "chore")):
            return "recordGap"
        action = "diagnose" if history in ("fresh", "attempted") else "hold"
    else:
        return "hold"
    if action != "hold" and "access" in gates:
        return "awaitAccess"
    if action in ("repair", "diagnose", "reviseArtifact") and "budget" in gates:
        return "awaitBudget"
    return action


def held(task, reason, *, action="held"):
    return wait(task, 15, {"action": action, "reason": reason, "progress": reason,
                           "accepted": False, "again": False}, [reason])


def invalid_packet(data):
    """Only a confirmed, tool-free rejection may authorize a data-only correction."""
    execution = data.get("execution") or {}
    return (data.get("status") == "invalid_response" and execution.get("direct") is True
            and execution.get("packetOnly") is True and data.get("agentCompleted") is False
            and data.get("filesChangedTotal") == 0 and not data.get("fileChanges")
            and not data.get("filesChanged") and not data.get("structured")
            and all(not (t.get("tools") or t.get("commands")) for t in data.get("turns") or []))


class Dispatch:
    """An execution, scoped to the logical assignment rather than the poll id."""

    def __init__(self, task, purpose, obligation, inputs, *, run=None):
        self.task = task
        self.run = run or task.workflow_instance_id
        self.key = ["dispatch", purpose, obligation, digest(inputs)]
        self.ref = str(task.reference_task_name or "")
        self.delivery = [task.workflow_instance_id, self.ref, int(task.iteration or 0)]

    def _prior_rejection(self, state):
        # Run 8a82b324. Older workers left even a rejected direct reply as an
        # outstanding claim. Require Conductor's own terminal record for that
        # exact attempt. A missing record, a timeout or a tool call stays held.
        prior = state["started"]
        if (self.key[1] != "agent" or state.get("delivery") != self.delivery or state.get("corrected")
                or prior != getattr(self.task, "retried_task_id", None) or prior == self.task.task_id):
            return None
        from common.conductor_config import api
        from urllib.parse import quote
        try:
            attempt = api("GET", "/tasks/" + quote(prior, safe=""))
        except (OSError, ValueError):
            return None
        if (self.task.input_data.get("templateKey") in ("swarm_coder_section","swarm_coder_decision","swarm_coder_item_review")
                and isinstance(attempt,dict) and attempt.get("taskId")==prior and attempt.get("status")=="FAILED"
                and attempt.get("taskType")=="coding_agent"
                and [attempt.get("workflowInstanceId"),attempt.get("referenceTaskName"),attempt.get("iteration") or 0] == self.delivery
                and "400 Schemas contains too many optional parameters" in str(attempt.get("reasonForIncompletion"))
                and not (attempt.get("outputData") or {}).get("structured")):
            return "Provider rejected the structured-output grammar before inference. Use the supported schema representation."
        if (isinstance(attempt, dict) and attempt.get("taskId") == prior
                and attempt.get("taskType") == "coding_agent" and attempt.get("status") == "FAILED"
                and [attempt.get("workflowInstanceId"), attempt.get("referenceTaskName"),
                     attempt.get("iteration") or 0] == self.delivery
                and invalid_packet(attempt.get("outputData") or {})):
            return str(attempt.get("reasonForIncompletion") or "Invalid structured output")[:1200]
        return None

    def begin(self, *, reuse_completed=False):
        with record(self.run, self.key) as state:
            if "output" in state:
                if state["delivery"] != self.delivery and not reuse_completed:
                    return held(self.task, "No progress. This assignment already completed on these inputs.")
                return ok(self.task, {**state["output"], "reused": "dispatch receipt",
                                      "costUsd": 0.0, "cost_usd": 0.0})
            if state.get("started") and self._starter_gone(state):
                # The generation that started this operation has ended, and the
                # orphan sweep handed its task to this one. Waiting for a receipt
                # from a process that no longer exists held f31b20d6's plan forever.
                state.pop("started")
            if state.get("started"):
                rejected = self._prior_rejection(state)
                if not rejected:
                    return held(self.task, "Operation already started. Await its receipt before retrying.",
                                action=decide("build", "gap", gates={"unknownEffect"}))
                state.update(corrected=True, correction=rejected)
            if state.get("delivery") and state["delivery"] != self.delivery:
                return held(self.task, "A pending assignment owns this action.")
            if state.get("exhausted"):
                return held(self.task, state["exhausted"])
            if state.get("correction"):
                self.task.output_data = {**(self.task.output_data or {}), "planCorrection": state["correction"]}
            state.update(started=self.task.task_id, delivery=self.delivery,
                         generation=str(getattr(self.task, "worker_id", "") or ""))
        return None

    def _starter_gone(self, state):
        """Apply the orphan sweep's rule (common.orphans) to the starting generation.

        A live generation can see its own session SCHEDULED between progress
        reports, and a draining predecessor still finishes its tasks: both hold.
        """
        from common import orphans
        mine = str(getattr(self.task, "worker_id", "") or "").split("/")
        if len(mine) < 3 or not mine[1].isdigit():
            return False
        owner = str(state.get("generation") or "")
        if owner:
            parts = owner.split("/")
            return (owner != "/".join(mine) and parts[0] == mine[0] and len(parts) >= 3 and parts[2].isdigit()
                    and not orphans._pid_alive(int(parts[2])))
        # Receipts written before generations were recorded name no process.
        # One written before this generation started belongs to an earlier one,
        # which a restart has ended. Only a source reload can leave such an
        # earlier generation draining; this rule covers just those older receipts.
        path = csf_home.state() / "coder-recovery" / digest(self.run) / digest(self.key)
        try:
            return path.stat().st_mtime * 1000 < int(mine[1])
        except OSError:
            return False

    def finish(self, result):
        from conductor.client.http.models.task_result_status import TaskResultStatus
        data = result.output_data or {}
        with record(self.run, self.key) as state:
            if state.get("started") != self.task.task_id:
                return held(self.task, "Dispatch ownership changed. Await reconciliation.")
            if result.status == TaskResultStatus.COMPLETED:
                state["output"] = data
            elif result.status == TaskResultStatus.IN_PROGRESS:
                # Funding, access or provider waits resume this same operation.
                # A second malformed answer is no evidence for another paid correction.
                if data.get("planCorrection"):
                    if state.get("corrected"):
                        state["exhausted"] = "No progress after structured correction. " + str(data["planCorrection"])[:600]
                        result = held(self.task, state["exhausted"])
                    state.update(corrected=True, correction=data["planCorrection"])
            else:
                # Never convert a failure with uncertain side effects into a resend.
                return result
            state.pop("started")
        return result


def agent_dispatch(task):
    """Cover both direct completions and SDK sessions before backend selection."""
    i = task.input_data or {}
    role = str(i.get("templateKey") or i.get("modelRole") or "agent")
    ref = re.sub(r"__[0-9]+$", "", str(task.reference_task_name or ""))
    item = i.get("feedbackItem") or ref
    ctx = i.get("promptContext") or {}
    # The graph may carry a round clock, a new worktree or a different model.
    # None constitutes new work. Keep scoped evidence, assignments and requests.
    if isinstance(ctx, dict):
        ctx = {k: v for k, v in ctx.items() if k not in (
            "round", "spentUsd", "ceilingUsd", "maxRounds", "maxRung", "ladder", "history")}
    reuse = i["reuse"] if isinstance(i.get("reuse"), dict) else {}
    path = i.get("promptPath")
    if path:
        from common import prompt_files
        # The prompt store embeds the checkout path, which is not an obligation.
        path = prompt_files.load(path)[0] or path
    evidence = [ctx, i.get("prompt"), path, i.get("schema"), reuse.get("tree")]
    if role in ("component_plan_and_build", "component_chore"):
        # A pass or round can get what the last one got, when that changed nothing. It is still a new attempt, at a
        # higher effort. The loops bound how many there are. Held, it would wait forever. Only a retry is the same.
        evidence.append([task.workflow_instance_id, int(task.iteration or 0)])
    return Dispatch(task, "agent", [role, item], evidence, run=i.get("spendRunId") or task.workflow_instance_id)


def publish(task, purpose, operation):
    """A replacement delivery cannot resend an unacknowledged publication."""
    i = task.input_data or {}
    target = i.get("target") or {}
    destination = [target.get("host"), target.get("slug"), target.get("number"),
                   i.get("destinationBranch") or i.get("branch"), i.get("remoteUrl") or i.get("remote")]
    dispatch = Dispatch(task, purpose, destination, i.get("expectedHead") or i.get("head"))
    prior = dispatch.begin()
    if prior is not None:
        return prior
    return dispatch.finish(operation(task))

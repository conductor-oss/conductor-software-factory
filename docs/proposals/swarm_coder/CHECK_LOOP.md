# Who fixes a failed check?

**Proposed contract for `swarm_coder`.** The [local check loop](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/CheckLoop.tla)
and [review loop](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/ReviewLoop.tla) model decisions within a workstream
and across architect revisions. The changes described here have not been activated in the workers.

**A requirement stays open until the runner proves it on the candidate being delivered.**
Each open requirement has an owner, a next action and a way to tell when that action can start.
A repair report schedules verification. Only evidence can close the requirement.

The [factory execution proposal](../FACTORY_EXECUTION.md) extends this contract to all
five workflows. It specifies which decisions belong to the engine and how to account for
competing claims, conflicting receipts, uncertain external actions and cancellation.
This document specializes it for Build. A confirmed defect can authorize a Build repair.
A standalone QA or PR Review finding cannot.

## What drives the loop today

| Decision | Source of authority |
|---|---|
| What behavior matters? | The request, retained requirements and existing checks inform the [architect's plan](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/defaults/prompts/swarm_coder_plan.md). The architect specifies scenarios, commands, targets, dependencies and ownership. The workstream writes the code and executable tests. |
| What must run? | [Authoring](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/tasks.py) merges the plan with retained checks in `.cc/checks.json` and records the planned obligations. [Plan validation and compilation](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/coder.py) check assignments, select commands and create visible `check_run` tasks. |
| When does it run? | Conductor schedules the owner's checks after implementation and required preparation. Independent branches proceed concurrently. Integration is a workstream only when the plan requires interaction between components. |
| Who gets a failure? | [Release](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/coder_recovery.py) validates evidence and selects a repair, recovery, hold or acceptance. The compiled loop repeats on `again` or `recover`. A hold keeps the release task in progress. |
| What can ship? | The [revision](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/swarm/coder.py) collects evidence for the combined tree. The [parent](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/workflows/swarm_coder.json) requires green evidence and an accepting architect verdict with no corrections. Git handoff checks the candidate again. Publication and CI retain their own requirements. |

Keep this graph. The weakness is the evidence used to make its decisions.
[Classification](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/check_outcomes.py) can treat a failed setup hook as a product
defect or a skipped suite as a pass. A tree hash can change after an irrelevant edit and stay
unchanged when a missing library becomes available. The [existing recovery model](../../WORKSTREAM_RECOVERY.md)
assumes the classifications and effective input identities are sound.

## Proposed decision rule

```mermaid
flowchart TD
    P[Architect assigns a requirement and check] --> W[Owner implements and writes tests]
    W --> C[Conductor runs affected checks]
    C --> E{What does current evidence prove?}
    E -->|Every required target passed| A[Release dependents]
    E -->|New confirmed defect| F[Owner fixes the demonstrated behavior]
    F -->|Affected input changed| C
    F -->|No relevant change| D[Diagnose the unresolved cause]
    E -->|Repeated defect or uncertain result| D
    E -->|Known prerequisite failure| H[Harness restores the prerequisite]
    D -->|Corrected check or new discriminating case| C
    D -->|Specific dependency identified| H
    D -->|No authorized action available| B[Record owner and wake condition]
    H -->|Readiness verified| C
    H -->|Waiting for access or readiness| B
    B -->|Verified change| C
    A --> R[After the graph completes, architect reviews evidence once]
    R -->|Finding| V{Compare with prior findings and evidence}
    V -->|New case to verify| C
    V -->|Confirmed new defect| F
    V -->|Repeated or unsupported| D
    V -->|No progress after diagnosis| B
    R -->|Approved and evidence still current| G[Git handoff]
```

The arrows describe decisions inside the existing graph. They add no workflow level, whole-project
verification pass, per-item review session or human approval step. A new case requires the architect
to specify the gap and the owner to supply any missing test before the check runs.

### 1. Freeze the obligation before implementation

For each build requirement record its stable ID, expected observable behavior, required cases,
check kind, selector, allowed inputs, prerequisites and one accountable owner. Assign each check
exactly once. The architect can describe a scenario without writing executable test code.
A follow-up retains unaffected obligations. The owner may implement tests but cannot silently
change the expected behavior, delete a required case or narrow a selector to make a failure disappear.

A correction to an invalid test must preserve the requirement, identify its replacement and
explain the mistake. Record the original failure and require new proof. A changed requirement
needs an authorized scope change. A reviewer who finds missing coverage names the concrete
counterexample. Add or correct the check, then run it before treating the gap as a code defect.
Do not make a preliminary failing test mandatory for every new implementation.

Once a case demonstrates a defect, bind its expected result and test definition to the repair.
The next receipt must show that same case passing on the corrected candidate. If the definition
changes, route it for check review before crediting the fix. The architect must be able to
identify the assertion that distinguishes the expected behavior from the counterexample.
A weaker assertion or a narrower suite cannot discharge the old failure.

### 2. Establish what actually ran

Let `R(w)` be the required cases of workstream `w`. A runner receipt binds the obligation, case,
selector, check definition, tested inputs, prerequisite outputs, attempt and runner to the observed
phase, execution status, expected and actual behavior, and process result. A trusted runner adapter
writes it. The [QA charter runner](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/qa_live.py) already uses an attempt-bound
receipt. A log excerpt is diagnostic context.

For one required test case, let `bound` mean a single consistent current observation after
deduplicating identical deliveries. Let `executed` mean the selected case reached its required
comparison. Setup and teardown must be accounted for separately.

```text
pass(c)    = bound(c) ∧ executed(c) ∧ expected behavior observed ∧ consistent success
defect(c)  = bound(c) ∧ executed(c) ∧ demonstrated mismatch ∧ consistent failure
gap(c)     = ¬pass(c) ∧ ¬defect(c)
gaps(w)    = { c ∈ R(w) | gap(c) } ∪ unresolved prerequisites and runner errors
failed(w)  = { c ∈ R(w) | defect(c) }
accept(w)  = reportComplete(w) ∧ R(w) ≠ ∅ ∧ gaps(w) = ∅ ∧ failed(w) = ∅
ready(w)   = every declared producer has current accepted evidence for the inputs consumed
```

For a multi-case command validate the process status against the complete result. A failing
sibling does not erase a valid pass. A setup failure, teardown error, cancellation, skip,
empty selection, contradictory result, missing receipt or unknown runner cannot prove a test
passed. Route ambiguous observations for diagnosis. An unsupported adapter must identify what
evidence is missing. Never guess from an error string.

A build, static check, smoke test or formal proof has its own declared success condition.
For example, a required build can prove success with the correct produced artifacts and a
successful invocation. A source diagnostic tied to that build can demonstrate a compile defect.
A compiler failing to start cannot. Do not require test counts from a compiler.

### 3. Make every unresolved outcome actionable

Apply these rules in order after collecting this owner's required results. Record every reason
and owner when several problems occur together. Retain unaffected valid results.

| Evidence | Required action | What permits the next transition |
|---|---|---|
| Missing work report, interrupted execution or ambiguous provider outcome | Reconcile the original dispatch and its durable receipt. | Resume the existing assignment or account for it before starting another. |
| Missing dependency, service, tool, grant or build output | The harness repairs the prerequisite once for its consumers. Use the existing permission and budget paths. | A successful readiness probe in the actual execution environment or verified prerequisite output schedules the affected checks. A grant alone cannot prove readiness. |
| Missing, invalid, stale or skipped test | The check owner corrects discovery, fixture or selector. Reuse the completed implementation for a stale result. | Run the required target against the corrected inputs. A missing proof alone authorizes no implementation session. |
| Confirmed defect and a blocker together | Keep both. Resolve the blocker first for this owner. | Reconcile the combined current results and route any remaining defect. Independent workstreams continue. |
| Fresh confirmed defect with no gaps | Dispatch the responsible implementer with the exact case, inputs, mismatch, earlier attempts and permitted files. | Recheck after an affected change. A report saying “fixed” has no authority to close it. |
| Same failure after an ineffective repair | Request one focused diagnosis for this evidence through the existing recovery path. Inspect the test and its premise, the responsible component and previous attempted remedy. | A corrected check, newly demonstrated cause or distinct counterexample can advance the work. A new description of the same failure cannot. |
| No eligible action remains | Keep a visible, durable blocked obligation with its owner, impediment, last attempt and concrete event to watch. | Reconcile readiness or evidence on callbacks without spending on a model. Notify the supervisor of missing recovery paths. A timer alone grants no repair. |
| All cases proved and work report complete | Accept this owner and enable eligible consumers. | Revalidate evidence identities at the combined candidate and handoff. |

A deterministic correction takes precedence over diagnosis by an agent. A diagnosis that
cannot resolve a local ownership or planning issue must return a scoped correction to the
architect through the recovery path. The final graph review is downstream of the hold and
cannot be the only way to resolve it. A hold without a named owner and observable next event
is itself a recovery defect.

### 4. Separate a reason to check from a reason to pay

- **Recheck** when the tested source, check, selector, prerequisite output, runner or access
  relevant to execution changes. Detect readiness independently of Git. If impact is uncertain,
  recheck the affected target before authorizing further coding.
- **Repair** only a demonstrated, currently unblocked defect. Identify the action by run,
  stable obligation, action kind and the demonstrated remaining defects. Use stable case and
  causal evidence, excluding timestamps, arbitrary text, source hashes and attempt numbers.
  A distinct validated cause or a newly isolated failing case may change the action. Reassigning
  the same defect, changing models, rewording a prompt or renaming an item cannot reset it.
- **Claim** a paid action atomically before dispatch. Redelivery, restart and replan consult
  the same record. Reconcile uncertain remote execution before spending again. Never infer a
  fresh paid action from missing output. Apply the same progress requirement to repeated invalid
  planning and review answers. Preserve the single run budget.
- **Revalidate** the required set and evidence against the delivered tree. Invalidate only
  affected proofs. Review the evidence in bulk without rerunning tests. A green chart cannot
  compensate for a missing requirement. CI and separate QA evidence retain their own scope.

For example, when cases A and B fail, the owner receives both. If A passes after the patch
and B fails, B alone is eligible for a focused repair. If B fails identically again, the
next action is diagnosis. If the owner only changes a comment, that change cannot purchase
another repair. A previously seen set of failures retains its history even if it recurs later.

### 5. Stop a reviewer from repeatedly reopening the same issue

The current parent repeats while `delivered` is false. A rejected review can therefore create
another revision even when nothing useful has changed. Apply the following decision **before**
compiling a correction or paying for another review. A rejected verdict never grants another
round by itself.

1. **Identify the finding.** Link it to a stable requirement and a specific failing case or
   missing observation. Preserve its history across the run, including local attempts, earlier
   revisions, workstream transfers, restarts and retries. New prose, ticket IDs, file hashes or
   model choices cannot create a new finding. An ambiguous match needs diagnosis.
2. **Verify the claim.** Reuse current evidence or run the focused check. If a reviewer
   challenges a passing case, reconcile the alleged counterexample against the requirement.
   An unsupported assertion cannot authorize coding. A finding may be ruled out only with
   recorded evidence that addresses the actual objection.
3. **Repair, then test.** An unclaimed demonstrated defect authorizes one targeted repair
   for that evidence. A local repair already spent on the defect counts. If the same failure
   remains, route it to one focused diagnosis. Include prior attempts and their results.
   Never send the same assignment around the graph under a new name.
4. **Stop on no progress.** If diagnosis provides no new verifiable route, record
   `Blocked — no progress` on the board. Show the owner, failed case, attempted remedies,
   remaining evidence gap and wake condition. Notify the supervisor. Stop automatic coding,
   diagnosis, review and replanning for this finding. Keep independent branches eligible.
   Do not mark the run delivered or spend its remaining budget waiting.
5. **Resume on evidence.** A corrected input, verified prerequisite or concrete new
   counterexample wakes the affected check. A wake-up alone grants no coding session.
   A different underlying defect needs independent evidence. A genuinely new requirement
   needs authorized scope. Adding budget alone does not reset an exhausted action.

Keep a durable record of every issued action and resolution. A current pass or supported
dismissal closes a finding. A full review can recur only when the findings have been resolved
and the candidate is eligible again. Multiple findings can be resolved in parallel and
submitted together in one review. If no correction is eligible, the existing recovery path
must hold the open finding without starting another empty revision. An invalid verdict
cannot bypass this rule by repeatedly requesting a new model response.

For example, if fixing A breaks B and fixing B breaks A, the second appearance of A
retains its repair history. Diagnose the interaction and require a check covering both.
If the diagnosis yields no new evidence, hold the affected work. Checking only the previous
round would miss this cycle.

For a fixed set of findings and demonstrated causes, each paid repair or diagnosis consumes
a distinct action. Each additional full review requires a verified resolution since the prior
review. With no further external changes, these actions are finite. This is a progress rule.
The total run budget still governs genuinely new work. There is no global turn or round cap.

## Guarantees and limits

**Safety.** A failure stays open until current passing evidence replaces it. A dependent needs
every relevant producer's acceptance. Handoff requires all obligations accounted for on the
same candidate, accepted work, and a matching architect approval. Invalidate approval if the
candidate changes. A denial, cancellation or exhausted budget cannot create a pass.

**Progress.** With fair task scheduling, available funding and permissions, and responsive owners
and runners, a fresh demonstrated defect must receive a repair attempt. A changed candidate
must reach verification. A recorded recovery must wake its check. With finitely many distinct
actions and changes, work must settle at acceptance or an explicit hold. If recovery occurs,
the fixes satisfy the contract and the candidate stabilizes, the affected checks can close.
No scheduler can guarantee an arbitrary agent will produce a correct fix, an unavailable
service will return, or the original tests cover every user requirement.

**Scope.** The build loop covers implementation, optional integration and follow-ups regardless
of entry point. Standalone QA remains read-only and reports findings. Other workflows inherit
the ownership and duplicate-spend requirements where they issue work. Each retains its own
acceptance contract. Proving a build model does not certify those workflows.

## How to verify the proposal

Run `make prove-recovery` from the repository root. The three Build models below run alongside
the [factory decision, receipt and effect models](../FACTORY_EXECUTION.md) and the existing
routing, scheduling and claim checks.

| Model | Bound and properties |
|---|---|
| [CheckEvidence](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/CheckEvidence.tla) | Enumerates 960 combinations of binding, phase, execution, comparison, exit status and misleading log text for one required case. Only matching, executed comparisons can pass or justify repair. |
| [CheckLoop](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/CheckLoop.tla) | Two required cases, one defect identity per case, a completed report, funding and access. Arbitrary modeled outcomes can repeat after an edit. One external event can restore readiness or invalidate a pass. Checks safety, eventual routing, rechecking and settlement under weak fairness. |
| [ReviewLoop](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/recovery/ReviewLoop.tla) | Two stable findings, one active at a time, one cause each, and at most one external recovery. Explores repeated rejection, A → B → A, an unproven objection, a successful fix and recovery from a hold. Checks that claims survive a restart, reviews require progress, and persistent failures stop without handoff. |
| Constructive progress cases | In one world each change fixes one of two cases. Handoff must follow two repairs. In another world the prerequisite returns and the next check passes. Handoff must follow without a paid repair. These are environment assumptions, never attempt limits. |

The models consume adapter fields and assume correct identification of recurring findings.
They do not establish that a runner emitted truthful fields,
that a test asserts the right behavior, or that a remote provider charged exactly once.
The two-case model projects all other obligations and review gates as satisfied. It does not
model arbitrary concurrent revisions or every possible cause of a failure.

Before rollout, compare the same live executions on both sides of the change. Include Python
setup errors, Node hook failures, misleading output, all skipped cases, genuine failures,
partial repairs, identical failures after unrelated edits, externally restored prerequisites,
mixed evidence, duplicate delivery, restart, reworded objections, A → B → A, a stale
handoff and a real multi-owner build through
integration and delivery. Record case IDs, actual checks, paid actions, board states, input
versions and final verdicts. Require a real failing target to pass after repair and a still-failing
target to prevent delivery. Exercise other affected runners and workflows separately.

# QA evidence and verdicts

This is the contract for the [QA workflow](QA.md). The TLA+ models define the target behavior.
Use the live checks below to establish which properties a release actually satisfies.

A QA pass means every required check has valid evidence that it passed on the selected target.
Completing a workflow, finishing a charter and passing QA are three separate facts.

The [factory execution proposal](proposals/FACTORY_EXECUTION.md) covers shared readiness,
ownership, claims and recovery. The verdict and coverage rules below remain specific to QA.

## Regression to prevent

A CLI run finished all five charters. Six tests produced 18 ledger entries across seven versions.
One test passed. Five printed failure evidence and exited 1. Measurement classified all five as
unrunnable. The lead reported five defects, yet the published report said QA passed, included
zero findings and kept only the passing test. A reviewer also returned two test IDs with
filenames appended. Both decisions disappeared at the exact-ID lookup.

The new contract rules out that pass. Some observations may expose genuine defects and others
may rest on unsupported assumptions. The harness must preserve each observation and its source
until that distinction is settled.

## State and identity

| Symbol | Durable value |
|---|---|
| `P` | A sealed plan revision with target, suite selection, exclusions, requirements, evidence sources, charter owners, dependencies and verification policy |
| `R` | All required checks in `P`, including uncovered requirements and explicitly promised checks |
| `S` | Prepared input identity covering the tested tree, restored harness, build recipe, locked dependencies, toolchain and relevant environment |
| `K` | Execution identity covering `S`, stable test ID, test and helper contents, normalized command and selector, fixtures, mode, baseline, target generation and isolation scope |
| `A` | Attempt identity covering `K`, purpose, reason and authorized sample index |
| `E[A]` | Immutable runner receipt and evidence references for one attempt |
| `D[r]` | Decision for required check `r`, linked to its requirement, current keys, attempts, citations and any review |

Use opaque stable IDs in submissions, receipts, reviews, rulings and reports. Keep labels,
filenames and display text separate. Reject unknown, duplicate, stale or decorated IDs against
the supplied ID set. Return the affected entries for correction without rerunning tests or
dropping other decisions. A requirement can need several checks. One execution can cover
several obligations only when each has an explicit mapping to an observed assertion.

Seal the approved scope before execution. A new requirement or test revision creates a
versioned change with its reason and predecessor. Keep earlier evidence addressable.
A charter cannot shrink its obligations by omitting a test, editing a title or declaring itself
done. Verified exclusions need a reason and a scope record. An empty manifest, unavailable
checkout or failed diff never proves an empty change.

## Execution protocol

1. **Plan once.** The planner consumes the scope, changed behavior, existing receipts and
   runnable recipe together. Validate IDs, coverage and dependencies before fan-out.
   Correct malformed fields in place. A formatting retry cannot start a second graph.
   Reuse matching build evidence for shared obligations. The plan must explicitly resolve any
   overlap between a workspace suite and its component tests.
2. **Prepare once per valid `S`.** One producer publishes an immutable snapshot and a manifest
   with executable paths, working directory, runner, QA kit, platform, services, health checks
   and configuration. A provided target or a source-only run still needs a verified manifest.
   Use `csf-port` for local listeners and the shared startup policy. Independent checks can use
   their own prepared inputs. A failed producer blocks only its dependents.
3. **Claim before launch.** Live harness, kept-test and end-of-round requests
   use the same atomic claim for `A`. Only the winner may launch. Others attach or consume
   the receipt. A manifest declaration alone supplies no evidence. Dispatch independent keys
   through Conductor as soon as dependencies and resources allow. No tester repeats setup or
   searches the machine to discover the runner. A tester submits a script. Only worker launches
   create authoritative receipts outside the checkout. Manual reproductions remain diagnostic.
4. **Record before acknowledging completion.** Bind evidence to `A`. Replaying the same
   receipt is idempotent. Conflicting receipts produce a visible gap. Store each version and
   attempt separately. A late result for an older version cannot replace a current result.
5. **Recover without blind execution.** On redelivery, check the durable claim, process and
   receipt. Reattach to a running attempt or recover a completed one. An uncertain launch
   remains unresolved until reconciled. Expiry of a lease alone cannot authorize a second
   launch. A new attempt requires an explicit reason, such as a recovered prerequisite,
   declared confirmation or planned performance sample. Preserve the earlier record.
   Budget and permissions continue to use the existing run policy.
6. **Review evidence in bulk.** Determine straightforward outcomes from the full packet.
   Open targeted investigation only for a disputed expectation, conflicting evidence,
   an ambiguous cause or a suspected invalid test. A missing receipt goes to recovery.
   A planner hypothesis cannot certify itself. Require a cited independent contract for a
   confirmed defect. Reviewers can refute a test with reasons, but its obligation remains
   uncovered until a valid replacement or authorized scope change settles it.
7. **Publish one decision.** Freeze the report revision before downstream use. Derive the
   workflow output, board, console, committed files, exports, fix actions and retrospective
   from it. Redelivery resumes publication of the same revision. A missing or conflicting
   projection cannot be represented as a successful delivery.

## Evidence rules

The runner owns identity, lifecycle, exit status and artifact binding. The test adapter supplies
a typed observation. For example, a test that observes a product hanging within a bounded
scenario can complete with an assertion. Killing the test runner before it reports leaves a gap.

| Finished and bound receipt | Interpretation |
|---|---|
| Explicit success with matching success exit | `pass` |
| A reached assertion with expected and observed behavior and matching failure exit | `assertion` |
| Startup failure, invalid selector, denial, dependency error, runner crash or cancellation | `unknown` with cause and recovery owner |
| Missing, conflicting, untyped, wrong-version or mismatched receipt | `unknown` with preserved diagnostics |

The modeled adapter normalizes success and assertion exits to 0 and 1. Adapters for other
languages must establish the equivalent semantics. The text `FAILED:` alone proves nothing
about whether an assertion ran. An arbitrary exception, a missing executable and a real
assertion can all produce exit 1. Preserve legacy observations for review without silently
promoting them to a pass or a confirmed defect.

[QAPolicy.tla](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/qa/QAPolicy.tla) defines `Normalize`, `Fact` and `Verdict`.
Fold the current authorized observations for a check, retaining all attempts for audit.
A verified recovery may supersede a non-execution record. A rerun can never erase a valid
failure on the same key.

| Evidence | Decision | Counts as finding | Coverage gap |
|---|---|---|---|
| Only valid passes | passed | No | No |
| Only supported assertion failures | confirmed | Yes | No |
| Both pass and supported failure | intermittent | Yes | No |
| Supported failure and unresolved required evidence | partial | Yes | Yes |
| Contested assertion awaiting a ruling | disputed | Yes, marked disputed | Yes |
| Missing, blocked, unverified or refuted without replacement | gap | No | Yes |

## Publication invariants

Let `F` be the IDs with a finding and `G` the IDs with a coverage gap. The following cases
are ordered. Every report includes `F` and `G` even when one is empty.

| Condition | Published verdict | Complete |
|---|---|---|
| Verified empty change range and `R = ∅` | `NO_CHANGES` | Yes |
| `F ≠ ∅` | `QA_FINDINGS` | Exactly when `G = ∅` |
| `R ≠ ∅` and `∀ r ∈ R : D[r] = passed` | `QA_PASSED` | Yes |
| Otherwise | `QA_INCOMPLETE` | No |

A board item may finish its investigation while coverage remains incomplete. A suite pass
cannot mask a single missing obligation. Grouping findings by cause must preserve every
test ID. Decisions marked passed, confirmed or intermittent remain in the regression registry.
Preserve disputed and partial records for follow-up. Only a verified complete revision can
supply product learning candidates. Block promotion on contradictions, and keep operational
diagnostics separate. Existing learning review and promotion rules still apply.

## How to verify

Run `make prove-qa` with the repository's Python environment and Java. The proof uses the
shared TLC runner and its cached tools. It does not start agents or change workflow state.

| Executable model | Bound and obligations |
|---|---|
| [QAExecution](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/qa/QAExecution.tla) | Two independent keys, two competing callers, one shared preparation, 64 input envelopes and one optional policy requiring a confirmation on a failed primary. Checks evidence typing, single ownership, preparation, independent dispatch, version isolation and preservation of failures. |
| [QAReport](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/qa/QAReport.tla) | Two required IDs in one suite, eight evidence classes per ID, three possible rulings, both empty-plan cases and six publication consumers. Checks coverage, selective review, source authority, consistent output, retention and learning eligibility. |
| [QAObserved](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/qa/QAObserved.tla) | A read-only projection of measured IDs from a completed single-round execution that reported `QA_PASSED`. Rejects a pass without positive evidence for every measured ID. |

The two state machines check safety and eventual completion under weak fairness. The model
assumes an enabled step eventually runs and that each attempt can be resolved to evidence or
an explicit gap. A worker restart that preserves durable state is a stuttering step. These
bounds do not prove physical exactly-once execution after an ambiguous crash, eventual
permission grants, accurate product requirements or production conformance.

[The proof runner](https://github.com/conductor-oss/conductor-software-factory/blob/main/formal/qa/prove.py) injects faults into the transitions and requires the
named invariant to fail for each. A parser error or unrelated failing invariant cannot satisfy
that check. To audit an existing run, configure the usual Conductor connection and run

```sh
.venv-ci/bin/python formal/qa/prove.py --execution "$QA_EXECUTION_ID"
```

The audit returns a nonzero status for a contradiction. It gives legacy runs the benefit of
the doubt on earlier setup errors if a passing receipt exists and no typed assertion failed.
A clean result checks only a necessary condition for the measured IDs. Old histories cannot
prove the full planned denominator, exclusive ownership, version isolation or learning safety.

### Live checks

Run the local evaluation with Node, Git, Chromium and the worker environment available.

```sh
workers/.venv/bin/python formal/qa/live.py
```

It starts real CLI and web applications. It competes for the same test from two processes,
changes a helper and a script, completes versions out of order, interrupts the owner, and
compares the committed report on retry and reassigns only the omitted checks. Five observed
failures of one CLI defect exercise both closed and open investigations. A decorated ID
and an unsupported claim must remain visible without entering a fix request. Browser
probes use dynamically allocated loopback ports.

Run `workers/.venv/bin/python scripts/prove_qa_receipts.py` on the configured domain to check
a forged trial receipt, an empty test, genuine comparisons, a setup error and task redelivery.

On the worker machine with its configured board, inspect finished executions before their
checkouts are collected. The audit reads Conductor, the ledger, attempt files, board and Git.
For a comparison, give each pair in baseline then candidate order.

```sh
workers/.venv/bin/python formal/qa/audit.py "$QA_EXECUTION_ID"
workers/.venv/bin/python formal/qa/audit.py \
  --pair "$BEFORE_1" "$AFTER_1" \
  --pair "$BEFORE_2" "$AFTER_2" \
  --pair "$BEFORE_3" "$AFTER_3"
```

The comparison checks recorded workload and decision identity. Independently verify the
expected results, physical capacity, model routing and cache conditions in the run notes.
A successful comparison alone cannot establish those facts.

## Implementation acceptance

### Performance release gate

Measure from the original QA request through the committed report, including planning, queues,
retries and delivery. Use Conductor timestamps and total run spend. Record concurrent work,
prepared inputs, model IDs, scope, limits, worker resources and cache state for both arms.
Separate cold and reused runs. Use at least three paired runs for a release claim. Reject a
comparison with missing coverage, lost assertions, an unauthorized repeat, incomplete work
or different workloads. Compare the median of paired candidate-to-baseline ratios. Require
both time and spend below 1.0. Report individual samples and the worst regression too.

For the six-check CLI scenario the reference took 1,038 seconds and cost $7.24. Aim for at
most 480 seconds and $4 per run while preserving the six behaviors and investigating the
same defects. These are acceptance targets, never timeouts or session limits. Its incorrect
published verdict makes it a diagnostic baseline only. A release comparison must also
verify expected outcomes independently of the old report.

| Change area | Required live evidence before rollout |
|---|---|
| `common/qa_kit.mjs`, `common/qa_run.py`, `common/check_outcomes.py` | Run success, deliberate application assertion, setup failure and broken script through real adapters. Preserve exactly which condition was observed through live feedback, the ledger and end-of-round measurement. |
| `swarm/qa.py`, `common/qa_live.py`, `swarm/qa_runs.py` | Race a tester and harness, retry the workflow task, interrupt a worker, and complete two test versions out of order. Verify starts, receipts, immutable artifacts and authorized confirmations. Exercise prepared CLI, browser, deployed and source-only targets. |
| `qa_plan`, `qa_work`, `qa_challenge`, `qa_evaluate` | Plan a charter with six promised checks and omit one. Reject acceptance, retain sibling evidence and request only the missing work. Submit a decorated ID and an unsupported expectation. Check that routine results need no further coding session. |
| `common/qa.py`, `swarm/qa.py`, `workflows/qa.json`, console and retrospective | Exercise one pass with five failures, one pass with five gaps, all green, mixed outcomes, confirmed failures with missing coverage and an empty diff. Compare IDs, counts, verdict and completeness across every consumer, the next run's registry and learning candidates. |

Paths in the table are relative to `workers/` except for the console. Exercise the same
contract on SQLite and PostgreSQL. Record execution IDs privately. Compare speed and cost
from request through report on the same tree, model and resources, with identical required
coverage. A faster run that loses an assertion fails this gate.

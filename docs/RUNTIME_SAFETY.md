# Runtime safety model

Run `make prove-runtime` from the repository root with Java, Node and the worker dependencies available.
The first invocation downloads TLC through the same installer as the round and measurement proofs.
The checker uses disposable SQLite storage and an isolated failing installer that records arguments.

## What is checked

The adapter in `formal/runtime/prove.py` runs the production decisions before generating the finite relation
`Observations.Rows`. The TLA+ model in `formal/runtime/Runtime.tla` checks the following invariants with TLC.

| Invariant | Guarantee in the model |
| --- | --- |
| LaunchContract | An observed spawn error, signal or nonzero exit fails. Otherwise an accepted HTTP response establishes readiness. A clean exit without a response continues polling through the last allowed probe. Exhaustion fails. |
| GrantContract | With the installer available, only an authorized missing command reaches the installer. A failed installation creates no lesson. |
| DirectiveContract | A requested advisory requires evidence. A requested stop requires an eligible running session. Neither directive carries the supplied untrusted message. |
| SearchContract | The guarded searches refuse filesystem roots and allow the repository examples. |

Each launch starts with 240 probes. Every completed probe consumes one. Failed and completed launches
can retry. Search, permission and supervisor observations can occur between any two probes. These
events leave the launch state unchanged. TLC exhausts the reachable graph including cycles. It must
also find counterexamples for six mutations of the model, covering premature launch failure, false
readiness, unauthorized installation, false learning, unsafe steering and an unguarded search.

The adapter enumerates all five launcher states crossed with response and final-probe booleans.
It compares JavaScript and Python decisions where both receive the same inputs. Python spawn errors
raise before its loop. It exercises representative command strings, grants, denials, automatic installs,
persisted decisions, supervisor inputs, board delivery and search paths. Equivalent observations collapse
to one transition. The permission and supervisor adapters exercise real board histories. TLC composes
their observed outcomes, without modeling the whole database or every possible history.

## Live reproduction

Set `PLAYWRIGHT_MODULE` to the absolute path of an installed Node Playwright package with Chromium.
Run `.venv-ci/bin/python formal/runtime/live.py`. It installs the two helpers in a temporary directory,
launches real servers, exercises Chromium, checks QA and shared QA, and cleans up its processes.
To reproduce the former failure, set `RUNTIME_SOURCE` to an unmodified checkout and add `--baseline`.

The original runtime model assumes probes return, observed child status is accurate, the URL belongs to this run,
and the execution backend uses its configured hook or PATH. HTTP status below 500 is the existing
transport readiness rule. The scenario still has to assert application behavior. The proof establishes
safety for this finite abstraction. It cannot establish that arbitrary prose is classified correctly,
that arbitrary code cannot enumerate files, that an external service will respond, or that a future
implementation preserves these properties without rerunning the checks.

## Listener ownership and recovery

Run `make prove-ports` for the launch audit, the TLA+ model in `formal/runtime/Ports.tla`,
the production decision replay and live listeners. The independent single-listener model exercises
96 combinations of ownership, HTTP response, exit, collision, deadline and cancellation. TLC produces
the transition graph for replay against the same Python decision used by the JS launch helpers.
The concurrent model covers two clients, three candidate ports, a two-tick startup window and up to
three generations. Each of nine safety invariants must catch its own mutant. Under weak fairness,
both clients eventually reach a terminal state. A terminal state can be failure or cancellation.

The runtime chooses random dynamic ports and leases them locally through handoff. Project checks
and QA use a registry under the writable worktree cache. The harness sets `CSF_PORT_CACHE` for
project commands. Independent worktrees can race, so ownership is checked even after allocation.
The runtime checks listener ownership before probing and again before publishing the URL. A process marker, process-group
membership and recorded start times distinguish a launched child from an unrelated server. Docker
port publications use the scoped project identity. The operating system can change between observations,
so the model assumes accurate process and socket observations. It does not prove OS scheduling,
process visibility inside arbitrary sandboxes, or the correctness of custom scripts.
When the sandbox denies process listings, an active launcher can verify that every listener
belongs to its live child's new process group. That observation expires with the child. It
cannot authorize reuse or cleanup of a stored PID.

App startup has a 120-second deadline and infrastructure startup has a 300-second deadline per attempt.
Probes use two-second timeouts. A slow start reports progress every ten seconds. A collision or
expired startup can trigger at most two new attempts. An application crash or an assertion inside
a running test remains a failure. Explicit chaos operations run outside startup recovery.
The console and externally managed URLs retain their configured addresses.

Additional live checks require Docker, Playwright and the relevant starter toolchains.

- Run `.venv-ci/bin/python formal/runtime/live_ports.py --docker` to force a PostgreSQL publication race.
- Run `python scripts/prove_starter_signin.py --parallel` with Playwright installed for two independent
  browser sessions, each with its own application, PostgreSQL database and Dex issuer.
- Run the browser evaluation above to exercise foreground, background and detached processes.
  A shared launch journal lets a subsequent standalone QA runner detect an interrupted launch.
  To verify a fleet rollout, record the worker domain and task IDs before and after a worker restart
  and confirm that the same Conductor workflow resumes.

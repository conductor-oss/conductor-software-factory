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

The proof assumes probes return, observed child status is accurate, the URL belongs to this run,
and the execution backend uses its configured hook or PATH. HTTP status below 500 is the existing
transport readiness rule. The scenario still has to assert application behavior. The proof establishes
safety for this finite abstraction. It cannot establish that arbitrary prose is classified correctly,
that arbitrary code cannot enumerate files, that an external service will respond, or that a future
implementation preserves these properties without rerunning the checks.

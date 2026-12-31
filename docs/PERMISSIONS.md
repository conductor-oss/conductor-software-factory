# Permissions: what the agents need and are not allowed

## Permissions in the console

Administrators can open **Permissions** in the footer after **Settings**. Search by target,
repository or run and filter by permission type and status. The three views show the factory
defaults, standing repository grants and individual requests across runs.

Under **Factory**, use **Add rule** for a DNS hostname or an executable. Use **Edit** for
existing targets, including protected settings files. A tool grant permits installation of
that executable's package on the worker. Review the target before saving a factory rule.

| Choice | Behavior for new requests in private workflows |
|---|---|
| Granted | Automatically approve this exact target across repositories. |
| Not granted | Decline this request across repositories. |
| Ask each time | Ask once for this target in each run, even with an existing repository grant. |
| Restore default | Remove the override and apply repository approvals and built-in policy again. |

Existing decisions on a run stand. Respond to outstanding requests on the run page.
Repository grants remain scoped to that repository. The worker recognizes a CSF run clone
by its location and local Git origin, and a continuation worktree by its shared Git directory.
The board stores overrides and decisions. Older machine-local grants are still read.

Agent tool entries show the default tool policy. Individual roles may have fewer tools.
These settings control factory requests and supported sandbox host lists. They do not
configure a system firewall, change credentials or open a closed session. Public workers
do not inherit private factory overrides. Project boundaries, Git metadata protection and
per-run budget and round decisions remain enforced.


## Network access during an agent session

Build, Product, QA, Review, Deploy and Chore use the same session entry point. Claude shell
sessions get the [development hosts](https://github.com/conductor-oss/conductor-software-factory/blob/main/workers/common/allowed_domains.py), stack hosts and
run grants by default. An explicit empty domain list disables outbound hosts in the Claude sandbox. A read-only
planner or reviewer with no shell keeps those tool restrictions.

When Claude reports a blocked outbound DNS name, the worker closes the blocked session,
records a network request on the run board and waits for the decision. Check **Waiting for
approval** on the run page. A grant resumes the transcript with its remaining turns and
budget. A denial ends the attempt. Never approve a hostname you do not recognize.
An allowed site that fails DNS, authentication or TLS needs diagnosis on the worker.
A network grant cannot fix a missing credential or authorize a forbidden command.

The Gradle wrapper uses Java networking. For JVM projects the worker uses the JDK to build
a cached adapter that lets Java use Claude's authenticated loopback proxy. The proxy still
enforces the domain list. Codex uses its native workspace network setting. Antigravity uses
the existing network relay. Neither emits Claude's sandbox events.


## When a command needs help

The worker checks its own Docker connection before running daemon commands through the
session relay. If the connection fails, look for **Docker daemon** on the run board. Check
`docker info` as the worker user with the same Docker context. Restore the connection and
leave the request open. The worker detects recovery and runs the waiting command once.
A grant while Docker is still down ends the attempt with a blocker. Client commands such
as `docker --version` and `docker compose config` do not require a running daemon.

A missing wrapped test runner requests its executable automatically. For other tools,
run `require-tool NAME` from an agent shell. Install the executable on the worker's PATH
or use the normal tool approval flow. The worker checks for it before continuing. A
project-local wrapper such as `./gradlew` belongs to the repository.

An install grant covers one requested executable. The worker serializes installs for
the same package and looks for the command again after taking the lock. For example,
Homebrew supplies `mksquashfs` and `unsquashfs` through `squashfs`. Package names
come from the worker's mapping or the requested executable. Installer suggestions
never authorize a different package.

A failed attempt suppresses identical installs on that run while the worker and
installer configuration remain the same. Install the executable on the worker PATH
and retry the command. A different worker environment or corrected package mapping
can use the original grant. A worker that restarts checks for the executable again.

An explicit denial still blocks the session. If installation failed after a grant,
a lead reviewing failed checks can return a structured repair proposal with
`unavailableTools`. The factory skips caching that review. Unchanged checks keep
their measured results and review edits go through measurement. An unresolved
tool cannot pass a final review.

Run `make prove-tools` for the model and the isolated recovery evaluation.
Use `workers/.venv/bin/python scripts/prove_tool_recovery.py --postgres` to repeat
the evaluation on a disposable local PostgreSQL database.

Claude and Antigravity file tools request permission before writing protected agent
settings. A write outside the checkout or into Git metadata stays forbidden. Shell
commands and Codex use their own sandbox controls. A grant cannot expand a task's scope.

Run `make prove-session-network` for paid Claude checks on a temporary board. To exercise
Build, Product, QA, Deploy, item review and read-only PR review tasks on a running local
worker with Docker, set `WORKER_DOMAIN` and run `make prove-session-roles` on that host.
This paid evaluation creates an inline Conductor workflow and checks files in disposable
worktrees. It does not publish a branch or deploy a service.

## The rule

When an agent is refused something it needs and the swarm cannot get there within what it is allowed,
it does not keep trying. It asks, and the run waits for the answer. The approver is a person or another
agent, deciding through one API.

Codex's sandbox kept `.codex/INSTALL.md` read-only. For six rounds the
implementers and the architect agreed on the one-line fix, the sandbox refused every write, and each round
re-issued the same work.

## How a request is decided

1. **The agent reports it.**
   - An implementer that is refused something (a denied write, an unreachable host, a decision outside its
     authority) lists it under `permissions` in its report (`kind`: `write`, `network`, `decision`, `sandbox` or `tool`; the
     harness itself also asks kind `deploy` before a release creates things in your cloud, [DEPLOY.md](DEPLOY.md);
     `target`; `why`) and finishes what it can.
   - `budget`: the harness asks it the moment work waits for money (build, QA and product alike): an item whose
     sessions the money left does not pay for waits at its first step, in its round, and the request names what the
     waiting work lacks (`needUsd`, the amount the console and WhatsApp offer). The rest of the run carries on. A grant
     (**add budget and continue**, `addUsd`; the ceiling is the input plus every grant) or the money an item that
     finished under its reservation gives back starts the waiting work at once, in the same round. **Hand over now**
     (deny) ends the run with what it has. A round waits in this step only when none of its work left can be paid for;
     a budget request no work waits on any more is withdrawn (`answered`). Money is granted for the run only, never
     for the repository. On the last round, or with nothing left to do, it ends without asking. Why not continue an
     ended run: Conductor cannot take up a finished run's round loop again (a rerun from a task inside the loop
     leaves the run RUNNING with nothing scheduled; a rerun from the loop redoes every round, probed 2026-11-27), so
     one run, out of its $60 in round 6 of 8, could only be followed by a new run.
     Money can also be added before a run runs out: **Add budget** on a running run's page (`POST /api/budget/add`,
     `{"run", "usd", "note"}`) records a budget grant at once; work waiting for money starts within seconds, and a
     pending budget request is granted with it.
   - The reviewer fixes a failed check in the program, setup or test. The lead can retire an invalid check
     with a reason. Older runs may contain `harness` notices. They give no permission and settle no failure.
   - `sandbox` reports a restriction in one session, such as denied shared memory or browser IPC.
     The board records the restriction without installing software or requesting a grant. Keep the
     original checks for the harness. Use the browser service for Playwright.
   - `tool` is a command-line tool the work or a check needs and this host lacks (`rg`, `jq`, a CLI); the target is the
     command's name. A `harness` request that says a command is missing ("`rg` on PATH", "ripgrep (`rg`)
     availability") is turned into a `tool` request for that command, so the same tool is asked once. The run waits
     (common/tools.py):
     - if someone installs it, the run sees it on the PATH while it waits (it looks every few seconds) and carries
       on: the request is `answered`, with no click;
     - **Install it for me** (grant) has the harness install it on the run's own worker with Homebrew (`brew install
       <formula>`, the formula known for commands whose package has another name: `rg` is `ripgrep`), check it is on
       the PATH, and record the outcome as `tool_install`; **Always install what this repository needs** does so for every run of the
       repository;
     - **Go on without it** (deny) tells the agents to make the work run without it.

     The installer accepts a single executable name and checks the worker PATH. A failed installation
     records diagnostic evidence only. It cannot waive a check or establish a permanent capability limit.
     Previously generated instructions to drop checks after a failed install are excluded from agent feedback.

     `TOOL_INSTALL=auto` installs a missing tool at once, without asking; a person is asked only when that fails.
     One run's check needed `rg`, its request was a `harness` one, only noted, and the check stayed red for
     rounds while the escalation stood open.

     The harness asks too, wherever it is about to run a command this host lacks. The verification gate does for
     the program a verifier's reproduction runs with (`swarm_gate_reproduce`, by `harness:gate`): the reproduction
     waits for the tool and runs when it is there; only a deny leaves it unrun, and the finding is then in the run's
     follow-ups with that reason. One run's reproduction was `pytest ...` on a host with no pytest: nobody was
     asked, it exited 127, and the run ended FAILED with every check green.
   - **Worker setup** checks each required executable and version after planning. A failed
     probe opens one request per missing prerequisite. **Install and verify** authorizes
     the displayed package on the run's worker. A failed installation or version check
     prompts again with its result. The factory never repeats an installation on a timer.
     A manual prerequisite such as a simulator image offers **Recheck setup**. The worker
     also detects recovery every five seconds. **Go on without it** explicitly declines
     that requirement. A configured permission wait still applies. Old approvals for
     manual host setup do not authorize installation or establish readiness.
   - A `harness` request about Docker is settled by checking this host. If `docker info` answers, the request is
     `answered`, and its note tells the next sessions to use `with-docker` (below). If it does not answer, the
     notice the people watching get carries `docker info`'s own error. One run's Docker request was only
     noted, and the same red went to an agent who could not run it three rounds running.
   - The round review (the architect) judges which requests the work really needs and returns those under
     `permissions`. The architect is the first tie-breaker.
2. **`swarm_permissions`** runs after the round's decision and settles each request, in order, by:
   1. **The run's own history:** a request decided earlier on the run is never asked again.
   2. **Factory rules** for the exact target, then **the repository’s standing grants**. an approver chose "always allow in this repository" on an
      earlier run. The shared board stores them. Older files under `~/.csf/permissions/` remain readable.
   3. **The policy:**
      - **Allowed:** the repository's own files.
      - **Never:**
        - anything outside the repository;
        - `.git`, which the harness writes when it commits for the agents.
      - **Left to an approver:**
        - the agents' and sandboxes' own configuration (`.codex/config.toml`, `.claude/settings*.json`,
          `.conductor-code/permissions.json`);
        - any network host the harness does not already reach;
        - a decision outside the team's authority.
      - **The lead architect's, not an approver's:** a decision about one of the lead's own files (a check, the spec,
        the seams: `common/permissions.py` `LEAD_FILES`). It is noted for the lead, who rules on its files at every
        review, and nothing waits. This includes decisions about the `fixes` list of an item in the
        dispatched round. The policy records the question for review without granting access or
        removing any check. Separate network, write, tool and deployment requests still use their
        usual approval paths. One run waited for an approver on "only the lead architect may edit
        `.cc/checks/conductor-execution-tree.sh`", a check the lead had already corrected.
   4. **An approver:** the request stays pending and the run waits, with a heartbeat, until it is
      decided. `permissionWaitMinutes` bounds the wait; `0`, the default, waits until answered.
3. **The next round gets the answers:**
   - granted paths become writable roots in the agents' sandbox (`writableRoots`);
   - granted hosts are added to the reachable hosts (`allowedDomains`);
   - every decision, with its note, is in the implementers' and the architect's prompts.

## Docker: through the harness, never the socket

The agents' OS sandbox (Claude's and Codex's) refuses the Docker socket, and it stays refused. The socket is root
on Docker's VM, which mounts your home folder, so opening it to the sandbox would leave no sandbox at all. Instead,
every tree's tool bin (`.cc-cache/bin`, first on the PATH) has `docker` and `with-docker`
(`workers/common/docker_relay.py`):

- **In an agent's session:** `with-docker <command>` (a Testcontainers test, `docker compose up -d`, a script) and
  plain `docker ...` write a request into `.cc-cache/docker/`. Every sandboxed session (a builder, a tester, a verifier, a reviewer)
  polls its own tree every 2 s (`coding_agent._serve_docker`) and runs
  the command outside the sandbox, in the agent's tree, with the environment the harness's checks get. Its output
  streams back and its exit code is the command's. An interrupted command (SIGINT, SIGTERM, SIGHUP) is stopped by
  the harness. One killed outright, and anything it leaves running, is stopped when the session ends. This is the trust the harness already gives the tree: its check scripts run
  outside the sandbox at every measurement.
- **In a harness check (a measurement, a QA test):** `docker` runs the real docker. A call that fails keeps its
  stderr, and the check's output shows it under "docker calls that failed during this check". In one run a
  check sent `docker info` to `/dev/null` and printed "Docker unreachable" while the daemon answered `/info` in
  5 ms, and nothing said why.

Why not the device service (`.cc-cache/bin/device`): it runs a fixed set of jobs, and only for runs with a device
pack. Docker work is any test command in any tree.

## The API (the console, port 8750)

| Call | What it does |
|---|---|
| `GET /api/permissions/catalog` | Administrator view of defaults, repository grants and run history |
| `POST /api/permissions/rule` | Administrators supply `kind` (network, tool or write), `target` and `decision` (grant, deny, ask or reset) |
| `GET /api/permissions?run=<id>` | That run's pending requests and its decisions |
| `GET /api/permissions` | Every running swarm's pending requests, for an approver that watches all runs |
| `POST /api/permissions/decide` `{"run", "id", "decision": "grant" \| "deny", "scope": "run" \| "repository", "note"}` | Decide one request; a `budget` grant also takes `"addUsd"`, the dollars it adds |

The POST is signed like every console write (`Authorization: Bearer <actor token>`). The decision is
recorded as that actor: `human:<email>` for a person, `agent:<name>` for an agent. An agent approver is
an ordinary client of this API, holding its own actor token.

The run page shows a **Waiting for approval** panel for pending requests, with three choices: **Allow for
this run**, **Always allow in this repository** and **Deny**. Each takes an optional note for the team. A run out of
budget shows **Add budget and continue** (with the dollars to add) and **Hand over now**.

A person can also decide by WhatsApp ([WHATSAPP.md](WHATSAPP.md)): the request arrives as a numbered text
and "grant P3" or "deny P3" decides it for the run, through the same function as the API and recorded as
the same person; "grant P3 40" adds $40 to a run whose work waits for budget. Two approvers answering at once record one decision; the second is told who decided.

## Where it lives

- `workers/common/permissions.py`: requests, decisions, standing grants, the policy.
- `workers/swarm/approval.py`: `swarm_permissions`, the step that waits.
- The legacy `swarm` workflow's round loop: `… decide → permissions → next`.
- `workers/common/codex.py`: `writable_roots` opens granted paths in the Codex sandbox.
- `console/app.py` and `console/console.html`: the API and the panel.
- `console/whatsapp.py`: the request as a text, and the reply that decides it.

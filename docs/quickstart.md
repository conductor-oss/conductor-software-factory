# Quickstart

## Get the code

Use a trusted macOS or Linux machine with Bash, Git, Make, curl, jq, [uv](https://docs.astral.sh/uv/),
Node.js with npm and Java 25 or newer. The launcher provisions Python 3.13.
The first check needs no API key, GitHub account, Docker or PostgreSQL.

```bash
npm install -g @conductor-oss/conductor-cli
git clone https://github.com/conductor-oss/conductor-software-factory.git
cd conductor-software-factory
```

Run `./doctor.sh` in the terminal you will use for the workers. Fix any **FAIL** rows.
For container projects, use `./doctor.sh --docker` to require a working engine and Compose.
The [setup guide](SETUP.md) explains PATH, project tools and how to diagnose a missing Docker socket.

## Start the stack

The factory creates `~/.csf/factory.sqlite3` automatically. Use `~/.csf/.env` for optional
settings or [set a different home](workers.md#factory-home) before launching. A single-machine
install needs neither PostgreSQL nor Docker. If you already use the local PostgreSQL database
`software_factory`, set `FACTORY_STORAGE=postgres` in `.env` to keep using it.
See [storage options](workers.md#shared-postgres) for an existing DSN or distributed workers.

From the repository root:

```bash
./run.sh
```

Open **http://localhost:8750**. That one command starts the console **and** workers;
keep that terminal open. It installs dependencies, checks the factory database and
registers definitions with the configured Conductor API (starts local OSS Conductor if needed).
Use `PORT` to change the console port. Ctrl-C stops this console and fleet; restart the command after
source changes. The Conductor server stays running.

To attach **just your laptop's workers** to an existing installation, set `CONDUCTOR_SERVER_URL`,
`FACTORY_PG_DSN` and, for authenticated Conductor, `CONDUCTOR_AUTH_KEY` and `CONDUCTOR_AUTH_SECRET`, then
run `./start_workers.sh`. Use the `?worker=` link it prints to select your machine in the console.
The dashboard opens as the local administrator. Only run the console on a trusted single-user host.
Keep it on loopback. Scripts posting console actions must send the matching Origin header.
[Agent calls](A2A.md) require a bearer key.

## Check the stack without model credentials

Wait for the launcher to print the worker name. Open another terminal in the repository
and run `make smoke` with the same environment. It starts a one-task Conductor execution,
routes it to this worker and prints the execution ID. Look for `COMPLETED` and the resolved
profile. Open the execution in [Conductor](http://localhost:8080) to see the task.
The check creates execution history without starting a coding session or opening a PR.

## Connect a provider

Select a provider for the first build. Sign-in commands require the corresponding provider CLI.

| Provider | Credentials | Model profile in the console |
| --- | --- | --- |
| Claude | `claude auth login` or `ANTHROPIC_API_KEY` | `anthropic-standard` |
| Codex | `codex login` or `OPENAI_API_KEY` | `openai-standard` |
| Antigravity | `GEMINI_API_KEY`, Vertex AI application default credentials with `GOOGLE_CLOUD_PROJECT`, or `GOOGLE_API_KEY` for express mode | `google-standard` |

Stop the launcher with Ctrl-C before changing credentials. Use the worker's shell or
`~/.csf/.env`, a private file of trusted Bash assignments. Run `make auth` from the repository
root and restart `./run.sh`. Look for a login or key on the selected row. Other providers
can say `NOT CONFIGURED`. This checks local configuration only. In key mode the Codex
backend can register your key in the Codex CLI login store. For GitHub links or reviews
also sign in with `gh auth login`.

## Run a request

For the first build, follow the [local word-count demo](https://github.com/conductor-oss/conductor-software-factory#4-try-a-small-build).
Choose **New run → Advanced settings → Model profile** to match the provider above.
Use **Version control → Publish → none** and check **Spend ceiling $** before starting. Submitting a GitHub
link instead of a local path can publish a pull request automatically.

### Advanced command-line launch

The direct API uses the bundled `standard` policy, which mixes Claude and Codex.
It does not inherit the console's [single-provider starter profiles](model-profiles.md#the-consoles-starter-profiles).
Use the console for a single-provider first run. The example below starts a billable build.

From the command line against a local, unauthenticated Conductor, use the worker domain printed at startup. The console sets `taskToDomain` for you; a bare CLI start does not.

```bash
export CONDUCTOR_SERVER_URL=http://localhost:8080/api
WORKER=my-laptop  # replace with the printed domain
DEMO=$(mktemp -d "$HOME/csf-demo.XXXXXX")
jq -n --arg worker "$WORKER" --arg repo "$DEMO" \
  '{name:"swarm",taskToDomain:{"*":$worker},input:{repoPath:$repo,publish:"none",description:"Build a Python word-count CLI with tests"}}' | \
  curl -fsS "$CONDUCTOR_SERVER_URL/workflow" -H 'Content-Type: application/json' -d @-
```

The run works in a private clone under `<repoPath>/.cc-worktrees/swarm-<run>` on a branch of its own;
your checkout's branch and uncommitted changes are never touched. When it finishes, the console's
result card shows the branch and offers **Open pull request**, **Merge into &lt;branch&gt;** or
**Continue this work**. `conductor workflow get-execution <workflowId> -c` and the Conductor UI at
<http://localhost:8080> show the same run.

Useful inputs (all optional; see [the input reference](workflow-inputs.md)):

- `ceilingUsd` (default 60) sets the initial dollar budget. Remaining work may trigger a request for more budget or rounds.
- `maxRounds` (default 8) and `maxWidth` (default 10: how many repair items the harness hands out in a round; it no longer limits how many items run at once).
- Use `architects`, `specs` and `design` to configure planning.
- Leave `verifiers` on `auto` to probe specific unresolved requirements. Use `0` to disable optional
  probes or `1` through `4` to request a count. Required acceptance checks still apply.

## Review a pull request

In the console, choose **Review** and enter the pull request URL. You can read the draft,
request changes to it, or stop before posting. See [review decisions](REVIEW.md).

For a local, unauthenticated Conductor server, reuse `WORKER` and `CONDUCTOR_SERVER_URL` from
the previous example. Replace the repository and pull request number before starting.

```bash
jq -n --arg worker "$WORKER" --arg repo "owner/name" --argjson number 7 \
  '{name:"pr_review",taskToDomain:{"*":$worker},input:{repo:$repo,prNumber:$number,approve:true}}' | \
  curl -fsS "$CONDUCTOR_SERVER_URL/workflow" -H 'Content-Type: application/json' -d @-
```

This sets `approve: true` to hold the draft for a person. On shared workers,
`make pr-review REPO=owner/name PR=7` starts a review that can post directly to GitHub.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Console unavailable | Wait for the Worker line. Check the startup output for a port conflict. Set `PORT=8751 ./run.sh` to change only the console port. |
| No recent poll or task stays queued | Match the worker printed at startup. If you set `WORKER_DOMAIN` or `CONDUCTOR_SERVER_URL`, use the same values in both terminals. |
| No credentials detected | Run `make auth` on the worker host. Verify `CSF_HOME`, the selected provider and sign-in. Restart the launcher after changing settings. |
| Provider rejects a model | Check the selected profile and all its roles in **Settings → Models** against the models available to your account. |
| The team is waiting | Inspect [permission requests](PERMISSIONS.md), including budget or round extensions. |
| Demo directory looks empty | Review the verdict and branch on the result card. Changes remain in the run checkout until you merge. |
| Ready to stop | Wait for active work to finish. Ctrl-C stops the launcher. Use `make server-stop` only for a local server you can safely stop. |

### When a check stops

A workflow can wait for a worker or permission. Look at the current task in Conductor and the
worker log at `~/.csf/logs/workers.log`. The factory stops a stalled check after 300 seconds
without output and with negligible CPU use. A check can also stop if it runs far longer than its
previous passing runs. See [measurement rules](MEASUREMENT.md#what-stops-a-check).

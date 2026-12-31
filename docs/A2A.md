# Call a factory agent

Open `/a2a` on the **console** for a directory of agent cards. Give your client the card for the agent you want, for example `http://localhost:8750/a2a/chores/.well-known/agent-card.json`. Each card advertises the JSON-RPC endpoint and its authentication scheme. Conductor serves native A2A 0.3 JSON-RPC. The console authenticates clients, applies factory launch and ownership rules, and publishes the supported result fields.

Open **Settings → User settings → Agent access**. Enter a name, choose an expiry, select **Create API key**, and copy the key into your client's secret store. Use it as `Authorization: Bearer <api-key>` with any of the six agents. The console shows the secret once and stores its SHA-256 digest.

Personal API keys survive restarts. The form defaults to 30 days and also offers **Never**. Existing keys retain their original lifetime. The console checks expiry against the database clock on each A2A request. To set a precise lifetime through the authenticated console API, send `{"name":"Release pipeline","ttlSeconds":3600}` to `POST /api/me/a2a-keys`. A positive 32-bit integer sets the lifetime in seconds. Omitting the field or passing `null` creates a key without an expiry.

The console checks the key digest, owner and expiry on each request. Keys are stored in
`factory.sqlite3` by default, in `factory_local.a2a_api_keys` on PostgreSQL or in `a2a.db` under the harness home in files mode.
Create a replacement before revoking the previous key. **Copy A2A token** creates a temporary key valid for one hour.
Call the console from the same machine.

| Agent | Structured inputs for a typical request |
| --- | --- |
| build | `repoPath` with a text brief, or a GitHub `link` |
| qa | `repoPath` or `link`, optional `qaScope`, `suites` and text focus |
| product | `repoPath` or `link` with a text brief |
| deploy | `repoPath` or `link`, plus `gcpProject` and `gcpRegion` unless configured on the console |
| chores | `repoPath` or `link`, plus a text request, tool, or exact `command` |
| review | Pull request `link`, optional text guidance. Approve the draft in the console. |

Use a data part for launch form fields and an optional `worker` for a specific worker. Omitted settings inherit the same defaults as the console. All six agents accept A2A text parts. Name a single repository in the text, or supply the target in a data part and put the request in text. A review needs a pull request. For deploy, supply the cloud target via the configured defaults, structured fields, or separate lines reading `GCP project: example-project` and `Region: us-central1`. Authenticated `GET /api/launchers` from the console session lists the launch form fields.

The Build agent at `/a2a/build` starts `swarm_coder`. It accepts the same repository,
request and publication settings as the console. A repeated message ID returns the original build.

## Make the same request from Conductor or an A2A client

For a chore, specify **where** (`repoPath` on the selected worker or a repository `link`) and **what to do** (a `command`, a selected `tool`, or a plain-language request). The examples below both list the tracked files. Replace `/path/to/repo` with your checkout. You can add `"worker": "workstation"` inside `data` to choose a specific worker.

### From a Conductor workflow

Put this object in the workflow’s `tasks` array. Conductor builds the A2A message from `inputParameters.parts`, supplies a message ID, and polls the task. To reuse the workflow across checkouts, declare `repoPath` as a workflow input, as shown here. Start the workflow with `{"repoPath":"/path/to/repo"}`.

```json
{
  "name": "list_tracked_files",
  "taskReferenceName": "chore",
  "type": "AGENT",
  "inputParameters": {
    "agentType": "a2a",
    "agentUrl": "http://localhost:8750/a2a/chores",
    "headers": {"Authorization": "Bearer ${workflow.secrets.FACTORY_CHORE_DEMO_KEY}"},
    "parts": [
      {"kind": "data", "data": {"repoPath": "${workflow.input.repoPath}", "command": "git ls-files"}}
    ]
  }
}
```

Provision `FACTORY_CHORE_DEMO_KEY` with a factory API key in Conductor’s secret store. On the local OSS server with environment-backed secrets, its environment variable is `CONDUCTOR_SECRET_FACTORY_CHORE_DEMO_KEY`. Subsequent workflow tasks can read `${chore.output.taskId}` for the factory run ID and `${chore.output.artifacts}` for its result.

### From an HTTP client

Send this JSON body to `POST http://localhost:8750/a2a/chores` with `Content-Type: application/json` and `Authorization: Bearer <factory-api-key>`. The same `parts` array goes inside `params.message`.

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "message/send",
  "params": {
    "message": {
      "kind": "message",
      "role": "user",
      "messageId": "00000000-0000-4000-8000-000000000001",
      "parts": [
        {"kind": "data", "data": {"repoPath": "/path/to/repo", "command": "git ls-files"}}
      ]
    }
  }
}
```

Generate a fresh `messageId` for each new chore. Reuse it when retrying that submission. The outer `id` matches the JSON-RPC response to your request. The returned `result.id` identifies the factory run, and `result.metadata.consoleUrl` opens its board.

Poll the same URL with the same authorization header. When `result.status.state` is `completed`, read `result.artifacts[0].parts[0].data.summary` for this command’s output.

```json
{"jsonrpc":"2.0","id":2,"method":"tasks/get","params":{"id":"<result.id from message/send>"}}
```

For a text-only chore, a Conductor task can use `"text": "In /work/shop, summarize how this repository runs its tests."` in its input parameters. A direct A2A client sends the text in a message part:

```json
[
  {"kind": "text", "text": "In /work/shop, summarize how this repository runs its tests."}
]
```

The [agent directory](http://localhost:8750/a2a) lists each agent’s discovery card. Read the card’s `url` for its request endpoint. Under `capabilities.extensions`, find `urn:conductor-software-factory:a2a:launch-input:v1`. Its `params.inputSchema` describes the merged launch fields, including required alternatives, and `params.messageSchema` describes the A2A message. The same extension contains a Conductor input example and a direct A2A example. Use `tasks/cancel` with the same run ID to stop an active task you own or administer. Use the console link for approvals, steering, and follow-ups.

## Configure Conductor

The local launcher enables native A2A when starting a new CLI server. For an existing server enable the server property `conductor.a2a.server.enabled=true` at startup, keep `conductor.a2a.server.expose-all=false`, and run `make register` against the same `CONDUCTOR_SERVER_URL` used by the console and workers. Registration opts the six factory workflows and the internal `factory_a2a_start` dispatcher into A2A. On a shared server, schedule the restart around active workflows.

For a new laptop installation where the console and workers all run locally, start the factory with Spring’s server settings in its environment. If Conductor is already running, `run.sh` reuses it and its existing settings.

```sh
CONDUCTOR_A2A_SERVER_ENABLED=true SERVER_ADDRESS=127.0.0.1 ./run.sh
```

Keep the Conductor API reachable only by trusted services. On a laptop with local workers, bind Conductor to loopback with `server.address=127.0.0.1`. With remote workers, use a private service network or authenticated ingress. Direct access to Conductor's native endpoints bypasses the factory's key and ownership checks. Use the console's loopback `/a2a` path from local clients. A working installation returns an agent card at `/a2a/qa/.well-known/agent-card.json` whose URL points back to the console.

The API key identifies the factory user. The launch is recorded under that user's identity, which also owns runs started with their other keys. The owner and factory admins can read or cancel the task through A2A. Key expiry or revocation prevents subsequent calls with that key.

The optional `worker` data field chooses a worker domain for the run. Without it, the console uses the user's online **My worker** preference or the sole online worker. With several eligible workers and no preference, the request asks for a selection. In shared-queue mode the domain map is empty.

Native A2A sends have no worker-domain parameter. The dispatcher uses Conductor's built-in `START_WORKFLOW` task to carry the validated input and domain into the chosen workflow. The caller receives that workflow's execution ID. Task polling and cancellation go to its native agent, and the same ID opens its board in the console.

While a run is active, read `result.status.message.parts[0].text` on each poll for the current stage and recent tool names when workers report them. On Conductor servers with support for polling progress, the parent AGENT task shows this snapshot in Task Output under `progress`. Progress is sampled at the polling interval.

For durable turn history, set `traceMode: "turns"` on the calling Conductor AGENT task. Use polling and a Conductor server with the turn-history extension. A traced run records user-visible turn numbers and tool receipts across child workflows. In Task Output, `turns[].events` groups receipts by the worker session and source turn. Older entries without a turn identifier appear in `turnEvents`. Summary mode is the default. Full prompts, file contents, and command arguments are excluded from turn events.

For direct callers, activate `urn:conductor:a2a:turn-history:v1` in the A2A extensions header and put `{"after":0}` under that URI in the launch message metadata. For subsequent `tasks/get` requests place the same object in the request metadata and set `after` to the last processed sequence. Read `result.metadata[uri].events` and `hasMore`, including after completion. Standard `historyLength` returns the most recent messages of a traced task, up to 100 per response. Access to either representation uses the same owner check as the task.

Workers and the console share `factory_a2a_turns` in the same local SQLite file or PostgreSQL database. In offline files mode they must share the same blackboard directory for the SQLite turn journal.

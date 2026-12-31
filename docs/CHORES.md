# Chores

Use **Chores → Start a chore** in the console. Pick a category to filter the Tool dropdown, or leave Tool on **Choose automatically** and describe the task. The router selects from that category, or from the whole catalog when Category is empty. When no tool fits, it creates a custom instruction for that run. It does not edit the shared catalog.

Choose an existing repository folder, a new folder, or a GitHub repository URL. The selected worker starts a separate worktree from the committed revision. Uncommitted edits in the source checkout are outside the chore. A writing chore commits its changes to a local branch that the run page identifies. Read-only investigations return their findings.

For a local agent chore about a pull or merge request, include its URL in the description.
On a credentialed worker the factory checks the origin and the starting revision and includes
failing CI evidence. Start on a branch containing the requested revision. The link gives context
only and does not authorize publication. Exact commands still run as supplied.

On a completed chore, choose **Follow up** beside its output. Describe the next task, pick a tool or give an exact command. The new chore gets its own branch on the same worker, starting at the previous result commit. An agent also receives the previous request and report, so you can refer to findings from a read-only chore. Each follow-up appears in the run history alongside its parent.

The catalog includes testing, packaging, dependency management, Git inspection, CI, documentation and scripting tools. Tools with fixed commands show an editable command. **Run an exact command** takes an executable and arguments. For example, enter `python -m pytest tests/test_cart.py`. The worker splits quoted arguments and executes the program directly. Commands use the selected worker's installed runtimes and permissions. The result includes the exit code and captured output. A test command that exits nonzero is reported as **Command failed**, with its original output.

Choose a **Model profile** at launch or pass `values.modelProfile` to the console API. In **Settings → Models → Default for chores**, an administrator can choose a dedicated default or inherit the default for new runs. The router uses the planning role and the agent performing the chore uses the coding role. The console saves the selected policy with the run.

An exact command costs zero agent sessions. A selected assisted tool goes straight to a lead on the coding profile. Unmatched free text can use a separate planning session to select a tool and determine its permitted capabilities. For a custom chore, the original request defines the work and its acceptance criteria. Both roles retrieve task-specific lessons. The lead inspects the checkout, completes bounded work itself, or returns two independently verifiable assignments with its findings.

### Completion and verification

**Chore completed** means the requested work was delivered. A fix can be complete when an
environment restriction blocks a check. The report must explain what could not be verified.
The console displays verification separately. A pass requires matching successful commands.

**Chore incomplete** means the job could not be finished, for example because the agent
exhausted its budget or could not perform an explicitly requested execution. A known unfixed
defect is still work to do. Exact commands keep their own passed or failed result.

Only an unfinished lead can delegate. Recommendations in a completed review stay in the report.
Delegation needs two distinct assignments within the request's scope. If an incomplete lead
supplies only one assignment or duplicates it, the chore keeps the findings and reports the
incomplete work. Execution receipts still determine whether requested commands ran.

For edits, a delegated chore starts a Conductor `swarm_coder` child on the same worker domain from the lead's exact commit. The child receives the remaining budget, skills and model profile. Its board is linked from the chore. A completed child returns its assessment and commit to the original chore branch by fast-forward. Local chores use local Git branches. A read-only investigation instead splits into two parallel specialist tasks, with half the remaining budget each. Their reports appear together in the parent. The default chore spend ceiling is $50.

Specialists report findings and completion only. If either cannot finish, the parent keeps both
reports and shows **Chore incomplete**. Conductor dispatches the specialists. The Codex SDK and
CLI honor the chore's restriction on starting additional agents inside a session.

For requests to run all examples, the worker reads the original revision's documented sample invocations from fenced shell blocks in the README and example Markdown files. Each recognized command needs an observed execution. A missing receipt or an unavailable inventory leaves the chore incomplete.

The API and the UI use the same catalog. Read the `chore` entry from `GET /api/launchers` for tool IDs, categories, descriptions and default commands. Submit a signed-in request to `POST /api/launch`, for example:

```json
{"workflow":"chore","worker":"workstation","values":{"repoPath":"/projects/cart","category":"Inspect Git changes","tool":"list-tracked-files"}}
```

To route a request, omit `tool` and supply `description`. To run a command directly, supply `command`. For example, a free-text request consisting entirely of “Run `git status --short`” also executes directly. Register the `chore` workflow with the other factory workflows. Its task types are included in the swarm worker module.

### Checking a delegated chore

For a live regression, use a two-module repository whose alpha and beta checks initially print `1`. Run one exact command, ask for an edit in alpha, then ask for independent version changes in both modules. Inspect the parent result, the child workflow and the Git commits. These local acceptance runs used separate worktrees from the same starting commit.

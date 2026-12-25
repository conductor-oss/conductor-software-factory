# Workflows

Every workflow, background job, retry loop and schedule of this app is a Conductor workflow defined here as JSON
(version 1, edited in place), with its task definitions in `tasks/`. `sh scripts/register.sh` registers them on
`CONDUCTOR_SERVER_URL`.

| Workflow | Started by | Tasks (worker) |
|---|---|---|
| `notes_indexing` | `NoteService.create`, for every new note | `notes_count_words` (`api/`: `workflow.CountWordsWorker`) |

A new worker is a `TaskWorker` component in the API's `com.example.app.workflow` that only translates the task's input and
output and calls the domain for the work; `WorkerRunner` polls for every `TaskWorker` it finds.

# Workflows

Every workflow, background job, retry loop and schedule of this service is a Conductor workflow defined here as JSON
(version 1, edited in place), with its task definitions in `tasks/`. `sh scripts/register.sh` registers them on
`CONDUCTOR_SERVER_URL`.

| Workflow | Started by | Tasks (worker) |
|---|---|---|
| `notes_indexing` | `domain.Notes.Create`, for every new note | `notes_count_words` (`internal/conductor/tasks.go`) |

A new worker is an `Execute` function in `internal/conductor` that only translates the task's input and output, and
calls the domain for the work; `cmd/server/main.go` starts a `conductor.Worker` for it.

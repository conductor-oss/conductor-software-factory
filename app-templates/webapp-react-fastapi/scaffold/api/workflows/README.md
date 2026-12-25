# Workflows

Every workflow, background job, retry loop and schedule of this app is a Conductor workflow defined here as JSON
(one file per workflow, version 1, edited in place), with its task definitions in `tasks/`. Register them with
`app-register-workflows`; run their tasks with `app-worker` (src/app/workflow/worker.py).

# Workflows

Every workflow, background job, retry loop and schedule of this service is a Conductor workflow defined here as JSON
(one file per workflow, version 1, edited in place), with its task definitions in `tasks/`. Register them with
`npm run workflows:register`; the workers are in `src/workflows/` and run with `npm run worker`.

- `note_published.json`: started by `POST /api/v1/notes`; its one task, `summarize_note`, summarizes the note.

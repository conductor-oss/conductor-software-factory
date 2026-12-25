# Workflows

Every workflow, background job, retry and schedule of this app is a Conductor workflow defined here as JSON (one
file per workflow, version 1, edited in place), with its task definitions in `tasks/`. Register them with
`npm run workflows:register`. Workers live in `src/workers/`, one file per task type, run with `npm run worker`.

- `note_summary.json`: summarise one note (`summarize_note`, `src/workers/summarize-note.ts`). Started by
  `POST /api/notes/:id/summarize` and the note page's Summarise button (a form action).

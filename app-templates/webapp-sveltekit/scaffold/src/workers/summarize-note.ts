import { hostname } from "node:os";
import { pathToFileURL } from "node:url";
import { pollTask, updateTask, type Task, type TaskResult } from "../lib/server/conductor";
import { createDb } from "../lib/server/db";
import { loadDotEnv } from "../lib/server/env";
import { summarize } from "../lib/domain/notes";
import { errorFields, log } from "../lib/server/log";
import { notesStore, type NotesStore } from "../lib/server/store/notes";

// The worker for the `summarize_note` task of the note_summary workflow (workflows/note_summary.json). Conductor
// owns the retries (workflows/tasks/summarize_note.json): a failed task is retried there, never in a loop here.
// Run it with `npm run worker`, as its own process beside the web app.
export const TASK_TYPE = "summarize_note";

/** One task: read the note, write its summary. A note that does not exist is a terminal failure (no retry helps). */
export async function handle(task: Pick<Task, "inputData">, store: NotesStore): Promise<TaskResult> {
  const noteId = String(task.inputData.noteId ?? "");
  const note = noteId ? await store.get(noteId) : null;
  if (!note) return { status: "FAILED_WITH_TERMINAL_ERROR", reason: `no note ${noteId || "(none given)"}` };
  const summary = summarize(note);
  await store.setSummary(note.id, summary);
  return { status: "COMPLETED", output: { noteId: note.id, summary } };
}

const POLL_INTERVAL_MS = 1000; // how soon to ask again when the queue was empty (a polling interval, not a deadline)

async function main() {
  loadDotEnv();
  const workerId = `${hostname()}-${process.pid}`;
  const store = notesStore(createDb());
  log.info("worker started", { taskType: TASK_TYPE, workerId });
  for (;;) {
    let task: Task | null = null;
    try {
      task = await pollTask(TASK_TYPE, workerId);
    } catch (e) {
      log.warn("poll failed", { taskType: TASK_TYPE, ...errorFields(e) });
    }
    if (!task) {
      await new Promise((r) => setTimeout(r, POLL_INTERVAL_MS));
      continue;
    }
    let result: TaskResult;
    try {
      result = await handle(task, store);
    } catch (e) {
      log.error("task failed", { taskId: task.taskId, ...errorFields(e) });
      result = { status: "FAILED", reason: e instanceof Error ? e.message : String(e) };
    }
    await updateTask(task, workerId, result);
    log.info("task done", { taskId: task.taskId, status: result.status });
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main();

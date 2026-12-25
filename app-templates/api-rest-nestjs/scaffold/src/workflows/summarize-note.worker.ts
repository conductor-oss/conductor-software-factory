import type { ConductorWorker, Task } from "@io-orkes/conductor-javascript";

// The worker of the `summarize_note` task (workflows/tasks/summarize_note.json), the one step of note_published.
// The work is a plain function, tested on its own; the worker only maps the task's input and output.

export const SUMMARIZE_NOTE = "summarize_note";
export const SUMMARY_MAX = 140;

export function summarize(title: string, body: string): { summary: string; words: number } {
  const text = `${title}. ${body}`.replace(/\s+/g, " ").trim();
  const words = text ? text.split(" ").length : 0;
  const summary = text.length <= SUMMARY_MAX ? text : `${text.slice(0, SUMMARY_MAX - 1).trimEnd()}…`;
  return { summary, words };
}

type Outcome = Awaited<ReturnType<ConductorWorker["execute"]>>;

export function summarizeTask(task: Task): Outcome {
  const input = task.inputData ?? {};
  const title = typeof input.title === "string" ? input.title : "";
  const body = typeof input.body === "string" ? input.body : "";
  if (!title) {
    // A note without a title is a broken input, not a passing fault: retrying it cannot help.
    return { status: "FAILED_WITH_TERMINAL_ERROR", reasonForIncompletion: "the task's input has no title", outputData: {} };
  }
  return { status: "COMPLETED", outputData: summarize(title, body) };
}

export const summarizeNoteWorker: ConductorWorker = {
  taskDefName: SUMMARIZE_NOTE,
  execute: (task) => Promise.resolve(summarizeTask(task)),
};

export const workers: ConductorWorker[] = [summarizeNoteWorker];

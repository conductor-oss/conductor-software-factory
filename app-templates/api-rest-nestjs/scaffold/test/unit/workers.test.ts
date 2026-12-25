import { describe, expect, it } from "vitest";
import { SUMMARY_MAX, summarize, summarizeNoteWorker } from "../../src/workflows/summarize-note.worker.js";

describe("the summarize_note worker", () => {
  it("summarizes a short note whole and counts its words", () => {
    expect(summarize("Plan", "ship  it\nnow")).toEqual({ summary: "Plan. ship it now", words: 4 });
  });

  it("cuts a long note to the summary length with an ellipsis", () => {
    const { summary } = summarize("T", "word ".repeat(100));
    expect(summary.length).toBeLessThanOrEqual(SUMMARY_MAX);
    expect(summary.endsWith("…")).toBe(true);
  });

  it("completes the task with the summary, and fails it for good when the input has no title", async () => {
    expect(await summarizeNoteWorker.execute({ inputData: { title: "Plan", body: "x" } })).toMatchObject({
      status: "COMPLETED",
      outputData: { summary: "Plan. x", words: 2 },
    });
    expect(await summarizeNoteWorker.execute({ inputData: {} })).toMatchObject({ status: "FAILED_WITH_TERMINAL_ERROR" });
  });
});

import { describe, expect, it } from "vitest";
import { memoryStore } from "../../test/fakes";
import { handle } from "./summarize-note";

describe("the summarize_note worker", () => {
  it("writes the note's summary and returns it as the task's output", async () => {
    const store = memoryStore();
    const note = await store.create({ title: "T", body: "The point. The rest." });
    const result = await handle({ inputData: { noteId: note.id } }, store);
    expect(result).toEqual({ status: "COMPLETED", output: { noteId: note.id, summary: "The point." } });
    expect(store.notes[0]?.summary).toBe("The point.");
  });

  it("fails terminally for a note that does not exist, since a retry cannot help", async () => {
    const result = await handle({ inputData: { noteId: "6f1c1b8e-3c1a-4c47-9d38-2a4b8f5f9e10" } }, memoryStore());
    expect(result.status).toBe("FAILED_WITH_TERMINAL_ERROR");
  });
});

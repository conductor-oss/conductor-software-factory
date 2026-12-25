import { describe, expect, it } from "vitest";
import { DomainError } from "../../src/common/domain-error.js";
import { LIST_MAX, NOTE_PUBLISHED, TITLE_MAX } from "../../src/notes/note.js";
import { NotesService } from "../../src/notes/notes.service.js";
import { MemoryNotesStore, RecordingWorkflows } from "../fakes.js";

const service = () => {
  const store = new MemoryNotesStore();
  const workflows = new RecordingWorkflows();
  return { store, workflows, notes: new NotesService(store, workflows) };
};

describe("the notes service", () => {
  it("stores a note with its title trimmed and starts note_published correlated by the note's id", async () => {
    const { notes, workflows } = service();
    const { note, workflowId } = await notes.create({ title: "  Groceries  ", body: "milk" });
    expect(note.title).toBe("Groceries");
    expect(workflowId).toBe("wf-1");
    expect(workflows.started).toEqual([
      { name: NOTE_PUBLISHED, input: { noteId: note.id, title: "Groceries", body: "milk" }, correlationId: note.id },
    ]);
  });

  it("refuses a blank or overlong title and starts no workflow", async () => {
    const { notes, store, workflows } = service();
    await expect(notes.create({ title: "   ", body: "" })).rejects.toMatchObject({ kind: "invalid" });
    await expect(notes.create({ title: "x".repeat(TITLE_MAX + 1), body: "" })).rejects.toBeInstanceOf(DomainError);
    expect(store.notes).toHaveLength(0);
    expect(workflows.started).toHaveLength(0);
  });

  it("lists the newest notes first, at most the limit, and refuses a limit out of range", async () => {
    const { notes } = service();
    for (const title of ["a", "b", "c"]) await notes.create({ title, body: "" });
    expect((await notes.list(2)).map((n) => n.title)).toEqual(["c", "b"]);
    await expect(notes.list(0)).rejects.toMatchObject({ kind: "invalid" });
    await expect(notes.list(LIST_MAX + 1)).rejects.toMatchObject({ kind: "invalid" });
  });

  it("says not-found for a note that does not exist", async () => {
    await expect(service().notes.get("00000000-0000-4000-8000-000000000000")).rejects.toMatchObject({ kind: "not-found" });
  });
});

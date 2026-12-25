import { randomUUID } from "node:crypto";
import type { NewNote, Note } from "../lib/domain/notes";
import type { NotesStore } from "../lib/server/store/notes";

// An in-memory NotesStore for the domain, HTTP and worker tests. The real store is tested against PostgreSQL in
// src/lib/server/store/notes.db.test.ts.
export function memoryStore(seed: Note[] = []): NotesStore & { notes: Note[] } {
  const notes = [...seed];
  return {
    notes,
    async create(n: NewNote) {
      const note: Note = { id: randomUUID(), ...n, summary: null, workflowId: null, createdAt: new Date().toISOString() };
      notes.unshift(note);
      return note;
    },
    list: async (limit) => notes.slice(0, limit),
    get: async (id) => notes.find((n) => n.id === id) ?? null,
    async setWorkflow(id, workflowId) {
      const n = notes.find((x) => x.id === id);
      if (n) n.workflowId = workflowId;
    },
    async setSummary(id, summary) {
      const n = notes.find((x) => x.id === id);
      if (n) n.summary = summary;
      return Boolean(n);
    },
  };
}

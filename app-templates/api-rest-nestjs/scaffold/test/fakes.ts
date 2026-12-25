import { randomUUID } from "node:crypto";
import { type NewNote, type Note, NotesStore } from "../src/notes/note.js";
import { WorkflowStarter } from "../src/workflows/workflow-starter.js";

// In-memory stand-ins for the store and Conductor, for tests with no database and no network.

export class MemoryNotesStore extends NotesStore {
  readonly notes: Note[] = [];
  private tick = Date.parse("2026-01-01T00:00:00Z");

  insert(note: NewNote): Promise<Note> {
    const saved = { id: randomUUID(), ...note, createdAt: new Date(this.tick++).toISOString() };
    this.notes.push(saved);
    return Promise.resolve(saved);
  }

  list(limit: number): Promise<Note[]> {
    return Promise.resolve([...this.notes].reverse().slice(0, limit));
  }

  get(id: string): Promise<Note | undefined> {
    return Promise.resolve(this.notes.find((n) => n.id === id));
  }
}

export class RecordingWorkflows extends WorkflowStarter {
  readonly started: { name: string; input: Record<string, unknown>; correlationId: string }[] = [];

  start(name: string, input: Record<string, unknown>, correlationId: string): Promise<string> {
    this.started.push({ name, input, correlationId });
    return Promise.resolve(`wf-${this.started.length}`);
  }
}

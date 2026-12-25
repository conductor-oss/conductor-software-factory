import { DomainError } from "./errors.js";

// The notes resource: the rules, and the two things they need from outside (a store and a workflow starter) as
// interfaces. No HTTP and no SQL here: routes call this, src/store implements NoteStore, src/workers WorkflowStarter.

export type Note = { id: string; title: string; body: string; createdAt: string };
export type NewNote = { title: string; body: string };

export interface NoteStore {
  insert(note: NewNote): Promise<Note>;
  list(limit: number): Promise<Note[]>;
  get(id: string): Promise<Note | undefined>;
}

export interface WorkflowStarter {
  /** Starts the named Conductor workflow and returns its execution id. */
  start(name: string, input: Record<string, unknown>, correlationId: string): Promise<string>;
}

export const TITLE_MAX = 200;
export const BODY_MAX = 10_000;
export const LIST_DEFAULT = 20;
export const LIST_MAX = 100;
/** The workflow that runs after a note is created (workflows/note_published.json). */
export const NOTE_PUBLISHED = "note_published";

export class NoteService {
  constructor(
    private readonly store: NoteStore,
    private readonly workflows: WorkflowStarter,
  ) {}

  /** Creates a note and starts its note_published workflow, correlated by the note's id. */
  async create(input: NewNote): Promise<{ note: Note; workflowId: string }> {
    const title = input.title.trim();
    if (!title) throw new DomainError("invalid", "title must not be blank");
    if (title.length > TITLE_MAX) throw new DomainError("invalid", `title is longer than ${TITLE_MAX} characters`);
    if (input.body.length > BODY_MAX) throw new DomainError("invalid", `body is longer than ${BODY_MAX} characters`);
    const note = await this.store.insert({ title, body: input.body });
    const workflowId = await this.workflows.start(NOTE_PUBLISHED, { noteId: note.id, title: note.title, body: note.body }, note.id);
    return { note, workflowId };
  }

  /** The newest notes first, at most `limit` (1 to LIST_MAX). */
  async list(limit: number = LIST_DEFAULT): Promise<Note[]> {
    if (!Number.isInteger(limit) || limit < 1 || limit > LIST_MAX) {
      throw new DomainError("invalid", `limit must be a whole number from 1 to ${LIST_MAX}`);
    }
    return this.store.list(limit);
  }

  async get(id: string): Promise<Note> {
    const note = await this.store.get(id);
    if (!note) throw new DomainError("not-found", `no note ${id}`);
    return note;
  }
}

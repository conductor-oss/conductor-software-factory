import { Injectable } from "@nestjs/common";
import { DomainError } from "../common/domain-error.js";
import { WorkflowStarter } from "../workflows/workflow-starter.js";
import { BODY_MAX, LIST_DEFAULT, LIST_MAX, type NewNote, type Note, NOTE_PUBLISHED, NotesStore, TITLE_MAX } from "./note.js";

// The rules of notes. No HTTP and no SQL: the controller calls this, NotesStore and WorkflowStarter are injected.
@Injectable()
export class NotesService {
  constructor(
    private readonly store: NotesStore,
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

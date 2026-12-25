// The notes resource as the rest of the app sees it, and the store the service needs, as an abstract class: Nest
// injects by it (NotesModule binds it to KyselyNotesStore) and tests bind it to a memory store.

export type Note = { id: string; title: string; body: string; createdAt: string };
export type NewNote = { title: string; body: string };

export abstract class NotesStore {
  abstract insert(note: NewNote): Promise<Note>;
  abstract list(limit: number): Promise<Note[]>;
  abstract get(id: string): Promise<Note | undefined>;
}

export const TITLE_MAX = 200;
export const BODY_MAX = 10_000;
export const LIST_DEFAULT = 20;
export const LIST_MAX = 100;
/** The workflow that runs after a note is created (workflows/note_published.json). */
export const NOTE_PUBLISHED = "note_published";

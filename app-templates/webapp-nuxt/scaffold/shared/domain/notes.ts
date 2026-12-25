// The domain: what a note is and the rules it keeps. No HTTP, no SQL, no framework, so the app imports it
// (`#shared/domain/notes`) as well as the server: the store, the service, the API handlers, the form and the worker
// all speak these types, so a rule lives in one place.

export type Note = {
  id: string;
  title: string;
  body: string;
  summary: string | null;
  workflowId: string | null;
  createdAt: string;
};

export type NewNote = { title: string; body: string };
export type FieldErrors = Partial<Record<keyof NewNote, string>>;
export type Validation = { ok: true; value: NewNote } | { ok: false; errors: FieldErrors };

export const TITLE_MAX = 200;
export const BODY_MAX = 10_000;
export const LIST_LIMIT_MAX = 100;

const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A note id is a UUID; anything else names no note (and never reaches the database as a malformed uuid). */
export const isNoteId = (id: string): boolean => ID.test(id);

/** Checks a new note from any source (a JSON body, a form): trims, then holds title and body to their limits. */
export function validateNewNote(input: unknown): Validation {
  const raw = (typeof input === "object" && input !== null ? input : {}) as Record<string, unknown>;
  const title = typeof raw.title === "string" ? raw.title.trim() : "";
  const body = typeof raw.body === "string" ? raw.body.trim() : "";
  const errors: FieldErrors = {};
  if (!title) errors.title = "Enter a title.";
  else if (title.length > TITLE_MAX) errors.title = `Keep the title to ${TITLE_MAX} characters.`;
  if (body.length > BODY_MAX) errors.body = `Keep the note to ${BODY_MAX} characters.`;
  return Object.keys(errors).length ? { ok: false, errors } : { ok: true, value: { title, body } };
}

/** The page size asked for, held to 1..LIST_LIMIT_MAX (default 50). */
export function listLimit(value: string | null | undefined): number {
  const n = Number.parseInt(String(value ?? ""), 10);
  return Number.isFinite(n) ? Math.min(Math.max(n, 1), LIST_LIMIT_MAX) : 50;
}

/** The summary the note_summary workflow writes: the first sentence of the body (or the title), at most 160
 * characters. Pure, so the worker's result is testable without Conductor or a database. */
export function summarize(note: Pick<Note, "title" | "body">): string {
  const text = (note.body || note.title).replace(/\s+/g, " ").trim();
  const sentence = text.match(/^.*?[.!?](\s|$)/)?.[0].trim() ?? text;
  return sentence.length > 160 ? `${sentence.slice(0, 159).trimEnd()}…` : sentence;
}

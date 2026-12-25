import type { NewNote } from "../api/types";

// The form's rules, the same limits as api/openapi.yaml (NewNote): checked before sending so a person sees a
// mistake at once. The API checks every request again; its field errors are shown the same way.

export const TITLE_MAX = 200;
export const BODY_MAX = 10_000;

export type FieldErrors = Partial<Record<"title" | "body", string>>;
export type Validation = { ok: true; value: Required<NewNote> } | { ok: false; errors: FieldErrors };

export function validateNewNote(input: { title?: unknown; body?: unknown }): Validation {
  const title = typeof input.title === "string" ? input.title.trim() : "";
  const body = typeof input.body === "string" ? input.body.trim() : "";
  const errors: FieldErrors = {};
  if (!title) errors.title = "Enter a title.";
  else if (title.length > TITLE_MAX) errors.title = `Keep the title to ${TITLE_MAX} characters.`;
  if (body.length > BODY_MAX) errors.body = `Keep the note to ${BODY_MAX} characters.`;
  return Object.keys(errors).length ? { ok: false, errors } : { ok: true, value: { title, body } };
}

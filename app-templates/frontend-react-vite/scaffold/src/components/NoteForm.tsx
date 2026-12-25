import { useId, useState, type FormEvent } from "react";
import type { NewNote } from "../api/types";
import { BODY_MAX, TITLE_MAX, validateNewNote, type FieldErrors } from "../domain/notes";
import { Button, TextField } from "../styles/components";

// The create form: checks the note with the API's limits before sending (the API checks it again), shows each
// field's error next to the field, keeps what was typed and shows the pending state while it saves.
type Props = { errors?: FieldErrors; submitting?: boolean; onSubmit: (note: Required<NewNote>) => void };

export function NoteForm({ errors = {}, submitting = false, onSubmit }: Props) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [local, setLocal] = useState<FieldErrors>({});
  const bodyId = useId();
  const shown = { ...errors, ...local };
  const failed = Object.keys(shown).length > 0;

  function submit(e: FormEvent) {
    e.preventDefault();
    const checked = validateNewNote({ title, body });
    setLocal(checked.ok ? {} : checked.errors);
    if (checked.ok) onSubmit(checked.value);
  }

  return (
    <form className="ui-stack" noValidate onSubmit={submit}>
      {failed ? <p role="alert" className="ui-field__error">Check the fields marked below.</p> : null}
      <TextField label="Title" name="title" required maxLength={TITLE_MAX} value={title} error={shown.title}
        autoComplete="off" onChange={(e) => setTitle(e.target.value)} />
      <div className="ui-field">
        <label className="ui-label" htmlFor={bodyId}>Note</label>
        <textarea id={bodyId} name="body" className="ui-textarea" rows={8} maxLength={BODY_MAX} value={body}
          onChange={(e) => setBody(e.target.value)} aria-invalid={shown.body ? true : undefined}
          aria-describedby={`${bodyId}-note`} />
        <span id={`${bodyId}-note`} className={shown.body ? "ui-field__error" : "ui-field__hint"}>
          {shown.body ?? `Optional, up to ${BODY_MAX.toLocaleString("en")} characters.`}
        </span>
      </div>
      <div className="ui-row">
        <Button type="submit" variant="primary" loading={submitting} disabled={submitting}>Save note</Button>
      </div>
    </form>
  );
}

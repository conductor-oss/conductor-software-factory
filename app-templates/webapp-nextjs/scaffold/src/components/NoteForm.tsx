"use client";
import { useActionState, useId } from "react";
import { BODY_MAX, TITLE_MAX, type FieldErrors } from "@/domain/notes";
import { Button, TextField } from "@/styles/components";

// The create form. It posts to a Server Action, so it works before JavaScript loads (progressive enhancement);
// with JavaScript, useActionState keeps the values and shows the server's field errors without a reload. The
// browser's own checks (required, maxLength) are a convenience: the server validates every submission.
export type NoteFormState = { errors?: FieldErrors; values?: { title: string; body: string } };
export type NoteFormAction = (state: NoteFormState, form: FormData) => Promise<NoteFormState>;

export function NoteForm({ action }: { action: NoteFormAction }) {
  const [state, submit, pending] = useActionState(action, {});
  const bodyId = useId();
  const errors = state.errors ?? {};
  const failed = Object.keys(errors).length > 0;
  return (
    <form action={submit} className="ui-stack">
      {failed ? (
        <p role="alert" className="ui-field__error">Check the fields marked below.</p>
      ) : null}
      <TextField label="Title" name="title" required maxLength={TITLE_MAX} defaultValue={state.values?.title}
        error={errors.title} autoComplete="off" />
      <div className="ui-field">
        <label className="ui-label" htmlFor={bodyId}>Note</label>
        <textarea id={bodyId} name="body" className="ui-textarea" rows={8} maxLength={BODY_MAX}
          defaultValue={state.values?.body} aria-invalid={errors.body ? true : undefined}
          aria-describedby={`${bodyId}-note`} />
        <span id={`${bodyId}-note`} className={errors.body ? "ui-field__error" : "ui-field__hint"}>
          {errors.body ?? `Optional, up to ${BODY_MAX.toLocaleString("en")} characters.`}
        </span>
      </div>
      <div className="ui-row">
        <Button type="submit" variant="primary" loading={pending} disabled={pending}>Save note</Button>
      </div>
    </form>
  );
}

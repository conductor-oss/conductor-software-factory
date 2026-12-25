import { useState } from "react";
import { useNavigate } from "react-router";
import { ApiError } from "../api/client";
import { useCreateNote } from "../api/queries";
import { NoteForm } from "../components/NoteForm";
import type { FieldErrors } from "../domain/notes";
import { Card } from "../styles/components";

// The create page: sends the form to the API and goes to the new note; a refused note shows the API's field
// errors in the form, any other failure a message above it.
export function NewNote() {
  const create = useCreateNote();
  const navigate = useNavigate();
  const [errors, setErrors] = useState<FieldErrors>({});
  const [failure, setFailure] = useState("");

  async function save(note: { title: string; body: string }) {
    setErrors({});
    setFailure("");
    try {
      const created = await create.mutateAsync(note);
      await navigate(`/notes/${created.id}`);
    } catch (e) {
      if (e instanceof ApiError && Object.keys(e.fields).length) setErrors(e.fields);
      else setFailure(e instanceof ApiError && e.status === 0 ? e.message : "The note could not be saved. Try again in a moment.");
    }
  }

  return (
    <>
      <title>New note · Notes</title>
      <header className="ui-page-header"><h1 className="ui-h1">New note</h1></header>
      <Card>
        {failure ? <p role="alert" className="ui-field__error">{failure}</p> : null}
        <NoteForm errors={errors} submitting={create.isPending} onSubmit={save} />
      </Card>
    </>
  );
}

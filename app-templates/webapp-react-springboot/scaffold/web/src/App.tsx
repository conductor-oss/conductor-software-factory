// The notes screen: the example resource from the API through to the page. It starts from the theme's index blueprint
// (.ux-theme/pages/app-*.html): a page header, a form card, and a list with its loading, empty and error states.
import { useEffect, useState, type FormEvent } from "react";
import { Badge, Button, Card, Empty, List, ListRow, Skeleton, TextField, TopBar } from "./styles/components";
import { ApiError, createNote, listNotes, type Note } from "./api";

export function App({ initial }: { initial?: Note[] }) {
  const [notes, setNotes] = useState<Note[] | null>(initial ?? null);
  const [error, setError] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [invalid, setInvalid] = useState<{ field: string; message: string } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (initial) return;
    listNotes()
      .then((page) => setNotes(page.items))
      .catch((e: unknown) => setError(`The notes could not be loaded: ${e instanceof Error ? e.message : e}`));
  }, [initial]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setInvalid(null);
    setError("");
    try {
      const note = await createNote({ title, body });
      setNotes((prev) => [note, ...(prev ?? [])]);
      setTitle("");
      setBody("");
    } catch (err) {
      if (err instanceof ApiError && err.field) setInvalid({ field: err.field, message: err.message });
      else setError(`The note was not saved: ${err instanceof Error ? err.message : err}`);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="ui-app ui-app--no-sidebar">
      <TopBar brand="Field Notes">
        <Badge tone="primary">{notes === null ? "Loading" : `${notes.length} ${notes.length === 1 ? "note" : "notes"}`}</Badge>
      </TopBar>
      <main className="ui-main ui-stack">
        <header className="ui-page-header ui-card ui-tone-inverse">
          <div className="ui-page-header__text">
            <p className="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
            <h1 className="ui-h1">Notes</h1>
            <p>Keep the details you want to come back to.</p>
          </div>
        </header>
        {error ? <div className="ui-alert ui-alert--danger" role="alert">{error}</div> : null}
        <Card>
          <form className="ui-form" onSubmit={submit}>
            <TextField label="Title" value={title} required maxLength={200} onChange={(e) => setTitle(e.target.value)}
              error={invalid?.field === "title" ? invalid.message : undefined} />
            <div className="ui-field">
              <label className="ui-label" htmlFor="note-body">Body</label>
              <textarea id="note-body" className="ui-textarea" value={body} maxLength={10000}
                onChange={(e) => setBody(e.target.value)} />
              {invalid?.field === "body" ? <span className="ui-field__error">{invalid.message}</span> : null}
            </div>
            <div className="ui-actions">
              <Button variant="primary" type="submit" loading={saving}>Add note</Button>
            </div>
          </form>
        </Card>
        <Card>
          {notes === null ? (
            <Skeleton height={44} />
          ) : notes.length === 0 ? (
            <Empty title="No notes yet">Add the first one above.</Empty>
          ) : (
            <List>
              {notes.map((n) => (
                <ListRow key={n.id} meta={n.wordCount !== null && <Badge tone="success">{`${n.wordCount} ${n.wordCount === 1 ? "word" : "words"}`}</Badge>}>
                  <details><summary>{n.title}</summary><p>{n.body || "No body text."}</p></details>
                </ListRow>
              ))}
            </List>
          )}
        </Card>
      </main>
    </div>
  );
}

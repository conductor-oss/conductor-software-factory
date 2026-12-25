import { useEffect, useState, type FormEvent } from "react";
import { Badge, Button, Card, Empty, List, ListRow, Skeleton, TextField, TopBar } from "./styles/components";
import { ApiError, createNote, listNotes, type Note } from "./api";

// The first screen: the notes, newest first, and a form to add one. Every element is the theme's (ui-*).
export function App({ initial }: { initial?: Note[] }) {
  const [notes, setNotes] = useState<Note[] | null>(initial ?? null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (initial) return;
    listNotes().then((p) => setNotes(p.items)).catch((e) => { setNotes([]); setError(asError(e)); });
  }, [initial]);

  async function add(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const note = await createNote({ title, body });
      setNotes((n) => [note, ...(n ?? [])]);
      setTitle("");
      setBody("");
    } catch (err) {
      setError(asError(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="ui-app ui-app--no-sidebar">
      <TopBar brand="Field Notes" />
      <main className="ui-main ui-stack">
        <header className="ui-page-header ui-card ui-tone-inverse">
          <div className="ui-page-header__text">
            <p className="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
            <h1 className="ui-h1">Notes</h1>
            <p>Keep the details you want to come back to.</p>
          </div>
        </header>
        {error && !error.field ? (
          <div className="ui-alert ui-alert--danger" role="alert">
            <div><p className="ui-alert__title">The API did not answer as expected</p>{error.message}</div>
          </div>
        ) : null}
        <div className="notes-layout">
          <Card>
            <form className="ui-form" onSubmit={add}>
              <h2 className="ui-card__title">New note</h2>
              <TextField label="Title" value={title} required maxLength={200}
                error={error?.field === "title" ? error.message : undefined}
                onChange={(e) => setTitle(e.target.value)} />
              <div className="ui-field">
                <label className="ui-label" htmlFor="note-body">Body</label>
                <textarea id="note-body" className="ui-textarea" value={body} maxLength={10000}
                  onChange={(e) => setBody(e.target.value)} />
              </div>
              <div className="ui-actions">
                <Button type="submit" variant="primary" loading={saving}>Add note</Button>
              </div>
            </form>
          </Card>
          <Card>
            <h2 className="ui-card__title">All notes</h2>
            {notes === null ? (
              <div className="ui-stack"><Skeleton /><Skeleton /><Skeleton /></div>
            ) : notes.length === 0 ? (
              <Empty title="No notes yet">Add the first one with the form.</Empty>
            ) : (
              <List>
                {notes.map((n) => (
                  <ListRow key={n.id} meta={n.wordCount === null
                    ? <Badge>not counted yet</Badge>
                    : <Badge tone="success">{`${n.wordCount} ${n.wordCount === 1 ? "word" : "words"}`}</Badge>}>
                    <span className="ui-stack">
                      <strong>{n.title}</strong>
                      {n.body ? <span className="ui-muted">{n.body}</span> : null}
                    </span>
                  </ListRow>
                ))}
              </List>
            )}
          </Card>
        </div>
      </main>
    </div>
  );
}

function asError(e: unknown): ApiError {
  return e instanceof ApiError ? e : new ApiError(0, e instanceof Error ? e.message : String(e));
}

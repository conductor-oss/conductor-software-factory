import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError, createNote, listNotes, type Note } from "./api";
import { Badge, Button, Card, Empty, Skeleton, TextField, TopBar } from "./styles/components";


// The first screen: the notes, newest first, and a form to add one. Built from the UX theme's components only
// (web/src/styles/components); its states are loading (skeletons), empty, an error and the list.
export function App({ initial }: { initial?: Note[] }) {
  const [notes, setNotes] = useState<Note[] | null>(initial ?? null);
  const [error, setError] = useState<string>("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [titleError, setTitleError] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setNotes((await listNotes()).items);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function add(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setTitleError("");
    try {
      const note = await createNote(title, body);
      setNotes((current) => [note, ...(current ?? [])]);
      setTitle("");
      setBody("");
    } catch (e) {
      if (e instanceof ApiError && e.errors.some((f) => f.location.includes("title"))) {
        setTitleError(e.errors.find((f) => f.location.includes("title"))?.message ?? e.message);
      } else {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="ui-app ui-app--no-sidebar">
      <TopBar brand="Field Notes">
        <Badge>{notes === null ? "Notebook" : `${notes.length} notes`}</Badge>
      </TopBar>
      <main className="ui-main">
        <header className="ui-page-header ui-card ui-tone-inverse">
          <div className="ui-page-header__text">
            <p className="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
            <h1 className="ui-h1">Notes</h1>
            <p>Keep the details you want to come back to.</p>
          </div>
        </header>
        {error ? (
          <div className="ui-alert ui-alert--danger" role="alert">
            <span className="ui-alert__icon">!</span>
            <div>
              <p className="ui-alert__title">The notes could not be loaded or saved</p>
              <p className="ui-muted">{error}</p>
            </div>
          </div>
        ) : null}
        <div className="notes-layout">
          <Card>
            <h2 className="ui-card__title">New note</h2>
            <form className="ui-form ui-stack" onSubmit={add}>
              <TextField
                label="Title"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                error={titleError || undefined}
                maxLength={200}
                required
              />
              <div className="ui-field">
                <label className="ui-label" htmlFor="note-body">
                  Body
                </label>
                <textarea
                  id="note-body"
                  className="ui-textarea"
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                  maxLength={10000}
                />
              </div>
              <div className="ui-actions">
                <Button type="submit" variant="primary" loading={saving} disabled={saving}>
                  Add note
                </Button>
              </div>
            </form>
          </Card>
          <Card>
            <h2 className="ui-card__title">All notes</h2>
            {notes === null ? (
              <div className="ui-stack" aria-label="Loading notes">
                <Skeleton />
                <Skeleton />
                <Skeleton />
              </div>
            ) : notes.length === 0 ? (
              <Empty title="No notes yet">
                <p className="ui-muted">The first note you add appears here.</p>
              </Empty>
            ) : (
              <table className="ui-table">
                <thead>
                  <tr>
                    <th scope="col">Title</th>
                    <th scope="col">Words</th>
                    <th scope="col">Created</th>
                  </tr>
                </thead>
                <tbody>
                  {notes.map((n) => (
                    <tr key={n.id}>
                      <td className="ui-table__primary"><details><summary>{n.title}</summary><p>{n.body || "No body text."}</p></details></td>
                      <td>{n.body.split(/\s+/).filter(Boolean).length}</td>
                      <td className="ui-muted">{new Date(n.created_at).toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      </main>
    </div>
  );
}

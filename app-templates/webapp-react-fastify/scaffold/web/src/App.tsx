import { useEffect, useState, type FormEvent } from "react";
import { Badge, Card, TopBar } from "./styles/components";
import { addNote, notes, status as fetchStatus, type Note, type Status } from "./api";

// The first screen: the theme's shell (top bar, main), a page header and a card that says whether the API answers,
// which database it keeps its data in (SQLite by default, PostgreSQL by DATABASE_URL) and the schema's migrations.
type State = { kind: "loading" } | { kind: "ready"; status: Status } | { kind: "failed"; message: string };

export function App() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [entries, setEntries] = useState<Note[] | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    notes().then(setEntries).catch(() => setError("Could not open your notebook. Reload to try again."));
    fetchStatus()
      .then((status) => setState({ kind: "ready", status }))
      .catch((e: Error) => setState({ kind: "failed", message: e.message }));
  }, []);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    setSaving(true);
    try {
      const entry = await addNote(String(fields.get("title")), String(fields.get("body")));
      setEntries(previous => [entry, ...(previous ?? [])]);
      form.reset(); setError("");
    } catch { setError("Could not save this note. Your draft is still here."); }
    finally { setSaving(false); }
  }
  return (
    <div className="ui-app ui-app--no-sidebar">
      <TopBar brand="Field Notes">
        <Badge>{entries === null ? "Notebook" : `${entries.length} notes`}</Badge>
      </TopBar>
      <main className="ui-main">
        <header className="ui-page-header ui-card ui-tone-inverse">
          <div className="ui-page-header__text">
            <p className="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
            <h1 className="ui-h1">Notes</h1>
            <p className="ui-muted">Keep the details you want to come back to.</p>
          </div>
        </header>
        {error && <p role="alert">{error}</p>}
        <div className="notes-layout"><Card>
          <form className="ui-form ui-stack" onSubmit={save}>
            <h2 className="ui-card__title">New note</h2>
            <label className="ui-field">Title<input className="ui-input" name="title" maxLength={200} required pattern=".*\S.*" /></label>
            <label className="ui-field">Body<textarea className="ui-textarea" name="body" rows={4} maxLength={10000} /></label>
            <div><button className="ui-button ui-button--primary" disabled={saving || entries === null}>Add note</button></div>
          </form>
        </Card><Card>
          <h2 className="ui-card__title">Recent notes</h2>
          {entries === null ? <p>Opening notebook…</p> : !entries.length ? <p>Your first note will appear here.</p> : entries.map(entry => <details key={entry.id}><summary>{entry.title}</summary><p>{entry.body || "No body text."}</p></details>)}
        </Card></div>
        <details><summary>Service status</summary><Card>
          <h2 className="ui-card__title">Service</h2>
          {state.kind === "loading" ? <p className="ui-muted">Checking the API…</p>
            : state.kind === "failed" ? <p className="ui-muted">The API does not answer: {state.message}</p>
            : (
              <dl className="ui-dl">
                <dt>API</dt><dd>{state.status.status}</dd>
                <dt>Database</dt><dd>{state.status.database === "postgres" ? "PostgreSQL" : "SQLite"}</dd>
                <dt>Migrations</dt><dd>{state.status.migrations.join(", ") || "none"}</dd>
              </dl>
            )}
        </Card></details>
      </main>
    </div>
  );
}

import { Link } from "react-router";
import { localMode } from "../api/client";
import { useNotes } from "../api/queries";
import { Badge, Empty } from "../styles/components";
import { Failed } from "./Failed";
import { Loading } from "./Loading";

// The list page: loading, error (with a retry), empty (with one action) and the table, newest first.
const when = (iso: string) => new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" });

export function NotesList() {
  const notes = useNotes();
  return (
    <>
      <title>Notes</title>
      <header className="ui-page-header ui-card ui-tone-inverse">
        <div>
          <p className="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
          <h1 className="ui-h1">Notes</h1>
          <p className="ui-muted">{localMode ? "Your personal notebook, saved in this browser." : "Keep the details you want to come back to."}</p>
        </div>
        <Link className="ui-button ui-button--primary" to="/notes/new">New note</Link>
      </header>
      {notes.isPending ? <Loading what="notes" />
        : notes.isError ? <Failed what="notes" retry={() => void notes.refetch()} />
        : notes.data.notes.length === 0 ? (
          <Empty title="No notes yet">
            <p className="ui-muted">Try a place, a conversation, or an idea. Give it a title so you can find it again.</p>
          </Empty>
        ) : (
          <table className="ui-table">
            <caption className="app-visually-hidden">Notes, newest first</caption>
            <thead>
              <tr><th scope="col">Title</th>{!localMode && <th scope="col">Summary</th>}<th scope="col">Created</th></tr>
            </thead>
            <tbody>
              {notes.data.notes.map((n) => (
                <tr key={n.id}>
                  <td><Link to={`/notes/${n.id}`}>{n.title}</Link></td>
                  {!localMode && <td>{n.summary ? <Badge tone="success">Summarised</Badge> : <Badge>None</Badge>}</td>}
                  <td><time dateTime={n.createdAt}>{when(n.createdAt)}</time></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
    </>
  );
}

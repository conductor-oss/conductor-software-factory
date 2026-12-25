import { Link, useParams } from "react-router";
import { isNotFound, localMode } from "../api/client";
import { useNote, useSummarizeNote } from "../api/queries";
import { Badge, Button, Card } from "../styles/components";
import { Failed } from "./Failed";
import { Loading } from "./Loading";
import { NotFound } from "./NotFound";

// The detail page. "Summarise" asks the API to start the note's summary (a workflow it runs); the summary
// appears on the note when the workflow is done.
export function NoteDetail() {
  const id = useParams().id ?? "";
  const note = useNote(id);
  const summarize = useSummarizeNote(id);

  if (note.isPending) return <Loading what="the note" />;
  if (note.isError) return isNotFound(note.error) ? <NotFound /> : <Failed what="note" retry={() => void note.refetch()} />;
  const n = note.data;
  const running = Boolean(n.workflowId) && !n.summary;
  return (
    <>
      <title>{`${n.title} · Notes`}</title>
      <header className="ui-page-header">
        <div>
          <p className="ui-small"><Link to="/notes">Notes</Link></p>
          <h1 className="ui-h1">{n.title}</h1>
        </div>
        {!localMode && <Button variant="secondary" loading={summarize.isPending} disabled={running || summarize.isPending}
          onClick={() => summarize.mutate()}>
          {running ? "Summarising…" : "Summarise"}
        </Button>}
      </header>
      {summarize.isError ? <p role="alert" className="ui-field__error">The summary could not be started. Try again in a moment.</p> : null}
      <div className="ui-stack">
        {!localMode && <Card>
          <h2 className="ui-h3">Summary</h2>
          {n.summary ? <p>{n.summary}</p>
            : running ? <p className="ui-muted" role="status"><Badge tone="warning">Running</Badge> The summary is on its way; reload to see it.</p>
            : <p className="ui-muted">No summary yet.</p>}
        </Card>}
        <Card>
          <h2 className="ui-h3">Note</h2>
          {n.body ? <p className="app-prose">{n.body}</p> : <p className="ui-muted">This note has no text.</p>}
        </Card>
      </div>
    </>
  );
}

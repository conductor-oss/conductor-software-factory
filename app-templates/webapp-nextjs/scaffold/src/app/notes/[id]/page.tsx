import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Badge, Button, Card } from "@/components/ui";
import { notes } from "@/server";
import { summarizeNote } from "../actions";

// The detail page. "Summarise" starts the note_summary workflow on Conductor; its worker writes the summary.
export const dynamic = "force-dynamic";

type Props = { params: Promise<{ id: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const note = await notes().get((await params).id);
  return { title: note?.title ?? "Note not found" };
}

export default async function NotePage({ params }: Props) {
  const note = await notes().get((await params).id);
  if (!note) notFound();
  const running = Boolean(note.workflowId) && !note.summary;
  const summariesEnabled = Boolean(process.env.CONDUCTOR_SERVER_URL);
  return (
    <>
      <header className="ui-page-header">
        <div>
          <p className="ui-small"><Link href="/notes">Notes</Link></p>
          <h1 className="ui-h1">{note.title}</h1>
        </div>
        {summariesEnabled && <form action={summarizeNote.bind(null, note.id)}>
          <Button type="submit" variant="secondary" disabled={running}>{running ? "Summarising…" : "Summarise"}</Button>
        </form>}
      </header>
      <div className="ui-stack">
        {(summariesEnabled || note.summary) && <Card>
          <h2 className="ui-h3">Summary</h2>
          {note.summary ? <p>{note.summary}</p>
            : running ? <p className="ui-muted" role="status"><Badge tone="warning">Running</Badge> The summary is on its way; reload to see it.</p>
            : <p className="ui-muted">No summary yet.</p>}
        </Card>}
        <Card>
          <h2 className="ui-h3">Note</h2>
          {note.body ? <p className="app-prose">{note.body}</p> : <p className="ui-muted">This note has no text.</p>}
        </Card>
      </div>
    </>
  );
}

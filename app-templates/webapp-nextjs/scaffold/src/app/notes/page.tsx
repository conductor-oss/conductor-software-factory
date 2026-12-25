import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { Badge, Empty, Skeleton } from "@/components/ui";
import { notes } from "@/server";

// The list page: the header renders at once, the table streams in when the database answers (its loading state is
// the Suspense fallback). A Server Component reads the service directly: no fetch to its own API.
export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "Notes" };

const when = (iso: string) => new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" });

export default function NotesPage() {
  return (
    <>
      <header className="ui-page-header ui-card ui-tone-inverse">
        <div>
          <p className="ui-eyebrow">Personal collection &nbsp; / &nbsp; Vol. 01</p>
          <h1 className="ui-h1">Notes</h1>
          <p className="ui-muted">Keep the details you want to come back to.</p>
        </div>
        <Link className="ui-button ui-button--primary" href="/notes/new">New note</Link>
      </header>
      <Suspense fallback={<NotesLoading />}>
        <NotesTable />
      </Suspense>
    </>
  );
}

function NotesLoading() {
  return (
    <div className="ui-stack" aria-busy="true">
      <span className="app-visually-hidden" role="status">Loading notes…</span>
      <Skeleton height={44} />
      <Skeleton height={44} />
      <Skeleton height={44} />
    </div>
  );
}

async function NotesTable() {
  const list = await notes().list(50);
  if (list.length === 0) {
    return (
      <Empty title="No notes yet">
        <p className="ui-muted">Try a place, a conversation, or an idea. Give it a title so you can find it again.</p>
      </Empty>
    );
  }
  return (
    <table className="ui-table">
      <caption className="app-visually-hidden">Notes, newest first</caption>
      <thead>
        <tr><th scope="col">Title</th><th scope="col">Summary</th><th scope="col">Created</th></tr>
      </thead>
      <tbody>
        {list.map((n) => (
          <tr key={n.id}>
            <td><Link href={`/notes/${n.id}`}>{n.title}</Link></td>
            <td>{n.summary ? <Badge tone="success">Summarised</Badge> : <Badge>None</Badge>}</td>
            <td><time dateTime={n.createdAt}>{when(n.createdAt)}</time></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

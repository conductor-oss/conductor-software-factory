import type { Metadata } from "next";
import { NoteForm } from "@/components/NoteForm";
import { Card } from "@/components/ui";
import { createNote } from "../actions";

export const metadata: Metadata = { title: "New note" };

export default function NewNotePage() {
  return (
    <>
      <header className="ui-page-header">
        <h1 className="ui-h1">New note</h1>
      </header>
      <Card>
        <NoteForm action={createNote} />
      </Card>
    </>
  );
}

"use server";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import type { NoteFormState } from "@/components/NoteForm";
import { notes } from "@/server";

// Server Actions: the UI's mutations. They call the same service as the JSON API under app/api, so a rule is
// enforced once whichever way a note arrives.

export async function createNote(_state: NoteFormState, form: FormData): Promise<NoteFormState> {
  const values = { title: String(form.get("title") ?? ""), body: String(form.get("body") ?? "") };
  const result = await notes().create(values);
  if (!result.ok) return { errors: result.errors, values };
  revalidatePath("/notes");
  redirect(`/notes/${result.note.id}`);
}

export async function summarizeNote(id: string): Promise<void> {
  await notes().requestSummary(id);
  revalidatePath(`/notes/${id}`);
}

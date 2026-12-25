import { http, HttpResponse } from "msw";
import type { NewNote, Note } from "../api/types";

// The API as api/openapi.yaml describes it, in memory, for the tests (MSW intercepts fetch; no network). A test
// that needs another answer (an error, an empty list) adds a handler with server.use().
export const API = "http://api.test";
export const notes: Note[] = [];

export function seed(...titles: string[]): Note[] {
  notes.length = 0;
  titles.forEach((title, i) =>
    notes.push({ id: `00000000-0000-4000-8000-00000000000${i}`, title, body: `${title} body.`, summary: null, workflowId: null,
      createdAt: new Date(Date.UTC(2026, 0, 1 + i)).toISOString() }));
  notes.reverse();
  return notes;
}

const notFound = () => HttpResponse.json({ error: { code: "not_found", message: "No note has this id." } }, { status: 404 });

export const handlers = [
  http.get(`${API}/api/notes`, () => HttpResponse.json({ notes })),
  http.post(`${API}/api/notes`, async ({ request }) => {
    const input = (await request.json()) as NewNote;
    if (!input.title?.trim()) {
      return HttpResponse.json({ error: { code: "invalid", message: "The note is not valid.", fields: { title: "Enter a title." } } }, { status: 400 });
    }
    const note: Note = { id: crypto.randomUUID(), title: input.title, body: input.body ?? "", summary: null, workflowId: null,
      createdAt: new Date().toISOString() };
    notes.unshift(note);
    return HttpResponse.json(note, { status: 201, headers: { location: `/api/notes/${note.id}` } });
  }),
  http.get(`${API}/api/notes/:id`, ({ params }) => {
    const note = notes.find((n) => n.id === params.id);
    return note ? HttpResponse.json(note) : notFound();
  }),
  http.post(`${API}/api/notes/:id/summarize`, ({ params }) => {
    const note = notes.find((n) => n.id === params.id);
    if (!note) return notFound();
    note.workflowId = "wf-1";
    return HttpResponse.json({ workflowId: "wf-1" }, { status: 202 });
  }),
];

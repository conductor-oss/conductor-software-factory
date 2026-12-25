import type { ErrorBody, NewNote, Note, NotesPage, SummaryStarted } from "./types";

// The typed API client: the only place the front end calls the API. Each function is one operation of
// api/openapi.yaml (`operations` names them; src/api/contract.test.ts checks them against the file). The base URL
// is VITE_API_BASE_URL (.env.example); unset, notes stay in this browser.

export const operations = {
  listNotes: { method: "GET", path: "/api/notes" },
  createNote: { method: "POST", path: "/api/notes" },
  getNote: { method: "GET", path: "/api/notes/{id}" },
  summarizeNote: { method: "POST", path: "/api/notes/{id}/summarize" },
} as const;

type Operation = keyof typeof operations;

/** An answer outside 2xx, in the API's error shape: status, code, message and any field errors. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export const isNotFound = (e: unknown) => e instanceof ApiError && e.status === 404;

const base = () => String(import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

function url(op: Operation, params: Record<string, string> = {}, query?: Record<string, string | number>) {
  const path = operations[op].path.replace(/\{(\w+)\}/g, (_, k: string) => encodeURIComponent(params[k] ?? ""));
  const search = query ? `?${new URLSearchParams(Object.entries(query).map(([k, v]) => [k, String(v)]))}` : "";
  return `${base()}${path}${search}`;
}

async function call<T>(op: Operation, init: { params?: Record<string, string>; query?: Record<string, number>; body?: unknown } = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url(op, init.params, init.query), {
      method: operations[op].method,
      headers: init.body === undefined ? { accept: "application/json" } : { accept: "application/json", "content-type": "application/json" },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
  } catch {
    throw new ApiError(0, "unreachable", "The service cannot be reached. Check your connection and try again.");
  }
  const text = await res.text();
  const data = text ? (JSON.parse(text) as unknown) : undefined;
  if (!res.ok) {
    const e = (data as Partial<ErrorBody> | undefined)?.error;
    throw new ApiError(res.status, e?.code ?? "error", e?.message ?? res.statusText, e?.fields);
  }
  return data as T;
}

const remote = {
  listNotes: (limit = 50) => call<NotesPage>("listNotes", { query: { limit } }),
  createNote: (note: NewNote) => call<Note>("createNote", { body: note }),
  getNote: (id: string) => call<Note>("getNote", { params: { id } }),
  summarizeNote: (id: string) => call<SummaryStarted>("summarizeNote", { params: { id } }),
};

const shelf = "fieldnotes.v1";
const read = (): Note[] => JSON.parse(localStorage.getItem(shelf) ?? "[]");
const localNote = (id: string) => {
  const note = read().find(entry => entry.id === id);
  if (!note) throw new ApiError(404, "not_found", "No note has this id.");
  return note;
};

export const localMode = !String(import.meta.env.VITE_API_BASE_URL ?? "").trim();
export const api: typeof remote = localMode ? {
  async listNotes(limit = 50) { return { notes: read().slice(0, limit) }; },
  async getNote(id) { return localNote(id); },
  async createNote(input) {
    const note: Note = { id: crypto.randomUUID(), title: input.title, body: input.body ?? "", createdAt: new Date().toISOString(), summary: null, workflowId: null };
    localStorage.setItem(shelf, JSON.stringify([note, ...read()]));
    return note;
  },
  async summarizeNote() { throw new ApiError(503, "offline", "Connect a notes service to request a summary."); },
} : remote;

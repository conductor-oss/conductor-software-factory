// The only place the front end calls the API (api/openapi.yaml). Every call goes through request(), which turns an
// RFC 9457 problem (application/problem+json: title, status, detail and, for a broken rule, field) into an ApiError.
export type Note = { id: number; title: string; body: string; wordCount: number | null; createdAt: string };
export type NotePage = { items: Note[]; next: number | null };
export type NewNote = { title: string; body?: string };

export class ApiError extends Error {
  constructor(public status: number, message: string, public field?: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { accept: "application/json", "content-type": "application/json", ...init?.headers },
  });
  const text = await res.text();
  let body: any = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = null; // not JSON: a proxy's error page while the API starts
  }
  if (!res.ok) {
    throw new ApiError(res.status, body?.detail ?? body?.title ?? res.statusText, body?.field);
  }
  return body as T;
}

export const listNotes = (limit = 20, before?: number) =>
  request<NotePage>(`/api/v1/notes?limit=${limit}${before === undefined ? "" : `&before=${before}`}`);
export const getNote = (id: number) => request<Note>(`/api/v1/notes/${id}`);
export const createNote = (note: NewNote) =>
  request<Note>("/api/v1/notes", { method: "POST", body: JSON.stringify(note) });

// The only place the front end calls the API (the Go service in api/, described by api/openapi.yaml). Every call goes
// through request(), which turns an RFC 9457 problem (application/problem+json) into an ApiError.
export type Note = { id: number; title: string; body: string; wordCount: number | null; createdAt: string };
export type Page = { items: Note[]; next: number | null };
export type NewNote = { title: string; body: string };

export class ApiError extends Error {
  constructor(public status: number, message: string, public field?: string) {
    super(message);
  }
}

export async function request<T>(path: string, init?: RequestInit, fetcher: typeof fetch = fetch): Promise<T> {
  const res = await fetcher(path, { ...init, headers: { "content-type": "application/json", ...init?.headers } });
  const text = await res.text();
  const body = text ? JSON.parse(text) : null;
  if (!res.ok) {
    throw new ApiError(res.status, body?.detail ?? body?.title ?? res.statusText, body?.field);
  }
  return body as T;
}

export const listNotes = (before?: number) =>
  request<Page>(`/api/v1/notes?limit=20${before ? `&before=${before}` : ""}`);
export const createNote = (note: NewNote) =>
  request<Note>("/api/v1/notes", { method: "POST", body: JSON.stringify(note) });

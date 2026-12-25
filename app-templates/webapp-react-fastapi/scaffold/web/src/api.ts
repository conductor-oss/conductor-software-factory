// The only place the front end calls the API. Every call goes through request(), which turns the API's RFC 9457
// problem details (application/problem+json: type, title, status, detail, errors) into an ApiError.
export type Note = { id: number; title: string; body: string; created_at: string };
export type NotePage = { items: Note[]; limit: number; offset: number };
export type FieldError = { location: (string | number)[]; message: string };

export class ApiError extends Error {
  constructor(
    public status: number,
    public title: string,
    detail: string,
    public errors: FieldError[] = [],
  ) {
    super(detail);
  }
}

type Fetch = typeof fetch;

export async function request<T>(path: string, init?: RequestInit, fetcher: Fetch = fetch): Promise<T> {
  const res = await fetcher(path, { ...init, headers: { "content-type": "application/json", ...init?.headers } });
  const text = res.status === 204 ? "" : await res.text();
  const body = text ? JSON.parse(text) : null;
  if (!res.ok) {
    throw new ApiError(res.status, body?.title ?? res.statusText, body?.detail ?? res.statusText, body?.errors ?? []);
  }
  return body as T;
}

export const ready = (fetcher?: Fetch) => request<{ status: string }>("/readyz", undefined, fetcher);
export const listNotes = (fetcher?: Fetch) => request<NotePage>("/api/v1/notes", undefined, fetcher);
export const createNote = (title: string, body: string, fetcher?: Fetch) =>
  request<Note>("/api/v1/notes", { method: "POST", body: JSON.stringify({ title, body }) }, fetcher);

// The only place the front end calls the server. Every call goes through request(), which turns the API's error
// shape ({"error": {"code", "message"}}) into an ApiError.
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { headers: { "content-type": "application/json" }, ...init });
  const body = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(res.status, body?.error?.code ?? "error", body?.error?.message ?? res.statusText);
  }
  return body as T;
}

export type Status = { status: string; database: string; migrations: string[] };

export const health = () => request<{ status: string }>("/healthz");
export const status = () => request<Status>("/api/status");

export type Note = { id: string; title: string; body: string };
export const notes = () => request<Note[]>("/api/notes");
export const addNote = (title: string, body: string) => request<Note>("/api/notes", { method: "POST", body: JSON.stringify({ title, body }) });

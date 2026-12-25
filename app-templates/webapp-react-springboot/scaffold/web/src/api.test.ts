import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, createNote, listNotes } from "./api";

const reply = (status: number, body: unknown, type = "application/json") =>
  vi.fn(async () => new Response(JSON.stringify(body), { status, headers: { "content-type": type } }));

afterEach(() => vi.unstubAllGlobals());

describe("api", () => {
  it("creates a note by POSTing its JSON to /api/v1/notes", async () => {
    const fetch = reply(201, { id: 1, title: "Groceries", body: "milk", wordCount: null, createdAt: "2026-01-01T00:00:00Z" });
    vi.stubGlobal("fetch", fetch);
    const note = await createNote({ title: "Groceries", body: "milk" });
    expect(note.id).toBe(1);
    expect(fetch).toHaveBeenCalledWith("/api/v1/notes", expect.objectContaining({ method: "POST",
      body: JSON.stringify({ title: "Groceries", body: "milk" }) }));
  });

  it("turns a 422 problem into an ApiError naming the field", async () => {
    vi.stubGlobal("fetch", reply(422, { status: 422, title: "Unprocessable Content", detail: "title: is required",
      field: "title" }, "application/problem+json"));
    const err = await createNote({ title: "" }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 422, field: "title", message: "title: is required" });
  });

  it("asks for the page below the cursor", async () => {
    const fetch = reply(200, { items: [], next: null });
    vi.stubGlobal("fetch", fetch);
    await listNotes(10, 42);
    expect(fetch).toHaveBeenCalledWith("/api/v1/notes?limit=10&before=42", expect.anything());
  });
});

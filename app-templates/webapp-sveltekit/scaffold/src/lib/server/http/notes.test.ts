import { describe, expect, it, vi } from "vitest";
import { memoryStore } from "../../../test/fakes";
import { notesService } from "../service/notes";
import { healthz, notesApi, readyz } from "./notes";

function setup() {
  const store = memoryStore();
  const startWorkflow = vi.fn(async () => "wf-1");
  const api = notesApi(() => notesService({ store, startWorkflow }));
  return { store, startWorkflow, api };
}

const post = (body: string) => new Request("http://app.test/api/notes", { method: "POST", body, headers: { "content-type": "application/json" } });

describe("the notes API", () => {
  it("creates a note and answers 201 with it and its location", async () => {
    const { api } = setup();
    const res = await api.create(post(JSON.stringify({ title: "Hello", body: "World." })));
    expect(res.status).toBe(201);
    const note = await res.json();
    expect(note).toMatchObject({ title: "Hello", body: "World.", summary: null });
    expect(res.headers.get("location")).toBe(`/api/notes/${note.id}`);
  });

  it("refuses an invalid note with 400 and the field errors in the error shape", async () => {
    const { api } = setup();
    const res = await api.create(post(JSON.stringify({ title: "" })));
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: { code: "invalid", message: "The note is not valid.", fields: { title: "Enter a title." } } });
  });

  it("refuses a body that is not JSON with 400", async () => {
    const res = await setup().api.create(post("{nope"));
    expect(res.status).toBe(400);
    expect((await res.json()).error.code).toBe("invalid_json");
  });

  it("lists the notes, newest first", async () => {
    const { api } = setup();
    await api.create(post(JSON.stringify({ title: "One" })));
    await api.create(post(JSON.stringify({ title: "Two" })));
    const res = await api.list(new Request("http://app.test/api/notes?limit=10"));
    expect((await res.json()).notes.map((n: { title: string }) => n.title)).toEqual(["Two", "One"]);
  });

  it("answers 404 in the error shape for a note that does not exist, or an id that is not one", async () => {
    const { api } = setup();
    for (const id of ["6f1c1b8e-3c1a-4c47-9d38-2a4b8f5f9e10", "not-an-id"]) {
      const res = await api.get(id);
      expect(res.status).toBe(404);
      expect((await res.json()).error.code).toBe("not_found");
    }
  });

  it("starts the note_summary workflow for a note and records its id", async () => {
    const { api, store, startWorkflow } = setup();
    const note = await (await api.create(post(JSON.stringify({ title: "Sum me" })))).json();
    const res = await api.summarize(note.id);
    expect(res.status).toBe(202);
    expect(await res.json()).toEqual({ workflowId: "wf-1" });
    expect(startWorkflow).toHaveBeenCalledWith("note_summary", { noteId: note.id }, note.id);
    expect(store.notes[0].workflowId).toBe("wf-1");
  });

  it("answers 500 without internals when the store fails", async () => {
    const api = notesApi(() => ({ list: async () => { throw new Error("connection refused at 10.0.0.1"); } }) as never);
    const res = await api.list(new Request("http://app.test/api/notes"));
    expect(res.status).toBe(500);
    expect(JSON.stringify(await res.json())).not.toContain("10.0.0.1");
  });
});

describe("health", () => {
  it("is live while the process runs", async () => {
    expect((await healthz().json()).status).toBe("ok");
  });

  it("is ready only when the database answers", async () => {
    expect((await readyz(() => ({ query: async () => ({}) as never }))).status).toBe(200);
    const down = await readyz(() => ({ query: async () => { throw new Error("down"); } }));
    expect(down.status).toBe(503);
    expect((await down.json()).error.code).toBe("not_ready");
  });
});

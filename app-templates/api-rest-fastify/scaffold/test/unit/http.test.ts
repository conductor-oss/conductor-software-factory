import { describe, expect, it } from "vitest";
import { buildApp } from "../../src/app.js";
import { MemoryNoteStore, RecordingWorkflows } from "../fakes.js";

const app = (ping: () => Promise<void> = () => Promise.resolve()) =>
  buildApp({ notes: new MemoryNoteStore(), workflows: new RecordingWorkflows(), readiness: { ping } });

describe("the HTTP API", () => {
  it("creates a note with 201, a Location header and the started workflow's id, then reads it back", async () => {
    const api = await app();
    const created = await api.inject({ method: "POST", url: "/api/v1/notes", payload: { title: "Plan", body: "ship it" } });
    expect(created.statusCode).toBe(201);
    const note = created.json<{ id: string; title: string; workflowId: string }>();
    expect(created.headers.location).toBe(`/api/v1/notes/${note.id}`);
    expect(note).toMatchObject({ title: "Plan", body: "ship it", workflowId: "wf-1" });

    const read = await api.inject({ method: "GET", url: `/api/v1/notes/${note.id}` });
    expect(read.statusCode).toBe(200);
    expect(read.json()).toEqual({ id: note.id, title: "Plan", body: "ship it", createdAt: expect.any(String) as unknown });

    const list = await api.inject({ method: "GET", url: "/api/v1/notes?limit=5" });
    expect(list.json<{ items: unknown[] }>().items).toHaveLength(1);
  });

  it("answers a body that breaks the schema with a 400 problem naming the field", async () => {
    const res = await (await app()).inject({ method: "POST", url: "/api/v1/notes", payload: { body: "no title" } });
    expect(res.statusCode).toBe(400);
    expect(res.headers["content-type"]).toMatch(/^application\/problem\+json/);
    expect(res.json()).toMatchObject({ status: 400, title: "Bad Request", instance: "/api/v1/notes" });
    expect(JSON.stringify(res.json())).toContain("title");
  });

  it("answers a rule the domain refuses with a 400 problem", async () => {
    const res = await (await app()).inject({ method: "POST", url: "/api/v1/notes", payload: { title: "   " } });
    expect(res.statusCode).toBe(400);
    expect(res.json()).toMatchObject({ detail: "title must not be blank" });
  });

  it("answers an unknown note and an unknown route with a 404 problem", async () => {
    const api = await app();
    const note = await api.inject({ method: "GET", url: "/api/v1/notes/00000000-0000-4000-8000-000000000000" });
    expect(note.statusCode).toBe(404);
    expect(note.headers["content-type"]).toMatch(/^application\/problem\+json/);
    const route = await api.inject({ method: "GET", url: "/api/v1/nothing" });
    expect(route.statusCode).toBe(404);
    expect(route.json()).toMatchObject({ status: 404, type: "/problems/not-found" });
  });

  it("is live always, and ready only while the database answers", async () => {
    expect((await (await app()).inject({ method: "GET", url: "/healthz" })).statusCode).toBe(200);
    expect((await (await app()).inject({ method: "GET", url: "/readyz" })).statusCode).toBe(200);
    const down = await (await app(() => Promise.reject(new Error("connection refused")))).inject({ method: "GET", url: "/readyz" });
    expect(down.statusCode).toBe(503);
    expect(down.json()).toMatchObject({ status: 503, detail: "the database does not answer" });
  });

  it("publishes an OpenAPI document generated from the route schemas", async () => {
    const doc = (await (await app()).inject({ method: "GET", url: "/openapi.json" })).json<{
      openapi: string;
      paths: Record<string, Record<string, { operationId?: string }>>;
    }>();
    expect(doc.openapi).toMatch(/^3\./);
    expect(doc.paths["/api/v1/notes"]?.post?.operationId).toBe("createNote");
    expect(doc.paths["/api/v1/notes/{id}"]?.get?.operationId).toBe("getNote");
    expect(doc.paths["/openapi.json"]).toBeUndefined();
  });
});

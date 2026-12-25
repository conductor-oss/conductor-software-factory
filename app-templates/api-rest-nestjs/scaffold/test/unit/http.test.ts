import type { INestApplication } from "@nestjs/common";
import { Test } from "@nestjs/testing";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppModule } from "../../src/app.module.js";
import { KYSELY } from "../../src/database/database.js";
import { DatabaseHealthIndicator } from "../../src/health/database.health.js";
import { NotesStore } from "../../src/notes/note.js";
import { setupApp } from "../../src/setup.js";
import { CONDUCTOR_CLIENT } from "../../src/workflows/conductor.js";
import { WorkflowStarter } from "../../src/workflows/workflow-starter.js";
import { MemoryNotesStore, RecordingWorkflows } from "../fakes.js";

// ConfigModule.forRoot validates the environment when app.module is first imported, before any test runs, so the
// settings are set in vi.hoisted (which runs ahead of the imports above), not in start().
vi.hoisted(() => {
  process.env.DATABASE_URL = "postgres://unused@127.0.0.1:1/unused";
  process.env.CONDUCTOR_SERVER_URL = "http://127.0.0.1:1/api";
});

// The real app (every module, the ValidationPipe, the problem filter, swagger) listening on a free port, with the
// store, Conductor and the database check bound to stand-ins.
let app: INestApplication | undefined;

async function start(databaseUp = true): Promise<string> {
  const moduleRef = await Test.createTestingModule({ imports: [AppModule] })
    .overrideProvider(KYSELY)
    .useValue({ destroy: () => Promise.resolve() })
    .overrideProvider(CONDUCTOR_CLIENT)
    .useValue({})
    .overrideProvider(NotesStore)
    .useValue(new MemoryNotesStore())
    .overrideProvider(WorkflowStarter)
    .useValue(new RecordingWorkflows())
    .overrideProvider(DatabaseHealthIndicator)
    .useValue({ isUp: () => Promise.resolve({ database: { status: databaseUp ? "up" : "down" } }) })
    .compile();
  app = moduleRef.createNestApplication({ logger: false });
  setupApp(app);
  await app.listen(0, "127.0.0.1");
  return app.getUrl();
}

afterEach(async () => {
  await app?.close();
  app = undefined;
});

const post = (url: string, body: unknown) =>
  fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

describe("the HTTP API", () => {
  it("creates a note with 201 and the started workflow's id, then reads it back and lists it", async () => {
    const base = await start();
    const created = await post(`${base}/api/v1/notes`, { title: "Plan", body: "ship it" });
    expect(created.status).toBe(201);
    const note = (await created.json()) as { id: string; workflowId: string };
    expect(note).toMatchObject({ title: "Plan", body: "ship it", workflowId: "wf-1" });

    const read = await fetch(`${base}/api/v1/notes/${note.id}`);
    expect(read.status).toBe(200);
    expect(await read.json()).toEqual({ id: note.id, title: "Plan", body: "ship it", createdAt: expect.any(String) as unknown });

    const list = (await (await fetch(`${base}/api/v1/notes?limit=5`)).json()) as { items: unknown[] };
    expect(list.items).toHaveLength(1);
  });

  it("answers a body that breaks the DTO with a 400 problem naming each field", async () => {
    const base = await start();
    const res = await post(`${base}/api/v1/notes`, { body: 7, extra: true });
    expect(res.status).toBe(400);
    expect(res.headers.get("content-type")).toMatch(/^application\/problem\+json/);
    const problem = (await res.json()) as { title: string; instance: string; errors: { path: string }[] };
    expect(problem).toMatchObject({ status: 400, title: "Bad Request", instance: "/api/v1/notes" });
    expect(problem.errors.map((e) => e.path)).toEqual(expect.arrayContaining(["/title", "/body", "/extra"]));
  });

  it("answers a rule the service refuses, and a limit out of range, with a 400 problem", async () => {
    const base = await start();
    const blank = await post(`${base}/api/v1/notes`, { title: "   " });
    expect(blank.status).toBe(400);
    expect(await blank.json()).toMatchObject({ detail: "title must not be blank" });
    expect((await fetch(`${base}/api/v1/notes?limit=0`)).status).toBe(400);
  });

  it("answers an unknown note, a malformed id and an unknown route as problems", async () => {
    const base = await start();
    const missing = await fetch(`${base}/api/v1/notes/00000000-0000-4000-8000-000000000000`);
    expect(missing.status).toBe(404);
    expect(missing.headers.get("content-type")).toMatch(/^application\/problem\+json/);
    expect((await fetch(`${base}/api/v1/notes/not-a-uuid`)).status).toBe(400);
    const route = await fetch(`${base}/api/v1/nothing`);
    expect(route.status).toBe(404);
    expect(await route.json()).toMatchObject({ status: 404, type: "/problems/not-found" });
  });

  it("is live always, and ready only while the database answers", async () => {
    const up = await start();
    expect((await fetch(`${up}/healthz`)).status).toBe(200);
    expect((await fetch(`${up}/readyz`)).status).toBe(200);
    await app?.close();
    const down = await start(false);
    const res = await fetch(`${down}/readyz`);
    expect(res.status).toBe(503);
    expect(await res.json()).toMatchObject({ status: 503, detail: "a dependency does not answer", checks: { database: { status: "down" } } });
  });

  it("publishes an OpenAPI document generated from the controllers and DTOs", async () => {
    const base = await start();
    const doc = (await (await fetch(`${base}/openapi.json`)).json()) as {
      openapi: string;
      paths: Record<string, Record<string, { operationId?: string }>>;
      components: { schemas: Record<string, unknown> };
    };
    expect(doc.openapi).toMatch(/^3\./);
    expect(doc.paths["/api/v1/notes"]?.post?.operationId).toBe("createNote");
    expect(doc.paths["/api/v1/notes/{id}"]?.get?.operationId).toBe("getNote");
    expect(Object.keys(doc.components.schemas)).toEqual(expect.arrayContaining(["CreateNoteDto", "NoteDto", "ProblemDto"]));
  });
});

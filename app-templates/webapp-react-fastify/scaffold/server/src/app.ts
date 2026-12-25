import Fastify, { type FastifyError, type FastifyInstance } from "fastify";
import { randomUUID } from "node:crypto";
import type { Db } from "./db.js";
import { migrations } from "./migrations.js";

// buildApp: every route, with its dependencies passed in, so tests drive it with app.inject() and no network.
export function buildApp(deps: { db?: Db; database?: string; logger?: boolean } = {}): FastifyInstance {
  const app = Fastify({ logger: deps.logger ?? false });

  app.setErrorHandler((err: FastifyError, _req, reply) => {
    const status = err.statusCode && err.statusCode >= 400 ? err.statusCode : 500;
    if (status === 500) app.log.error(err);
    reply.status(status).send({ error: { code: err.code ?? "internal", message: status === 500 ? "internal error" : err.message } });
  });

  app.get("/healthz", async () => ({ status: "ok" }));

  app.get("/readyz", async (_req, reply) => {
    if (!deps.db) return reply.status(503).send({ error: { code: "no_database", message: "no database configured" } });
    await deps.db.query("select 1");
    return { status: "ready" };
  });

  app.get("/api/status", async (_req, reply) => {
    if (!deps.db) return reply.status(503).send({ error: { code: "no_database", message: "no database configured" } });
    return { status: "ok", database: deps.database ?? "unknown", migrations: await migrations(deps.db) };
  });

  app.get("/api/notes", async (_req, reply) => {
    if (!deps.db) return reply.code(503).send({ error: { message: "Notebook unavailable" } });
    return (await deps.db.query("select id, title, body from notes order by created_at desc, id desc")).rows;
  });
  app.post<{ Body: { title: string; body: string } }>("/api/notes", { schema: { body: {
    type: "object", required: ["title", "body"], properties: { title: { type: "string", pattern: "\\S", maxLength: 200 }, body: { type: "string", maxLength: 10000 } },
  } } }, async (req, reply) => {
    if (!deps.db) return reply.code(503).send({ error: { message: "Notebook unavailable" } });
    const note = { id: randomUUID(), title: req.body.title.trim(), body: req.body.body.trim() };
    await deps.db.query("insert into notes (id,title,body,created_at) values ($1,$2,$3,$4)", [note.id,note.title,note.body,new Date().toISOString()]);
    return reply.code(201).send(note);
  });
  return app;
}

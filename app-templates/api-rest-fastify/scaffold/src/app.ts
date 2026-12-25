import swagger from "@fastify/swagger";
import Fastify, { type FastifyBaseLogger, type FastifyInstance } from "fastify";
import { NoteService, type NoteStore, type WorkflowStarter } from "./domain/notes.js";
import { installErrorHandling } from "./errors.js";
import { healthRoutes, type Readiness } from "./routes/health.js";
import { noteRoutes } from "./routes/notes.js";

export type AppDeps = {
  notes: NoteStore;
  workflows: WorkflowStarter;
  readiness: Readiness;
  /** pino; tests leave it out and the app logs nothing. */
  logger?: FastifyBaseLogger;
};

// buildApp: every route, with what it needs passed in, so tests drive it with app.inject() and no network.
export async function buildApp(deps: AppDeps): Promise<FastifyInstance> {
  // pluginTimeout 0: no deadline on loading a plugin (Fastify's default stops the start after 10 s).
  const app: FastifyInstance = deps.logger
    ? Fastify({ loggerInstance: deps.logger, pluginTimeout: 0 })
    : Fastify({ logger: false, pluginTimeout: 0 });

  // Registered before any route: @fastify/swagger collects each route's schema as it is added.
  await app.register(swagger, {
    openapi: {
      openapi: "3.1.0",
      info: { title: "API", version: "0.1.0" },
      tags: [{ name: "notes" }, { name: "health" }],
    },
  });
  installErrorHandling(app);

  healthRoutes(app, deps.readiness);
  noteRoutes(app, new NoteService(deps.notes, deps.workflows));
  app.get("/openapi.json", { schema: { hide: true } }, (_request, reply) => reply.send(app.swagger()));

  await app.ready();
  return app;
}

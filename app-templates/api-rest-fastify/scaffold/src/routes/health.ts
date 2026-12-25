import { Type } from "@sinclair/typebox";
import type { FastifyInstance } from "fastify";
import { Problem, sendProblem } from "../errors.js";

/** Whether the service's dependencies answer: the database. */
export type Readiness = { ping: () => Promise<void> };

const Status = Type.Object({ status: Type.String() });

export function healthRoutes(app: FastifyInstance, readiness: Readiness): void {
  // Liveness: the process runs and serves HTTP. It checks nothing else, so a database outage never restarts it.
  app.get("/healthz", { schema: { operationId: "health", tags: ["health"], response: { 200: Status } } }, (_request, reply) =>
    reply.send({ status: "ok" }),
  );

  // Readiness: send traffic only while the database answers.
  app.get(
    "/readyz",
    { schema: { operationId: "ready", tags: ["health"], response: { 200: Status, 503: Problem } } },
    async (request, reply) => {
      try {
        await readiness.ping();
      } catch (err) {
        request.log.warn({ err }, "not ready: the database does not answer");
        return sendProblem(reply, request, 503, "the database does not answer");
      }
      return { status: "ready" };
    },
  );
}

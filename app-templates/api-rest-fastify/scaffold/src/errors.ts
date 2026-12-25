import { Type, type Static } from "@sinclair/typebox";
import type { FastifyError, FastifyInstance, FastifyReply, FastifyRequest } from "fastify";
import { DomainError, type DomainErrorKind } from "./domain/errors.js";

// Every error the API returns is an RFC 9457 problem, made here and nowhere else.

export const Problem = Type.Object(
  {
    type: Type.String(),
    title: Type.String(),
    status: Type.Integer(),
    detail: Type.String(),
    instance: Type.String(),
    errors: Type.Optional(Type.Array(Type.Object({ path: Type.String(), message: Type.String() }))),
  },
  { description: "RFC 9457 problem details" },
);
export type Problem = Static<typeof Problem>;

const STATUS: Record<DomainErrorKind, number> = { invalid: 400, "not-found": 404, conflict: 409 };
const TITLES: Record<number, string> = {
  400: "Bad Request",
  404: "Not Found",
  405: "Method Not Allowed",
  409: "Conflict",
  415: "Unsupported Media Type",
  500: "Internal Server Error",
  503: "Service Unavailable",
};

const slug = (title: string) => title.toLowerCase().replace(/[^a-z0-9]+/g, "-");

export function sendProblem(
  reply: FastifyReply,
  request: FastifyRequest,
  status: number,
  detail: string,
  errors?: Problem["errors"],
): FastifyReply {
  const title = TITLES[status] ?? (status >= 500 ? "Server Error" : "Client Error");
  const body: Problem = { type: `/problems/${slug(title)}`, title, status, detail, instance: request.url, ...(errors ? { errors } : {}) };
  return reply.status(status).type("application/problem+json").send(body);
}

export function installErrorHandling(app: FastifyInstance): void {
  app.setErrorHandler((err: FastifyError, request, reply) => {
    if (err instanceof DomainError) return sendProblem(reply, request, STATUS[err.kind], err.message);
    if (err.validation) {
      const errors = err.validation.map((v) => ({ path: v.instancePath || (typeof v.params?.missingProperty === "string" ? `/${v.params.missingProperty}` : ""), message: v.message ?? "is not valid" }));
      return sendProblem(reply, request, 400, err.message, errors);
    }
    const status = err.statusCode && err.statusCode >= 400 && err.statusCode < 500 ? err.statusCode : 500;
    if (status === 500) {
      // The cause goes to the log, never to the caller.
      request.log.error({ err }, "request failed");
      return sendProblem(reply, request, 500, "the request could not be completed");
    }
    return sendProblem(reply, request, status, err.message);
  });
  app.setNotFoundHandler((request, reply) => sendProblem(reply, request, 404, `no route ${request.method} ${request.url}`));
}

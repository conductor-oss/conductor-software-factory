import type { Db } from "../db";
import { listLimit } from "../../shared/domain/notes";
import { errorFields, log } from "../log";
import type { NotesService } from "../service/notes";

// The JSON API over web-standard Request and Response: the handlers under server/api only wire these to the
// real service (through h3's toWebRequest), so the tests drive the HTTP layer with no server, no database and no network.
// Every error is {"error": {"code", "message"}} (plus "fields" for a validation error) with a fitting status.

export const json = (status: number, body: unknown, headers?: HeadersInit) => Response.json(body, { status, headers });

export const problem = (status: number, code: string, message: string, fields?: Record<string, string>) =>
  json(status, { error: { code, message, ...(fields ? { fields } : {}) } });

/** Runs a handler; an unexpected error is logged and answered as a 500 that shows no internals. */
async function guarded(route: string, run: () => Promise<Response>): Promise<Response> {
  try {
    return await run();
  } catch (e) {
    log.error("request failed", { route, ...errorFields(e) });
    return problem(500, "internal", "Something went wrong on our side.");
  }
}

export function notesApi(service: () => NotesService) {
  return {
    list: (req: Request) => guarded("GET /api/notes", async () => {
      const notes = await service().list(listLimit(new URL(req.url).searchParams.get("limit")));
      return json(200, { notes });
    }),

    create: (req: Request) => guarded("POST /api/notes", async () => {
      let body: unknown;
      try {
        body = await req.json();
      } catch {
        return problem(400, "invalid_json", "The request body is not JSON.");
      }
      const result = await service().create(body);
      if (!result.ok) return problem(400, "invalid", "The note is not valid.", result.errors as Record<string, string>);
      return json(201, result.note, { location: `/api/notes/${result.note.id}` });
    }),

    get: (id: string) => guarded("GET /api/notes/:id", async () => {
      const note = await service().get(id);
      return note ? json(200, note) : problem(404, "not_found", "No note has this id.");
    }),

    summarize: (id: string) => guarded("POST /api/notes/:id/summarize", async () => {
      const started = await service().requestSummary(id);
      return started ? json(202, started) : problem(404, "not_found", "No note has this id.");
    }),
  };
}

/** /healthz: 200 while the process runs. /readyz: 200 only when the database answers. */
export const healthz = () => json(200, { status: "ok" });

export async function readyz(db: () => Db): Promise<Response> {
  try {
    await db().query("select 1");
    return json(200, { status: "ready" });
  } catch (e) {
    log.warn("not ready", errorFields(e));
    return problem(503, "not_ready", "The database does not answer.");
  }
}

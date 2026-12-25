import { api } from "#lib/server";
import type { RequestHandler } from "./$types";

// GET /api/notes?limit=50: the newest notes first. POST /api/notes: create one ({title, body}) -> 201.
export const GET: RequestHandler = ({ request }) => api.list(request);
export const POST: RequestHandler = ({ request }) => api.create(request);

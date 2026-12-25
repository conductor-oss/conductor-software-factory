import { api } from "$lib/server";
import type { RequestHandler } from "./$types";

// GET /api/notes/:id: one note, or 404 in the error shape.
export const GET: RequestHandler = ({ params }) => api.get(params.id);

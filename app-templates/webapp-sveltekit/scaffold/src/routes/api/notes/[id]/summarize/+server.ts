import { api } from "$lib/server";
import type { RequestHandler } from "./$types";

// POST /api/notes/:id/summarize: starts the note_summary workflow on Conductor -> 202 {workflowId}.
export const POST: RequestHandler = ({ params }) => api.summarize(params.id);

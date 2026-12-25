import { defineEventHandler, getRouterParam } from "h3";
import { api } from "../../../wiring";

// POST /api/notes/:id/summarize: starts the note_summary workflow on Conductor -> 202 {workflowId}.
export default defineEventHandler((event) => api.summarize(getRouterParam(event, "id") ?? ""));

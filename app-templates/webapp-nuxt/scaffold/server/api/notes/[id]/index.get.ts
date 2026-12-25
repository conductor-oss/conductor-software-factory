import { defineEventHandler, getRouterParam } from "h3";
import { api } from "../../../wiring";

// GET /api/notes/:id: one note, or 404 in the error shape.
export default defineEventHandler((event) => api.get(getRouterParam(event, "id") ?? ""));

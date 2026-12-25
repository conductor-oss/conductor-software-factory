import { defineEventHandler } from "h3";
import { problem } from "../http/notes";

// Any other /api path: 404 in the API's error shape (not Nitro's default error page).
export default defineEventHandler(() => problem(404, "not_found", "No such endpoint."));

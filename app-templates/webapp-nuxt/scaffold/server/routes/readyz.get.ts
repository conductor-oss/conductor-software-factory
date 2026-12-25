import { defineEventHandler } from "h3";
import { readyz } from "../http/notes";
import { getDb } from "../wiring";

// GET /readyz: 200 only when the database answers (readiness).
export default defineEventHandler(() => readyz(getDb));

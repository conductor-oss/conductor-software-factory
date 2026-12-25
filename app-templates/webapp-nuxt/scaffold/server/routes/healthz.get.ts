import { defineEventHandler } from "h3";
import { healthz } from "../http/notes";

// GET /healthz: 200 while the process runs (liveness).
export default defineEventHandler(() => healthz());

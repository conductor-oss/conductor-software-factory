import { healthz } from "#lib/server/http/notes";

// GET /healthz: 200 while the process runs (liveness).
export const GET = () => healthz();

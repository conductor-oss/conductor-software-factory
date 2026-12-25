import { getDb } from "#lib/server";
import { readyz } from "#lib/server/http/notes";

// GET /readyz: 200 only when the database answers (readiness).
export const GET = () => readyz(getDb);

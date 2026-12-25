import { getDb } from "@/server";
import { readyz } from "@/server/http/notes";

// GET /readyz: 200 only when the database answers (readiness).
export const dynamic = "force-dynamic";
export const GET = () => readyz(getDb);

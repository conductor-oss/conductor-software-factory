import { healthz } from "@/server/http/notes";

// GET /healthz: 200 while the process runs (liveness).
export const dynamic = "force-dynamic";
export const GET = () => healthz();

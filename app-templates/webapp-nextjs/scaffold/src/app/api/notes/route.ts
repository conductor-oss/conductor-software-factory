import { api } from "@/server";

// GET /api/notes?limit=50: the newest notes first. POST /api/notes: create one ({title, body}) -> 201.
export const dynamic = "force-dynamic";
export const GET = (req: Request) => api.list(req);
export const POST = (req: Request) => api.create(req);

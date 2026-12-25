import { api } from "@/server";

// GET /api/notes/:id: one note, or 404 in the error shape.
export const dynamic = "force-dynamic";
export async function GET(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  return api.get((await ctx.params).id);
}

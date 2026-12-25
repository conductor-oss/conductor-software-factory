import { api } from "@/server";

// POST /api/notes/:id/summarize: starts the note_summary workflow on Conductor -> 202 {workflowId}.
export const dynamic = "force-dynamic";
export async function POST(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  return api.summarize((await ctx.params).id);
}

import { error } from "@sveltejs/kit";
import { notes } from "#lib/server";
import type { Actions, PageServerLoad } from "./$types";

export const load: PageServerLoad = async ({ params }) => {
  const note = await notes().get(params.id);
  if (!note) error(404, "No note has this id.");
  return { note, summariesEnabled: Boolean(process.env.CONDUCTOR_SERVER_URL) };
};

// "Summarise" starts the note_summary workflow on Conductor; its worker writes the summary.
export const actions: Actions = {
  summarize: async ({ params }) => {
    const started = await notes().requestSummary(params.id);
    if (!started) error(404, "No note has this id.");
    return { started: true };
  },
};

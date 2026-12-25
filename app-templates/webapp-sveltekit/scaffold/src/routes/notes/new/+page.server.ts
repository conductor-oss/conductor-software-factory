import { fail, redirect } from "@sveltejs/kit";
import { notes } from "#lib/server";
import type { Actions } from "./$types";

// The create form's action: the same service as POST /api/notes, so a rule is enforced once. A refused note
// answers 400 with the field errors and what was typed; a saved one redirects to its page.
export const actions: Actions = {
  default: async ({ request }) => {
    const form = await request.formData();
    const values = { title: String(form.get("title") ?? ""), body: String(form.get("body") ?? "") };
    const result = await notes().create(values);
    if (!result.ok) return fail(400, { errors: result.errors, values });
    redirect(303, `/notes/${result.note.id}`);
  },
};

import { startWorkflow } from "./conductor";
import { getDb } from "./db";
import { notesApi } from "./http/notes";
import { notesService } from "./service/notes";
import { notesStore } from "./store/notes";

// The wiring: the real service over the real pool and Conductor. Load functions, form actions and +server.ts
// endpoints take it from here. It is under $lib/server, so SvelteKit refuses to bundle it into the browser.
export const notes = () => notesService({ store: notesStore(getDb()), startWorkflow });
export const api = notesApi(notes);
export { getDb };

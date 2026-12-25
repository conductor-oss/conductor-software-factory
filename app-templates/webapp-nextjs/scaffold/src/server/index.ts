import { startWorkflow } from "./conductor";
import { getDb } from "./db";
import { notesApi } from "./http/notes";
import { notesService } from "./service/notes";
import { notesStore } from "./store/notes";

// The wiring: the real service over the real pool and Conductor. Server Components, Server Actions and route
// handlers take it from here; a Client Component never imports src/server (it would ship pg to the browser).
export const notes = () => notesService({ store: notesStore(getDb()), startWorkflow });
export const api = notesApi(notes);
export { getDb };

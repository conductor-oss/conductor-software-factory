import { startWorkflow } from "./conductor";
import { getDb } from "./db";
import { notesApi } from "./http/notes";
import { notesService } from "./service/notes";
import { notesStore } from "./store/notes";

// The wiring: the real service over the real pool and Conductor. The handlers under server/api and server/routes
// take it from here. Server code is never bundled into the app: the app reaches it only through /api.
export const notes = () => notesService({ store: notesStore(getDb()), startWorkflow });
export const api = notesApi(notes);
export { getDb };

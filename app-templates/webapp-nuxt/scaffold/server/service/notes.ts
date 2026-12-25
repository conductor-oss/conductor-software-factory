import type { StartWorkflow } from "../conductor";
import { isNoteId, validateNewNote, type FieldErrors, type Note } from "../../shared/domain/notes";
import type { NotesStore } from "../store/notes";

// The service: the use cases, over a store and a workflow starter passed in. No HTTP and no SQL here, so the
// server/api handlers, the worker and the tests share one path.

export const SUMMARY_WORKFLOW = "note_summary";

export type CreateResult = { ok: true; note: Note } | { ok: false; errors: FieldErrors };

export function notesService(deps: { store: NotesStore; startWorkflow: StartWorkflow }) {
  const { store } = deps;
  return {
    async create(input: unknown): Promise<CreateResult> {
      const checked = validateNewNote(input);
      if (!checked.ok) return checked;
      return { ok: true, note: await store.create(checked.value) };
    },
    list: (limit: number) => store.list(limit),
    get: (id: string) => (isNoteId(id) ? store.get(id) : Promise.resolve(null)),
    /** Starts the note_summary workflow for a note (the summary is long work: Conductor runs it, the
     * summarize_note worker writes it). Null when there is no such note. */
    async requestSummary(id: string): Promise<{ workflowId: string } | null> {
      const note = isNoteId(id) ? await store.get(id) : null;
      if (!note) return null;
      const workflowId = await deps.startWorkflow(SUMMARY_WORKFLOW, { noteId: note.id }, note.id);
      await store.setWorkflow(note.id, workflowId);
      return { workflowId };
    },
  };
}

export type NotesService = ReturnType<typeof notesService>;

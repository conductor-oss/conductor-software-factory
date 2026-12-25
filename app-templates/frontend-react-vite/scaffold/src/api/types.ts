// The API's types, written against api/openapi.yaml (components.schemas). A change to the API is a change to that
// file first, then here; src/api/contract.test.ts fails while the client and the file disagree.

/** components.schemas.Note */
export type Note = {
  id: string;
  title: string;
  body: string;
  summary: string | null;
  workflowId: string | null;
  createdAt: string;
};

/** components.schemas.NewNote */
export type NewNote = { title: string; body?: string };

/** components.schemas.NotesPage */
export type NotesPage = { notes: Note[] };

/** components.schemas.SummaryStarted */
export type SummaryStarted = { workflowId: string };

/** components.schemas.Error */
export type ErrorBody = { error: { code: string; message: string; fields?: Record<string, string> } };

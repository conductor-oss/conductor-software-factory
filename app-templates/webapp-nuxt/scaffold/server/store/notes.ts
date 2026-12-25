import { randomUUID } from "node:crypto";
import type { Db } from "../db";
import type { NewNote, Note } from "../../shared/domain/notes";

// The persistence layer: the only place with SQL for notes, every value a bound parameter. The schema is
// migrations/001_notes.sql; a change to it is a new numbered migration, never an edit of an applied one.
// The same SQL runs on SQLite and PostgreSQL: the id and the creation time are made here, not by the database.

type Row = {
  id: string;
  title: string;
  body: string;
  summary: string | null;
  workflow_id: string | null;
  created_at: string | Date;
};

const COLUMNS = "id, title, body, summary, workflow_id, created_at";

const toNote = (r: Row): Note => ({
  id: r.id,
  title: r.title,
  body: r.body,
  summary: r.summary,
  workflowId: r.workflow_id,
  createdAt: new Date(r.created_at).toISOString(),
});

// Creation times strictly increase within a process, so "newest first" holds for notes made in the same millisecond.
let last = 0;
const now = () => new Date((last = Math.max(Date.now(), last + 1))).toISOString();

export function notesStore(db: Db) {
  return {
    async create(note: NewNote): Promise<Note> {
      const { rows } = await db.query<Row>(
        `insert into notes (id, title, body, created_at) values ($1, $2, $3, $4) returning ${COLUMNS}`,
        [randomUUID(), note.title, note.body, now()]);
      // `returning` gives the inserted row; none back means the insert did not happen, which is an error, not a note.
      const [row] = rows;
      if (!row) throw new Error("insert into notes returned no row");
      return toNote(row);
    },
    async list(limit: number): Promise<Note[]> {
      const { rows } = await db.query<Row>(
        `select ${COLUMNS} from notes order by created_at desc, id desc limit $1`, [limit]);
      return rows.map(toNote);
    },
    async get(id: string): Promise<Note | null> {
      const { rows } = await db.query<Row>(`select ${COLUMNS} from notes where id = $1`, [id]);
      return rows[0] ? toNote(rows[0]) : null;
    },
    async setWorkflow(id: string, workflowId: string): Promise<void> {
      await db.query("update notes set workflow_id = $2 where id = $1", [id, workflowId]);
    },
    async setSummary(id: string, summary: string): Promise<boolean> {
      const { rowCount } = await db.query("update notes set summary = $2 where id = $1", [id, summary]);
      return (rowCount ?? 0) > 0;
    },
  };
}

export type NotesStore = ReturnType<typeof notesStore>;

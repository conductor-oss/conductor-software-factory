import { randomUUID } from "node:crypto";
import type { NewNote, Note, NoteStore } from "../domain/notes.js";
import type { Db } from "./db.js";

// The notes repository: the only place notes meet SQL, every value a bound parameter. The same SQL runs on SQLite
// and PostgreSQL (src/store/db.ts).

type NoteRow = { id: string; title: string; body: string; created_at: Date | string };

// PostgreSQL reads a timestamptz back as a Date, SQLite as the ISO text it was given.
const toNote = (r: NoteRow): Note => ({ id: r.id, title: r.title, body: r.body, createdAt: new Date(r.created_at).toISOString() });

// Each note's time is later than the one before it, by a millisecond when two notes come within one: the list is
// ordered by time, and an ISO time has millisecond precision (two inserts in one millisecond would tie on SQLite).
let last = 0;
const nextTime = () => new Date((last = Math.max(Date.now(), last + 1))).toISOString();

export class SqlNoteStore implements NoteStore {
  constructor(private readonly db: Db) {}

  async insert(note: NewNote): Promise<Note> {
    const { rows } = await this.db.query<NoteRow>(
      "insert into notes (id, title, body, created_at) values ($1, $2, $3, $4) returning id, title, body, created_at",
      [randomUUID(), note.title, note.body, nextTime()],
    );
    const row = rows[0];
    if (!row) throw new Error("insert into notes returned no row");
    return toNote(row);
  }

  async list(limit: number): Promise<Note[]> {
    const { rows } = await this.db.query<NoteRow>(
      "select id, title, body, created_at from notes order by created_at desc, id desc limit $1",
      [limit],
    );
    return rows.map(toNote);
  }

  async get(id: string): Promise<Note | undefined> {
    const { rows } = await this.db.query<NoteRow>("select id, title, body, created_at from notes where id = $1", [id]);
    return rows[0] ? toNote(rows[0]) : undefined;
  }
}

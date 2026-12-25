import { randomUUID } from "node:crypto";
import { Inject, Injectable } from "@nestjs/common";
import { Kysely, type Selectable } from "kysely";
import { type Database, KYSELY, type NotesTable } from "../database/database.js";
import { type NewNote, type Note, NotesStore } from "./note.js";

// The notes repository: the only place notes meet SQL. Kysely binds every value as a parameter, on SQLite and
// PostgreSQL alike.

const toNote = (r: Selectable<NotesTable>): Note => ({
  id: r.id,
  title: r.title,
  body: r.body,
  createdAt: new Date(r.created_at).toISOString(),
});

// Each note's time is later than the one before it, by a millisecond when two notes come within one: the list is
// ordered by time, and an ISO time has millisecond precision (two inserts in one millisecond would tie on SQLite).
let last = 0;
const nextTime = () => new Date((last = Math.max(Date.now(), last + 1))).toISOString();

@Injectable()
export class KyselyNotesStore extends NotesStore {
  constructor(@Inject(KYSELY) private readonly db: Kysely<Database>) {
    super();
  }

  async insert(note: NewNote): Promise<Note> {
    const row = await this.db
      .insertInto("notes")
      .values({ id: randomUUID(), title: note.title, body: note.body, created_at: nextTime() })
      .returningAll().executeTakeFirstOrThrow();
    return toNote(row);
  }

  async list(limit: number): Promise<Note[]> {
    const rows = await this.db.selectFrom("notes").selectAll().orderBy("created_at", "desc").orderBy("id", "desc").limit(limit).execute();
    return rows.map(toNote);
  }

  async get(id: string): Promise<Note | undefined> {
    const row = await this.db.selectFrom("notes").selectAll().where("id", "=", id).executeTakeFirst();
    return row ? toNote(row) : undefined;
  }
}

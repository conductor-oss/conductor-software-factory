import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pino } from "pino";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { openDatabase, type Database } from "../../src/store/db.js";
import { migrate } from "../../src/store/migrate.js";
import { SqlNoteStore } from "../../src/store/notes.js";

// The repository on a real database: PostgreSQL when DATABASE_URL is set (scripts/with-postgres.sh starts a
// throwaway one), else a new SQLite file. scripts/check.sh runs it both ways.
const databaseUrl = process.env.DATABASE_URL?.trim() || undefined;
const silent = pino({ level: "silent" });
let db: Database;

beforeAll(async () => {
  db = openDatabase({ databaseUrl, sqliteFile: join(mkdtempSync(join(tmpdir(), "notes-")), "app.db") });
  await migrate(db, silent);
});

afterAll(async () => {
  await db.end();
});

describe(`the notes repository on ${databaseUrl ? "PostgreSQL" : "SQLite"}`, () => {
  it("applies every migration once, and a second run applies none", async () => {
    expect(await migrate(db, silent)).toEqual([]);
  });

  it("inserts a note, reads it by id and lists the newest first", async () => {
    const store = new SqlNoteStore(db);
    const first = await store.insert({ title: "first", body: "" });
    const second = await store.insert({ title: "second", body: "with a body" });
    expect(await store.get(first.id)).toEqual(first);
    expect(first.createdAt).toMatch(/^\d{4}-\d{2}-\d{2}T/);
    const listed = await store.list(2);
    expect(listed.map((n) => n.id)).toEqual([second.id, first.id]);
  });

  it("finds nothing for an id no note has", async () => {
    expect(await new SqlNoteStore(db).get("00000000-0000-4000-8000-000000000000")).toBeUndefined();
  });

  it("keeps a value that looks like SQL, or a $1 inside a value, as plain data", async () => {
    const store = new SqlNoteStore(db);
    const note = await store.insert({ title: "x'); drop table notes; --", body: "costs $1 or '$2'" });
    expect(await store.get(note.id)).toMatchObject({ title: "x'); drop table notes; --", body: "costs $1 or '$2'" });
  });

  it("rolls a failed transaction back whole", async () => {
    await expect(
      db.transaction(async (tx) => {
        await tx.query("insert into notes (id, title, body, created_at) values ($1, $2, $3, $4)", ["t1", "kept?", "", new Date()]);
        await tx.query("insert into notes (id, title, body, created_at) values ($1, $2, $3, $4)", ["t1", "dup", "", new Date()]);
      }),
    ).rejects.toThrow();
    expect(await new SqlNoteStore(db).get("t1")).toBeUndefined();
  });
});

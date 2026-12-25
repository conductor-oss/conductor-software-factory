import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Kysely } from "kysely";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createKysely, type Database } from "../../src/database/database.js";
import { migrateToLatest } from "../../src/database/migrate.js";
import { KyselyNotesStore } from "../../src/notes/notes.repository.js";

// The repository on a real database: PostgreSQL when DATABASE_URL is set (scripts/with-postgres.sh starts a
// throwaway one), else a new SQLite file. scripts/check.sh runs it both ways.
const databaseUrl = process.env.DATABASE_URL?.trim() || undefined;
let db: Kysely<Database>;

beforeAll(async () => {
  db = createKysely({ databaseUrl, dataDir: mkdtempSync(join(tmpdir(), "notes-")) });
  await migrateToLatest(db);
});

afterAll(async () => {
  await db.destroy();
});

describe(`the notes repository on ${databaseUrl ? "PostgreSQL" : "SQLite"}`, () => {
  it("applies every migration once, and a second run applies none", async () => {
    expect(await migrateToLatest(db)).toEqual([]);
  });

  it("inserts a note, reads it by id and lists the newest first", async () => {
    const store = new KyselyNotesStore(db);
    const first = await store.insert({ title: "first", body: "" });
    const second = await store.insert({ title: "second", body: "with a body" });
    expect(await store.get(first.id)).toEqual(first);
    expect(first.createdAt).toMatch(/^\d{4}-\d{2}-\d{2}T/);
    expect((await store.list(2)).map((n) => n.id)).toEqual([second.id, first.id]);
  });

  it("finds nothing for an id no note has", async () => {
    expect(await new KyselyNotesStore(db).get("00000000-0000-4000-8000-000000000000")).toBeUndefined();
  });

  it("keeps a value that looks like SQL as plain data", async () => {
    const store = new KyselyNotesStore(db);
    const note = await store.insert({ title: "x'); drop table notes; --", body: "" });
    expect((await store.get(note.id))?.title).toBe("x'); drop table notes; --");
  });

  it("refuses a title the schema's check does not allow", async () => {
    await expect(
      db.insertInto("notes").values({ id: "too-long", title: "x".repeat(201), created_at: new Date().toISOString() }).execute(),
    ).rejects.toThrow();
  });
});

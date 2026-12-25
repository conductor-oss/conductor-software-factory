import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { buildApp } from "../src/app.js";
import { createDb, type Database } from "../src/db.js";
import { migrate } from "../src/migrations.js";

// The real database: SQLite in a fresh DATA_DIR by default (`npm test`), PostgreSQL when DATABASE_URL names one
// (`npm run test:db` under scripts/with-postgres.sh). The same migrations and queries must work on both.
const dataDir = mkdtempSync(join(tmpdir(), "app-db-"));
let db: Database;

beforeAll(async () => {
  process.env.DATA_DIR = dataDir;
  db = await createDb();
});
afterAll(async () => {
  await db?.end();
  rmSync(dataDir, { recursive: true, force: true });
});

describe(`the database (${process.env.DATABASE_URL ? "PostgreSQL" : "SQLite"})`, () => {
  it("is SQLite with no DATABASE_URL, PostgreSQL with one", () => {
    expect(db.kind).toBe(process.env.DATABASE_URL ? "postgres" : "sqlite");
  });

  it("applies every migration once, and nothing the second time", async () => {
    await migrate(db);
    expect(await migrate(db)).toEqual([]);
    const { rows } = await db.query("select name from schema_migrations where name = $1", ["001_init.sql"]);
    expect(rows).toHaveLength(1);
  });

  it("writes and reads a row with parameters, a reused parameter included", async () => {
    await db.query("delete from app_settings where key = $1", ["theme"]);
    await db.query("insert into app_settings (key, value) values ($1, $2)", ["theme", JSON.stringify({ mode: "dark" })]);
    const { rows } = await db.query("select key, value from app_settings where key = $1 or value = $1", ["theme"]);
    expect(rows.map((r) => [r.key, JSON.parse(String(r.value))])).toEqual([["theme", { mode: "dark" }]]);
  });

  it("makes the server ready and reports the database it uses", async () => {
    const app = buildApp({ db, database: db.kind });
    expect((await app.inject({ method: "GET", url: "/readyz" })).statusCode).toBe(200);
    const status = (await app.inject({ method: "GET", url: "/api/status" })).json();
    expect(status.database).toBe(db.kind);
    expect(status.migrations).toContain("001_init.sql");
    await app.close();
  });

  it("saves a note, reads its full body and rejects a blank title", async () => {
    await migrate(db);
    const app = buildApp({ db });
    try {
      const post = (title: string) => app.inject({ method: "POST", url: "/api/notes", payload: { title, body: "Stone bridge" } });
      expect((await post("   ")).statusCode).toBe(400);
      const created = await post(" First walk ");
      expect(created.statusCode).toBe(201);
      expect(created.json()).toMatchObject({ title: "First walk", body: "Stone bridge" });
      expect((await app.inject({ method: "GET", url: "/api/notes" })).json()).toContainEqual(created.json());
    } finally {
      await app.close();
    }
  });
});

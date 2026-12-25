import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import type { Database } from "./db.js";

export const MIGRATIONS_DIR = join(import.meta.dirname, "..", "migrations");

// Applies every migration in migrations/ not applied yet, in order, each in its own transaction; returns the names
// it applied. The server runs it when it starts, so a new database is created and migrated on first start.
export async function migrate(db: Database, dir = MIGRATIONS_DIR): Promise<string[]> {
  await db.exec(
    "create table if not exists schema_migrations (name text primary key, applied_at timestamp not null default CURRENT_TIMESTAMP)",
  );
  const done = new Set((await db.query("select name from schema_migrations")).rows.map((r) => String(r.name)));
  const applied: string[] = [];
  for (const name of readdirSync(dir).filter((f) => f.endsWith(".sql")).sort()) {
    if (done.has(name)) continue;
    await db.exec("begin");
    try {
      await db.exec(readFileSync(join(dir, name), "utf8"));
      await db.query("insert into schema_migrations (name) values ($1)", [name]);
      await db.exec("commit");
      applied.push(name);
    } catch (e) {
      await db.exec("rollback");
      throw e;
    }
  }
  return applied;
}

/** The names of the migrations applied, in order. */
export async function migrations(db: Pick<Database, "query">): Promise<string[]> {
  return (await db.query("select name from schema_migrations order by name")).rows.map((r) => String(r.name));
}

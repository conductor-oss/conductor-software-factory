import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { createDb, getDb, type Database } from "./db";
import { log } from "./log";

// Applies every migration in migrations/ not applied yet, in name order, each in its own transaction, and records
// it in schema_migrations. The app runs it when it starts (src/hooks.server.ts), so a new SQLite file is created and
// migrated on first start; `npm run migrate` runs it by hand. The same files run on SQLite and PostgreSQL.
export const MIGRATIONS = () => join(process.cwd(), "migrations");

export async function migrate(target: string | Database | undefined = undefined): Promise<string[]> {
  const own = typeof target === "string";
  const db = typeof target === "object" ? target : own ? createDb(target) : getDb();
  const applied: string[] = [];
  try {
    await db.query("create table if not exists schema_migrations (name text primary key, applied_at text not null)");
    const done = new Set((await db.query<{ name: string }>("select name from schema_migrations")).rows.map((r) => r.name));
    for (const name of readdirSync(MIGRATIONS()).filter((f) => /^\d{3}_.+\.sql$/.test(f)).sort()) {
      if (done.has(name)) continue;
      await db.transaction(async (tx) => {
        await tx.exec(readFileSync(join(MIGRATIONS(), name), "utf8"));
        await tx.query("insert into schema_migrations (name, applied_at) values ($1, $2)", [name, new Date().toISOString()]);
      });
      applied.push(name);
      log.info("migration applied", { name, database: db.kind });
    }
  } finally {
    if (own) await db.end();
  }
  return applied;
}

import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { Logger } from "pino";
import type { Database } from "./db.js";

// Applies every migration in migrations/ not applied yet, in name order (001_..., 002_...), each in its own
// transaction, and records it in schema_migrations. The same files run on SQLite and PostgreSQL, so they keep to SQL
// both speak (text, integer, real, CURRENT_TIMESTAMP; ids and times made by the app). An applied file is never
// edited: a change is a new file. The HTTP process runs this when it starts, so a new database needs no setup.

export const MIGRATIONS_DIR = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "migrations");

export async function migrate(db: Database, log: Logger, dir = MIGRATIONS_DIR): Promise<string[]> {
  await db.exec(
    "create table if not exists schema_migrations (name text primary key, applied_at text not null default CURRENT_TIMESTAMP)",
  );
  const done = new Set((await db.query<{ name: string }>("select name from schema_migrations")).rows.map((r) => r.name));
  const applied: string[] = [];
  for (const name of readdirSync(dir).filter((f) => /^\d{3}_.+\.sql$/.test(f)).sort()) {
    if (done.has(name)) continue;
    await db.transaction(async (tx) => {
      await tx.exec(readFileSync(join(dir, name), "utf8"));
      await tx.query("insert into schema_migrations (name) values ($1)", [name]);
    });
    log.info({ migration: name, dialect: db.dialect }, "applied migration");
    applied.push(name);
  }
  return applied;
}

// `npm run migrate` (or `node dist/store/migrate.js` in the image).
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { createLogger, loadConfig } = await import("../config.js");
  const { openDatabase } = await import("./db.js");
  const config = loadConfig();
  const db = openDatabase(config.database);
  await migrate(db, createLogger(config.logLevel));
  await db.end();
}

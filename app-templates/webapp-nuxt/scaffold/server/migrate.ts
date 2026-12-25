import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { createDb } from "./db";
import { loadDotEnv } from "./env";
import { errorFields, log } from "./log";

// Applies every migration in migrations/ not applied yet, in name order, each in its own transaction, and records
// it in schema_migrations. The same files run on SQLite (the default) and PostgreSQL (DATABASE_URL), so they keep to
// SQL both understand: text, integer, real, `default CURRENT_TIMESTAMP`, length(); ids are made by the app.
// The server runs it when it starts (server/plugins/migrate.ts); `npm run migrate` runs it by hand.
export async function migrate(url = process.env.DATABASE_URL, dir = join(process.cwd(), "migrations")): Promise<string[]> {
  const db = createDb(url, 1);
  const applied: string[] = [];
  try {
    await db.exec("create table if not exists schema_migrations (name text primary key, applied_at timestamp not null default CURRENT_TIMESTAMP)");
    const done = new Set((await db.query<{ name: string }>("select name from schema_migrations")).rows.map((r) => r.name));
    for (const name of readdirSync(dir).filter((f) => /^\d{3}_.+\.sql$/.test(f)).sort()) {
      if (done.has(name)) continue;
      await db.exec("begin");
      try {
        await db.exec(readFileSync(join(dir, name), "utf8"));
        await db.query("insert into schema_migrations (name) values ($1)", [name]);
        await db.exec("commit");
      } catch (e) {
        await db.exec("rollback");
        throw e;
      }
      applied.push(name);
      log.info("migration applied", { name, engine: db.engine });
    }
  } finally {
    await db.end();
  }
  return applied;
}

// `npm run migrate`. No top-level await: the server bundles this module too (server/plugins/migrate.ts).
if (process.argv[1]?.endsWith("migrate.ts")) {
  loadDotEnv();
  migrate().catch((e) => {
    log.error("migration failed", errorFields(e));
    process.exitCode = 1;
  });
}

import "reflect-metadata";
import { ConsoleLogger } from "@nestjs/common";
import { type Kysely, Migrator } from "kysely";
import { fileURLToPath } from "node:url";
import { databaseTarget, validateEnv } from "../config/env.js";
import { createKysely, type Database } from "./database.js";
import { migrations } from "./migrations/index.js";

// Applies every migration not applied yet, in name order, through Kysely's Migrator (which records them in
// kysely_migration and holds a lock while it runs), on SQLite or PostgreSQL. The HTTP process runs it before it
// listens, so a new database needs no setup. Returns the names it applied.
export async function migrateToLatest(db: Kysely<Database>): Promise<string[]> {
  const migrator = new Migrator({ db, provider: { getMigrations: () => Promise.resolve(migrations) } });
  const { error, results } = await migrator.migrateToLatest();
  const failed = results?.find((r) => r.status === "Error");
  if (error !== undefined || failed) {
    throw error instanceof Error ? error : new Error(`migration ${failed?.migrationName ?? "?"} failed`);
  }
  return (results ?? []).filter((r) => r.status === "Success").map((r) => r.migrationName);
}

// `npm run migrate` (or `node dist/database/migrate.js` in the image).
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const log = new ConsoleLogger("migrate", { json: true });
  const db = createKysely(databaseTarget(validateEnv(process.env)));
  try {
    for (const name of await migrateToLatest(db)) log.log(`applied migration ${name}`);
  } finally {
    await db.destroy();
  }
}

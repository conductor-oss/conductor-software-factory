import { buildApp } from "./app.js";
import { createDb } from "./db.js";
import { migrate } from "./migrations.js";

// The server: the database (SQLite in $DATA_DIR, or PostgreSQL by DATABASE_URL) is migrated, then the API listens
// on API_PORT (default 18100, .env.example).
const db = await createDb();
const app = buildApp({ db, database: db.kind, logger: true });
const applied = await migrate(db);
if (applied.length) app.log.info({ applied, database: db.kind }, "migrations applied");
const port = Number(process.env.API_PORT || 18100);
await app.listen({ port, host: process.env.HOST || "0.0.0.0" });
for (const signal of ["SIGINT", "SIGTERM"] as const) {
  process.on(signal, () => void app.close().then(() => db.end()).then(() => process.exit(0)));
}

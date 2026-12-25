import { buildApp } from "./app.js";
import { createLogger, loadConfig } from "./config.js";
import { openDatabase } from "./store/db.js";
import { migrate } from "./store/migrate.js";
import { SqlNoteStore } from "./store/notes.js";
import { ConductorWorkflows, conductorClient } from "./workers/conductor.js";

// The HTTP process (`npm start`, `./start.sh`). It applies the migrations not applied yet before it listens, so a
// new database (SQLite under DATA_DIR by default) is created and migrated on the first start with no setup.
const config = loadConfig();
const logger = createLogger(config.logLevel);
const db = openDatabase(config.database);
await migrate(db, logger);
const app = await buildApp({
  notes: new SqlNoteStore(db),
  workflows: new ConductorWorkflows(await conductorClient(config.conductor)),
  readiness: db,
  logger,
});

// On SIGTERM stop taking requests, let the ones in flight finish, then close the database.
const shutdown = async (signal: string) => {
  app.log.info({ signal }, "shutting down");
  await app.close();
  await db.end();
  process.exit(0);
};
process.once("SIGTERM", () => void shutdown("SIGTERM"));
process.once("SIGINT", () => void shutdown("SIGINT"));

await app.listen({ port: config.port, host: config.host });
app.log.info({ database: db.dialect }, "listening");

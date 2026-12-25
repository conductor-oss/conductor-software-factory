import { migrate } from "../src/lib/server/migrate";
import { loadDotEnv } from "../src/lib/server/env";

// `npm run migrate`: applies the migrations not applied yet to DATABASE_URL (PostgreSQL), or with none to the SQLite
// file in $DATA_DIR. The app also runs them when it starts (src/lib/server/migrate.ts holds the logic).
export { migrate };

if (process.argv[1]?.endsWith("migrate.ts")) {
  loadDotEnv();
  await migrate(process.env.DATABASE_URL || undefined);
  process.exit(0);
}

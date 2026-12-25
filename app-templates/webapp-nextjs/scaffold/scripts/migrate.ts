import { loadDotEnv } from "../src/server/env";
import { migrate } from "../src/server/migrate";

// `npm run migrate`: applies the migrations not applied yet (src/server/migrate.ts) to the database DATABASE_URL
// names, or to SQLite in $DATA_DIR/app.db when it names none. The server also runs them when it starts.
export { migrate };

if (process.argv[1]?.endsWith("migrate.ts")) {
  loadDotEnv();
  await migrate();
}

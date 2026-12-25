import { createDb } from "./db.js";
import { migrate } from "./migrations.js";

// `npm run migrate`: applies the pending migrations to the database DATABASE_URL names (SQLite in $DATA_DIR when
// it is empty). The server also does this when it starts.
const db = await createDb();
for (const name of await migrate(db)) console.log(`applied ${name} (${db.kind})`);
await db.end();

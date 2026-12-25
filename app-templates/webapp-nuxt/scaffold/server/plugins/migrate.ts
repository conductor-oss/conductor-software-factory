import { migrate } from "../migrate";

// Runs once when the server starts: applies the migrations not applied yet, so a new database (the SQLite file in
// $DATA_DIR by default, or the PostgreSQL DATABASE_URL names) is ready for the first request.
export default defineNitroPlugin(async () => {
  await migrate();
});

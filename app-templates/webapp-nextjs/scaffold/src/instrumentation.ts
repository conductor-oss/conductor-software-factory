// Runs once when the Next.js server starts: applies the migrations not applied yet, so a new database (the SQLite
// file in $DATA_DIR by default, or the PostgreSQL DATABASE_URL names) is ready before the first request.
export async function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { migrate } = await import("./server/migrate");
  await migrate();
}

import type { Migration } from "kysely";
import * as m0001 from "./0001_create_notes.js";

// Every migration, by name, in order. Listed here rather than found on disk, so the same list runs from the compiled
// dist/ and from the TypeScript under test (a test checks every file in this folder is listed).
export const migrations: Record<string, Migration> = {
  "0001_create_notes": m0001,
};

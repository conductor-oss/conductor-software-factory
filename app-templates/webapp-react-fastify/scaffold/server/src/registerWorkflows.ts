import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { registerTasks, registerWorkflow } from "./conductor.js";

// Registers every definition in workflows/: tasks/*.json first, then the workflows.
const dir = join(import.meta.dirname, "..", "..", "workflows");
// Git drops the directory when the last starter definition is removed.
function definitions(folder: string): string[] {
  try {
    return readdirSync(folder).filter((f) => f.endsWith(".json"));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
    throw error;
  }
}

const read = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const tasksDir = join(dir, "tasks");
const tasks = definitions(tasksDir).map((f) => read(join(tasksDir, f)));
if (tasks.length) await registerTasks(tasks);
for (const f of definitions(dir)) await registerWorkflow(read(join(dir, f)));
console.log(`registered ${tasks.length} task(s) and the workflows in ${dir}`);

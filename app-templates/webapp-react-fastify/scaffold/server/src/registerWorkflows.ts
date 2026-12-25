import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { registerTasks, registerWorkflow } from "./conductor.js";

// Registers every definition in workflows/: tasks/*.json first, then the workflows.
const dir = join(import.meta.dirname, "..", "..", "workflows");
const read = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const tasksDir = join(dir, "tasks");
const tasks = readdirSync(tasksDir).filter((f) => f.endsWith(".json")).map((f) => read(join(tasksDir, f)));
if (tasks.length) await registerTasks(tasks);
for (const f of readdirSync(dir).filter((f) => f.endsWith(".json"))) await registerWorkflow(read(join(dir, f)));
console.log(`registered ${tasks.length} task(s) and the workflows in ${dir}`);

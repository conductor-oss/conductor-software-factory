import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { registerTasks, registerWorkflow } from "../src/lib/server/conductor";
import { loadDotEnv } from "../src/lib/server/env";
import { log } from "../src/lib/server/log";

// Registers every definition in workflows/ on CONDUCTOR_SERVER_URL: tasks/*.json first, then the workflows.
// `npm run workflows:register`. Definitions are version 1, updated in place.
loadDotEnv();
const dir = join(import.meta.dirname, "..", "workflows");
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
const workflows = definitions(dir);
for (const f of workflows) await registerWorkflow(read(join(dir, f)));
log.info("workflows registered", { tasks: tasks.length, workflows: workflows.length });

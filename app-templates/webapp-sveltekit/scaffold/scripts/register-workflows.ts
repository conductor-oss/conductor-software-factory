import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { registerTasks, registerWorkflow } from "../src/lib/server/conductor";
import { loadDotEnv } from "../src/lib/server/env";
import { log } from "../src/lib/server/log";

// Registers every definition in workflows/ on CONDUCTOR_SERVER_URL: tasks/*.json first, then the workflows.
// `npm run workflows:register`. Definitions are version 1, updated in place.
loadDotEnv();
const dir = join(import.meta.dirname, "..", "workflows");
const read = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const tasksDir = join(dir, "tasks");
const tasks = readdirSync(tasksDir).filter((f) => f.endsWith(".json")).map((f) => read(join(tasksDir, f)));
if (tasks.length) await registerTasks(tasks);
const workflows = readdirSync(dir).filter((f) => f.endsWith(".json"));
for (const f of workflows) await registerWorkflow(read(join(dir, f)));
log.info("workflows registered", { tasks: tasks.length, workflows: workflows.length });

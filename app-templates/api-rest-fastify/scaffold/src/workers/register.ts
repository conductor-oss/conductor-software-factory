import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { MetadataClient, type ExtendedTaskDef, type ExtendedWorkflowDef } from "@io-orkes/conductor-javascript";
import { createLogger, loadConfig } from "../config.js";
import { conductorClient } from "./conductor.js";

// `npm run workflows:register`: registers every definition in workflows/ (tasks/*.json first, then the workflows),
// overwriting version 1 in place.
const dir = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "workflows");
// Git drops the directory when the last starter definition is removed.
function definitions(folder: string): string[] {
  try {
    return readdirSync(folder).filter((f) => f.endsWith(".json"));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
    throw error;
  }
}

const read = <T>(path: string) => JSON.parse(readFileSync(path, "utf8")) as T;
const jsonIn = (folder: string) => definitions(folder).map((f) => join(folder, f));

const config = loadConfig();
const log = createLogger(config.logLevel);
const metadata = new MetadataClient(await conductorClient(config.conductor));
const tasks = jsonIn(join(dir, "tasks")).map((p) => read<ExtendedTaskDef>(p));
if (tasks.length) await metadata.registerTasks(tasks);
const flows = jsonIn(dir).map((p) => read<ExtendedWorkflowDef>(p));
for (const flow of flows) await metadata.registerWorkflowDef(flow, true);
log.info({ tasks: tasks.map((t) => t.name), workflows: flows.map((w) => w.name) }, "registered");

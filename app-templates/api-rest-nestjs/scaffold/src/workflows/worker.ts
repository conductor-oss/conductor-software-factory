import "reflect-metadata";
import { ConsoleLogger } from "@nestjs/common";
import { TaskManager } from "@io-orkes/conductor-javascript";
import { conductorSettings, levelsFrom, validateEnv } from "../config/env.js";
import { conductorClient } from "./conductor.js";
import { workers } from "./summarize-note.worker.js";

// The worker process (`npm run worker`): polls Conductor for this service's tasks and runs them. It is its own
// process, apart from the HTTP one, so each scales on its own.
const env = validateEnv(process.env);
const log = new ConsoleLogger("worker", { json: true, logLevels: levelsFrom(env.LOG_LEVEL) });
const manager = new TaskManager(await conductorClient(conductorSettings(env)), workers, {
  logger: {
    info: (...args: unknown[]) => log.log(args),
    debug: (...args: unknown[]) => log.debug(args),
    error: (...args: unknown[]) => log.error(args),
  },
});
manager.startPolling();
log.log(`polling Conductor for ${workers.map((w) => w.taskDefName).join(", ")}`);

const stop = async () => {
  await manager.stopPolling();
  process.exit(0);
};
process.once("SIGTERM", () => void stop());
process.once("SIGINT", () => void stop());

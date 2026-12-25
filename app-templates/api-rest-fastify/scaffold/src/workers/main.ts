import { TaskManager } from "@io-orkes/conductor-javascript";
import { createLogger, loadConfig } from "../config.js";
import { conductorClient } from "./conductor.js";
import { workers } from "./summarize-note.js";

// The worker process (`npm run worker`): polls Conductor for this service's tasks and runs them. It is its own
// process, apart from the HTTP one, so each scales on its own.
const config = loadConfig();
const log = createLogger(config.logLevel);
const manager = new TaskManager(await conductorClient(config.conductor), workers, {
  logger: {
    info: (...args: unknown[]) => log.info({ args }, "conductor"),
    debug: (...args: unknown[]) => log.debug({ args }, "conductor"),
    error: (...args: unknown[]) => log.error({ args }, "conductor"),
  },
});
manager.startPolling();
log.info({ tasks: workers.map((w) => w.taskDefName) }, "polling Conductor");

const stop = async () => {
  await manager.stopPolling();
  process.exit(0);
};
process.once("SIGTERM", () => void stop());
process.once("SIGINT", () => void stop());

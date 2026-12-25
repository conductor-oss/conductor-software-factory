import { createConductorClient, WorkflowExecutor } from "@io-orkes/conductor-javascript";
import type { Config } from "../config.js";
import type { WorkflowStarter } from "../domain/notes.js";

// The Conductor client. Every workflow, background job, retry and schedule of this service runs on Conductor;
// definitions are in workflows/, workers in this folder.

export type ConductorClient = Awaited<ReturnType<typeof createConductorClient>>;

export function conductorClient(config: Config["conductor"]): Promise<ConductorClient> {
  // requestTimeoutMs and connectTimeoutMs 0 turn the SDK's own 60 s / 10 s deadlines off: a call runs until the
  // server answers, as every call of this service does.
  return createConductorClient({ ...config, requestTimeoutMs: 0, connectTimeoutMs: 0 });
}

/** The domain's WorkflowStarter, on Conductor. No version is passed: the server starts the one it has. */
export class ConductorWorkflows implements WorkflowStarter {
  private readonly executor: WorkflowExecutor;

  constructor(client: ConductorClient) {
    this.executor = new WorkflowExecutor(client);
  }

  start(name: string, input: Record<string, unknown>, correlationId: string): Promise<string> {
    return this.executor.startWorkflow({ name, input, correlationId });
  }
}

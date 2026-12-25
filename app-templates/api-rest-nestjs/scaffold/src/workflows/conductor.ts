import { Inject, Injectable } from "@nestjs/common";
import { createConductorClient, WorkflowExecutor } from "@io-orkes/conductor-javascript";
import { WorkflowStarter } from "./workflow-starter.js";

// The Conductor client. Every workflow, background job, retry and schedule of this service runs on Conductor;
// definitions are in workflows/, workers in this folder.

export type ConductorClient = Awaited<ReturnType<typeof createConductorClient>>;
export const CONDUCTOR_CLIENT = Symbol("CONDUCTOR_CLIENT");

export function conductorClient(settings: { serverUrl: string; keyId?: string; keySecret?: string }): Promise<ConductorClient> {
  // requestTimeoutMs and connectTimeoutMs 0 turn the SDK's own 60 s / 10 s deadlines off: a call runs until the
  // server answers, as every call of this service does.
  return createConductorClient({ ...settings, requestTimeoutMs: 0, connectTimeoutMs: 0 });
}

/** WorkflowStarter on Conductor. No version is passed: the server starts the one it has. */
@Injectable()
export class ConductorWorkflowStarter extends WorkflowStarter {
  private readonly executor: WorkflowExecutor;

  constructor(@Inject(CONDUCTOR_CLIENT) client: ConductorClient) {
    super();
    this.executor = new WorkflowExecutor(client);
  }

  start(name: string, input: Record<string, unknown>, correlationId: string): Promise<string> {
    return this.executor.startWorkflow({ name, input, correlationId });
  }
}

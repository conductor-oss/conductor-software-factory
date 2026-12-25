// What a service needs to start a workflow, as an abstract class Nest injects by: WorkflowsModule binds it to
// Conductor, tests to a recorder.
export abstract class WorkflowStarter {
  /** Starts the named Conductor workflow and returns its execution id. */
  abstract start(name: string, input: Record<string, unknown>, correlationId: string): Promise<string>;
}

// The Conductor client: every workflow, background job, retry and schedule of this app runs on Conductor
// (CONDUCTOR_SERVER_URL, e.g. http://localhost:8080/api). Definitions are in workflows/, registered by
// `npm run workflows:register`; workers are in server/workers/.
const base = () => {
  const url = process.env.CONDUCTOR_SERVER_URL;
  if (!url) throw new Error("CONDUCTOR_SERVER_URL is not set (see .env.example)");
  return url.replace(/\/$/, "");
};

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${base()}${path}`, { ...init, headers: { "content-type": "application/json", ...init?.headers } });
  const text = await res.text();
  if (!res.ok) throw new Error(`Conductor ${init?.method ?? "GET"} ${path}: ${res.status} ${text}`);
  return (text ? (text.startsWith("{") || text.startsWith("[") ? JSON.parse(text) : text) : undefined) as T;
}

export type StartWorkflow = (name: string, input: Record<string, unknown>, correlationId?: string) => Promise<string>;

/** Starts a workflow by name (never by version: the server runs the one it has registered) and returns its id. */
export const startWorkflow: StartWorkflow = (name, input, correlationId) =>
  call<string>("/workflow", {
    method: "POST",
    body: JSON.stringify({ name, input, correlationId }),
  });

export const workflowStatus = (id: string) =>
  call<{ status: string; output?: Record<string, unknown> }>(`/workflow/${encodeURIComponent(id)}?includeTasks=false`);

export const registerWorkflow = (definition: Record<string, unknown>) =>
  call<void>("/metadata/workflow", { method: "PUT", body: JSON.stringify([definition]) });

export const registerTasks = (definitions: Record<string, unknown>[]) =>
  call<void>("/metadata/taskdefs", { method: "POST", body: JSON.stringify(definitions) });

export type Task = { taskId: string; workflowInstanceId: string; inputData: Record<string, unknown> };
export type TaskResult =
  | { status: "COMPLETED"; output: Record<string, unknown> }
  | { status: "FAILED" | "FAILED_WITH_TERMINAL_ERROR"; reason: string };

/** One task of `taskType` for this worker, or null when the queue is empty. */
export async function pollTask(taskType: string, workerId: string): Promise<Task | null> {
  const task = await call<Task | string | undefined>(
    `/tasks/poll/${encodeURIComponent(taskType)}?workerid=${encodeURIComponent(workerId)}`);
  return task && typeof task === "object" ? task : null;
}

export const updateTask = (task: Task, workerId: string, result: TaskResult) =>
  call<string>("/tasks", {
    method: "POST",
    body: JSON.stringify({
      taskId: task.taskId,
      workflowInstanceId: task.workflowInstanceId,
      workerId,
      status: result.status,
      outputData: result.status === "COMPLETED" ? result.output : {},
      reasonForIncompletion: result.status === "COMPLETED" ? undefined : result.reason,
    }),
  });

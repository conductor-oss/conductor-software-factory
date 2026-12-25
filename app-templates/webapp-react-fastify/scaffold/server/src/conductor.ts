// The Conductor client: every workflow, background job and schedule of this app runs on Conductor
// (CONDUCTOR_SERVER_URL, e.g. http://localhost:8080/api). Definitions are in ../../workflows.
const base = () => {
  const url = process.env.CONDUCTOR_SERVER_URL;
  if (!url) throw new Error("CONDUCTOR_SERVER_URL is not set (see .env.example)");
  return url.replace(/\/$/, "");
};

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${base()}${path}`, { headers: { "content-type": "application/json" }, ...init });
  if (!res.ok) throw new Error(`Conductor ${init?.method ?? "GET"} ${path}: ${res.status} ${await res.text()}`);
  const text = await res.text();
  return (text ? (text.startsWith("{") || text.startsWith("[") ? JSON.parse(text) : text) : undefined) as T;
}

export const startWorkflow = (name: string, input: Record<string, unknown>, correlationId?: string) =>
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

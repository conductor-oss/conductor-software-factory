import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});

it("reopens a saved note after the standalone client restarts, without an API", async () => {
  vi.stubEnv("VITE_API_BASE_URL", "");
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => storage.set(key, value) });
  vi.resetModules();
  const { api } = await import("./client");
  const saved = await api.createNote({ title: "Walk", body: "Under the bridge" });
  vi.resetModules();
  const { api: reopened } = await import("./client");
  expect(await reopened.getNote(saved.id)).toEqual(saved);
  expect((await reopened.listNotes()).notes).toEqual([saved]);
  await expect(reopened.getNote("missing")).rejects.toMatchObject({ status: 404 });
});

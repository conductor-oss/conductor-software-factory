import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { App } from "./App";
import { ApiError, request } from "./api";

describe("the notes screen", () => {
  it("is built from the theme's components", () => {
    const html = renderToString(<App initial={[]} />);
    for (const cls of ["ui-topbar", "ui-h1", "ui-card", "ui-input", "ui-textarea", "ui-button--primary", "ui-empty"]) {
      expect(html).toContain(cls);
    }
  });

  it("lists each note with its word count, or says it is not counted yet", () => {
    const html = renderToString(<App initial={[
      { id: 2, title: "Groceries", body: "milk eggs", wordCount: 2, createdAt: "2026-01-01T00:00:00Z" },
      { id: 1, title: "Ideas", body: "", wordCount: null, createdAt: "2026-01-01T00:00:00Z" },
    ]} />);
    expect(html).toContain("Groceries");
    expect(html).toContain("2 words");
    expect(html).toContain("not counted yet");
  });
});

describe("the API client", () => {
  it("turns a problem+json answer into an ApiError naming the field", async () => {
    const fake = (async () => new Response(JSON.stringify({ type: "about:blank", title: "Unprocessable Entity",
      status: 422, detail: "title: is required", field: "title" }),
      { status: 422, headers: { "content-type": "application/problem+json" } })) as typeof fetch;
    const err = await request("/api/v1/notes", { method: "POST" }, fake).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 422, field: "title", message: "title: is required" });
  });

  it("returns the body of a successful answer", async () => {
    const fake = (async () => new Response(JSON.stringify({ items: [], next: null }), { status: 200 })) as typeof fetch;
    await expect(request("/api/v1/notes", undefined, fake)).resolves.toEqual({ items: [], next: null });
  });
});

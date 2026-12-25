import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { App } from "./App";
import { ApiError, createNote } from "./api";

describe("App", () => {
  it("renders the shell from the theme's components", () => {
    const html = renderToString(<App />);
    for (const cls of ["ui-app", "ui-topbar", "ui-page-header", "ui-card", "ui-button--primary", "ui-input"]) {
      expect(html).toContain(cls);
    }
  });

  it("shows skeletons while the notes load, and an empty state when there are none", () => {
    expect(renderToString(<App />)).toContain("ui-skeleton");
    expect(renderToString(<App initial={[]} />)).toContain("No notes yet");
  });

  it("lists the notes it is given, with their word counts", () => {
    const html = renderToString(
      <App initial={[{ id: 1, title: "Plan", body: "one two three", created_at: "2026-01-01T00:00:00Z" }]} />,
    );
    expect(html).toContain("Plan");
    expect(html).toContain("<td>3</td>");
  });
});

describe("api", () => {
  it("turns a problem detail into an ApiError naming the field", async () => {
    const problem = {
      type: "about:blank",
      title: "Unprocessable Content",
      status: 422,
      detail: "the request is not valid",
      errors: [{ location: ["body", "title"], message: "String should have at least 1 character" }],
    };
    const fetcher = async () =>
      new Response(JSON.stringify(problem), { status: 422, headers: { "content-type": "application/problem+json" } });
    const err = await createNote("", "", fetcher).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(422);
    expect((err as ApiError).errors[0].location).toEqual(["body", "title"]);
  });

  it("returns the created note", async () => {
    const note = { id: 7, title: "Plan", body: "", created_at: "2026-01-01T00:00:00Z" };
    const fetcher = async () => new Response(JSON.stringify(note), { status: 201 });
    expect(await createNote("Plan", "", fetcher)).toEqual(note);
  });
});

import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { App } from "./App";

const note = (id: number, title: string, wordCount: number | null) =>
  ({ id, title, body: "", wordCount, createdAt: "2026-01-01T00:00:00Z" });

describe("App", () => {
  it("renders the shell from the theme's components with an empty state when there are no notes", () => {
    const html = renderToString(<App initial={[]} />);
    for (const cls of ["ui-topbar", "ui-card", "ui-form", "ui-button", "ui-empty"]) expect(html).toContain(cls);
    expect(html).toContain("No notes yet");
  });

  it("lists notes newest first with their word count, without promising a count when none exists", () => {
    const html = renderToString(<App initial={[note(2, "Second", null), note(1, "First", 3)]} />);
    expect(html.indexOf("Second")).toBeLessThan(html.indexOf("First"));
    expect(html).toContain("3 words");
    expect(html).not.toContain("Counting");
    expect(html).toContain("2 notes");
  });
});

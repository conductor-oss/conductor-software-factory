import { describe, expect, it } from "vitest";
import { TITLE_MAX, validateNewNote } from "./notes";

describe("a new note", () => {
  it("is trimmed and accepted with a title", () => {
    expect(validateNewNote({ title: "  Groceries ", body: " milk " })).toEqual({ ok: true, value: { title: "Groceries", body: "milk" } });
  });

  it("is refused without a title, naming the field", () => {
    expect(validateNewNote({ title: "   " })).toEqual({ ok: false, errors: { title: "Enter a title." } });
  });

  it("is refused when the title is longer than the API allows", () => {
    expect(validateNewNote({ title: "x".repeat(TITLE_MAX + 1) }).ok).toBe(false);
  });
});

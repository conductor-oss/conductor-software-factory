import { describe, expect, it } from "vitest";
import { isNoteId, listLimit, summarize, TITLE_MAX, validateNewNote } from "./notes";

describe("a new note", () => {
  it("is trimmed and accepted with a title", () => {
    expect(validateNewNote({ title: "  Groceries ", body: " milk " })).toEqual({ ok: true, value: { title: "Groceries", body: "milk" } });
  });

  it("is refused without a title, naming the field", () => {
    expect(validateNewNote({ title: "   " })).toEqual({ ok: false, errors: { title: "Enter a title." } });
    expect(validateNewNote(null)).toMatchObject({ ok: false, errors: { title: "Enter a title." } });
  });

  it("is refused when the title is too long", () => {
    const r = validateNewNote({ title: "x".repeat(TITLE_MAX + 1) });
    expect(r.ok).toBe(false);
  });
});

describe("the list limit", () => {
  it("defaults to 50 and stays between 1 and 100", () => {
    expect(listLimit(null)).toBe(50);
    expect(listLimit("0")).toBe(1);
    expect(listLimit("500")).toBe(100);
    expect(listLimit("abc")).toBe(50);
  });
});

describe("a note id", () => {
  it("is a UUID and nothing else", () => {
    expect(isNoteId("6f1c1b8e-3c1a-4c47-9d38-2a4b8f5f9e10")).toBe(true);
    expect(isNoteId("1; drop table notes")).toBe(false);
  });
});

describe("a summary", () => {
  it("is the first sentence of the body", () => {
    expect(summarize({ title: "T", body: "First one. Second one." })).toBe("First one.");
  });

  it("falls back to the title and is cut at 160 characters", () => {
    expect(summarize({ title: "Only a title", body: "" })).toBe("Only a title");
    expect(summarize({ title: "T", body: "y".repeat(400) })).toHaveLength(160);
  });
});

// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it } from "vitest";
import NoteFields from "./NoteFields.svelte";

afterEach(() => cleanup());

describe("the note form's fields", () => {
  it("labels every field and asks for a title", () => {
    render(NoteFields, {});
    expect(screen.getByLabelText("Title")).toBeRequired();
    expect(screen.getByLabelText("Note")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows the action's field error next to the field and keeps what was typed", () => {
    render(NoteFields, { errors: { title: "Enter a title." }, values: { title: " ", body: "kept text" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Check the fields marked below.");
    expect(screen.getByLabelText("Title")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Title")).toHaveAccessibleDescription("Enter a title.");
    expect(screen.getByLabelText("Note")).toHaveValue("kept text");
  });

  it("shows the pending state while the form is submitting", () => {
    render(NoteFields, { submitting: true });
    expect(screen.getByRole("button", { name: "Save note" })).toBeDisabled();
  });
});

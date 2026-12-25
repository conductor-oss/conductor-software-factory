// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { NoteForm, type NoteFormAction } from "./NoteForm";

describe("the note form", () => {
  it("labels every field", () => {
    render(<NoteForm action={async () => ({})} />);
    expect(screen.getByLabelText("Title")).toBeRequired();
    expect(screen.getByLabelText("Note")).toBeInTheDocument();
  });

  it("sends what was typed and shows the server's field error, keeping the values", async () => {
    const action = vi.fn<NoteFormAction>(async (_s, form) => ({
      errors: { title: "Enter a title." },
      values: { title: String(form.get("title")), body: String(form.get("body")) },
    }));
    render(<NoteForm action={action} />);
    await userEvent.type(screen.getByLabelText("Title"), "   ");
    await userEvent.type(screen.getByLabelText("Note"), "Some text");
    await userEvent.click(screen.getByRole("button", { name: "Save note" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Check the fields marked below.");
    expect(screen.getByLabelText("Title")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText("Enter a title.")).toBeInTheDocument();
    expect(screen.getByLabelText("Note")).toHaveValue("Some text");
    expect(action.mock.calls[0][1].get("body")).toBe("Some text");
  });
});

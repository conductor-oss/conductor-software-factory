import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { seed } from "../test/handlers";
import { renderAt } from "../test/render";

describe("the note page", () => {
  it("shows the note and starts its summary", async () => {
    const [note] = seed("Groceries");
    renderAt(`/notes/${note.id}`);
    expect(await screen.findByRole("heading", { level: 1, name: "Groceries" })).toBeInTheDocument();
    expect(screen.getByText("No summary yet.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Summarise" }));
    expect(await screen.findByText(/The summary is on its way/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Summarising…" })).toBeDisabled();
  });

  it("is a 404 for a note the API does not have", async () => {
    renderAt("/notes/00000000-0000-4000-8000-000000000099");
    expect(await screen.findByText("Page not found")).toBeInTheDocument();
  });
});

describe("an unknown path", () => {
  it("is the 404 page inside the shell", () => {
    renderAt("/no/such/page");
    expect(screen.getByText("Page not found")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  });
});

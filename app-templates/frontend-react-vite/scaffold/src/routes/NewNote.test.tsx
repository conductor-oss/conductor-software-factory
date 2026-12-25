import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { API } from "../test/handlers";
import { renderAt } from "../test/render";
import { server } from "../test/server";

describe("the create form", () => {
  it("refuses an empty title before sending, naming the field", async () => {
    renderAt("/notes/new");
    await userEvent.click(screen.getByRole("button", { name: "Save note" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Check the fields marked below.");
    expect(screen.getByLabelText("Title")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Title")).toHaveAccessibleDescription("Enter a title.");
  });

  it("shows the API's field errors and keeps what was typed", async () => {
    server.use(http.post(`${API}/api/notes`, () =>
      HttpResponse.json({ error: { code: "invalid", message: "No.", fields: { body: "Keep the note shorter." } } }, { status: 400 })));
    renderAt("/notes/new");
    await userEvent.type(screen.getByLabelText("Title"), "Groceries");
    await userEvent.type(screen.getByLabelText("Note"), "milk");
    await userEvent.click(screen.getByRole("button", { name: "Save note" }));
    expect(await screen.findByText("Keep the note shorter.")).toBeInTheDocument();
    expect(screen.getByLabelText("Note")).toHaveValue("milk");
  });

  it("saves the note and goes to its page", async () => {
    const router = renderAt("/notes/new");
    await userEvent.type(screen.getByLabelText("Title"), "  Groceries ");
    await userEvent.click(screen.getByRole("button", { name: "Save note" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Groceries" })).toBeInTheDocument();
    expect(router.state.location.pathname).toMatch(/^\/notes\/[0-9a-f-]{36}$/);
  });
});

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { API, seed } from "../test/handlers";
import { renderAt } from "../test/render";
import { server } from "../test/server";

describe("the notes list", () => {
  it("shows the loading state, then the notes newest first", async () => {
    seed("Older", "Newer");
    renderAt("/notes");
    expect(screen.getByRole("status")).toHaveTextContent("Loading notes…");
    const links = await screen.findAllByRole("link", { name: /Older|Newer/ });
    expect(links.map((l) => l.textContent)).toEqual(["Newer", "Older"]);
  });

  it("shows the empty state with one action", async () => {
    renderAt("/notes");
    expect(await screen.findByText("No notes yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "New note" })).toHaveAttribute("href", "/notes/new");
  });

  it("shows the error state with a retry when the API fails", async () => {
    server.use(http.get(`${API}/api/notes`, () => HttpResponse.json({ error: { code: "internal", message: "x" } }, { status: 500 })));
    renderAt("/notes");
    expect(await screen.findByRole("alert")).toHaveTextContent("The notes could not be loaded");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("marks the current page in the side nav", async () => {
    renderAt("/notes");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(nav.querySelector("[aria-current=page]")).toHaveTextContent("Notes");
  });
});

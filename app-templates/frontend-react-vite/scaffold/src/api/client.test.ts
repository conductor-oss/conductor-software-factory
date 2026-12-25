import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { API, seed } from "../test/handlers";
import { server } from "../test/server";
import { api, ApiError } from "./client";

describe("the API client", () => {
  it("reads the notes from the base URL", async () => {
    seed("One", "Two");
    expect((await api.listNotes()).notes.map((n) => n.title)).toEqual(["Two", "One"]);
  });

  it("turns the API's error shape into an ApiError with the field errors", async () => {
    const e = await api.createNote({ title: " " }).catch((x: unknown) => x);
    expect(e).toBeInstanceOf(ApiError);
    expect(e).toMatchObject({ status: 400, code: "invalid", fields: { title: "Enter a title." } });
  });

  it("reports a service it cannot reach as `unreachable`", async () => {
    server.use(http.get(`${API}/api/notes`, () => HttpResponse.error()));
    await expect(api.listNotes()).rejects.toMatchObject({ status: 0, code: "unreachable" });
  });
});

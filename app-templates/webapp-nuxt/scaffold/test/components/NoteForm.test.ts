// @vitest-environment jsdom
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";
import NoteForm from "~/components/notes/NoteForm.vue";

const field = (w: ReturnType<typeof mount>, label: string) => {
  const id = w.findAll("label").find((l) => l.text() === label)!.attributes("for");
  return w.find(`#${CSS.escape(id!)}`);
};

describe("the note form", () => {
  it("labels every field and asks for a title", () => {
    const w = mount(NoteForm);
    expect(field(w, "Title").attributes()).toHaveProperty("required");
    expect(field(w, "Note").element.tagName).toBe("TEXTAREA");
  });

  it("refuses an empty title before sending, naming the field", async () => {
    const w = mount(NoteForm);
    await field(w, "Title").setValue("   ");
    await w.find("form").trigger("submit");
    expect(w.emitted("submit")).toBeUndefined();
    expect(w.find("[role=alert]").text()).toBe("Check the fields marked below.");
    expect(field(w, "Title").attributes("aria-invalid")).toBe("true");
    expect(w.text()).toContain("Enter a title.");
  });

  it("sends the trimmed note", async () => {
    const w = mount(NoteForm);
    await field(w, "Title").setValue("  Groceries ");
    await field(w, "Note").setValue("milk");
    await w.find("form").trigger("submit");
    expect(w.emitted("submit")).toEqual([[{ title: "Groceries", body: "milk" }]]);
  });

  it("shows the server's field error and the pending state", () => {
    const w = mount(NoteForm, { props: { errors: { body: "Keep the note to 10000 characters." }, submitting: true } });
    expect(field(w, "Note").attributes("aria-invalid")).toBe("true");
    expect(w.text()).toContain("Keep the note to 10000 characters.");
    expect(w.find("button[type=submit]").attributes()).toHaveProperty("disabled");
  });
});

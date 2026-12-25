import { describe, expect, it } from "vitest";
import { renderToString } from "react-dom/server";
import { App } from "./App";

describe("App", () => {
  it("renders the shell with the top bar and the heading", () => {
    const html = renderToString(<App />);
    expect(html).toContain("ui-topbar");
    expect(html).toContain("New note");
  });
});

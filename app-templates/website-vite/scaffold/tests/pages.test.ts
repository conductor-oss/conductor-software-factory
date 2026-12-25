import { readFileSync, existsSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { pages } from "../vite.config";

const root = join(__dirname, "..");
const sitemap = readFileSync(join(root, "public/sitemap.xml"), "utf8");

describe.each(Object.values(pages))("%s", (file) => {
  const html = readFileSync(join(root, file), "utf8");
  it("has a language, a title, a description and one h1", () => {
    expect(html).toMatch(/<html[^>]* lang="[a-z-]+"/i);
    expect(html).toMatch(/<title>[^<]+<\/title>/);
    expect(html).toMatch(/<meta name="description" content="[^"]+"/);
    expect(html.match(/<h1[\s>]/g)?.length).toBe(1);
  });
  it("has header, main and footer landmarks", () => {
    for (const tag of ["header", "main", "footer"]) expect(html).toContain(`<${tag}`);
  });
  it("gives every image alt text and a size", () => {
    for (const img of html.match(/<img\b[^>]*>/g) ?? []) {
      expect(img).toMatch(/\balt="/);
      expect(img).toMatch(/\bwidth="/);
      expect(img).toMatch(/\bheight="/);
    }
  });
  it("is in the sitemap", () => {
    expect(sitemap).toContain(file === "index.html" ? "<loc>/</loc>" : `<loc>/${file}</loc>`);
  });
});

describe("the build", () => {
  it("ships at most 100 KB of JavaScript", () => {
    const assets = join(root, "dist/assets");
    if (!existsSync(assets)) return; // the check builds first; a test run alone has nothing to weigh
    const js = readdirSync(assets).filter((f) => f.endsWith(".js"));
    const bytes = js.reduce((n, f) => n + statSync(join(assets, f)).size, 0);
    expect(bytes).toBeLessThanOrEqual(100 * 1024);
  });
});

// @vitest-environment node
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { BODY_MAX, TITLE_MAX } from "../domain/notes";
import { operations } from "./client";

// The client is written against api/openapi.yaml: every operation it calls is in the file with the same method,
// path and operationId, and every operation in the file has a client function. The file's layout (two-space
// indents: paths, then methods) is read as text, so the check needs no YAML library.
const spec = readFileSync(new URL("../../api/openapi.yaml", import.meta.url), "utf8");

function specOperations(): Record<string, { method: string; path: string }> {
  const out: Record<string, { method: string; path: string }> = {};
  let path = "";
  let method = "";
  let inPaths = false;
  for (const line of spec.split("\n")) {
    if (/^\S/.test(line)) inPaths = line.startsWith("paths:");
    if (!inPaths) continue;
    const p = line.match(/^ {2}(\/\S*):\s*$/);
    if (p) path = p[1];
    const m = line.match(/^ {4}(get|put|post|patch|delete):\s*$/);
    if (m) method = m[1].toUpperCase();
    const id = line.match(/^ {6}operationId:\s*(\w+)/);
    if (id) out[id[1]] = { method, path };
  }
  return out;
}

describe("the API client", () => {
  it("calls exactly the operations api/openapi.yaml defines", () => {
    expect(operations).toEqual(specOperations());
  });

  it("holds new notes to the limits the API states", () => {
    expect(spec).toContain(`title: { type: string, minLength: 1, maxLength: ${TITLE_MAX} }`);
    expect(spec).toContain(`body: { type: string, maxLength: ${BODY_MAX} }`);
  });
});

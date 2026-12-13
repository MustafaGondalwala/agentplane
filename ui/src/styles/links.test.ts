import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Vitest runs from the ui folder (pnpm test), so the path is relative to it.
const baseCss = readFileSync("src/styles/base.css", "utf8");

// Links must use the dashboard accent, not the browser default blue and purple (tkt_3d4691eb48).
describe("dashboard links", () => {
  it("take the accent colour from the base stylesheet", () => {
    expect(baseCss).toMatch(/\na \{\s*color: var\(--accent\);\s*\}/);
  });
});

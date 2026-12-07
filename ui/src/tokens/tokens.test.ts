import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { TOKENS, generateTokensCss } from "./tokens";

const here = dirname(fileURLToPath(import.meta.url));
const designSystemMd = readFileSync(
  resolve(here, "../../../docs/ux/design-system.md"),
  "utf8",
);
const tokensCss = readFileSync(resolve(here, "../styles/tokens.css"), "utf8");

function parseColorTable(md: string): Array<{ token: string; light: string; dark: string }> {
  const rows: Array<{ token: string; light: string; dark: string }> = [];
  const re = /^\|\s*`(--[a-z0-9-]+)`\s*\|\s*`(#[0-9A-Fa-f]{6})`\s*\|\s*`(#[0-9A-Fa-f]{6})`\s*\|/gm;
  for (const match of md.matchAll(re)) {
    const token = match[1];
    const light = match[2];
    const dark = match[3];
    if (token && light && dark) {
      rows.push({ token, light, dark });
    }
  }
  return rows;
}

function parseTypeTable(
  md: string,
): Array<{ token: string; sizePx: number; lineHeightPx: number; weight: number }> {
  const rows: Array<{
    token: string;
    sizePx: number;
    lineHeightPx: number;
    weight: number;
  }> = [];
  const re = /^\|\s*`(--t-[a-z0-9]+)`\s*\|\s*(\d+)\s*\/\s*(\d+)\s*px\s*\|\s*(\d+)\s*\|/gm;
  for (const match of md.matchAll(re)) {
    const token = match[1];
    const size = match[2];
    const lh = match[3];
    const weight = match[4];
    if (token && size && lh && weight) {
      rows.push({
        token,
        sizePx: Number(size),
        lineHeightPx: Number(lh),
        weight: Number(weight),
      });
    }
  }
  return rows;
}

describe("design-system.md §2 token parity", () => {
  it("keeps ui/src/styles/tokens.css identical to generateTokensCss()", () => {
    expect(tokensCss).toBe(generateTokensCss());
  });

  it("matches every colour token in design-system.md §2.1 (light and dark)", () => {
    const docColors = parseColorTable(designSystemMd);
    expect(docColors.length).toBe(12);

    const lightKeys = Object.keys(TOKENS.color.light);
    const darkKeys = Object.keys(TOKENS.color.dark);
    expect(docColors.map((r) => r.token)).toEqual(lightKeys);
    expect(docColors.map((r) => r.token)).toEqual(darkKeys);

    for (const row of docColors) {
      const lightVal = TOKENS.color.light[row.token as keyof typeof TOKENS.color.light];
      const darkVal = TOKENS.color.dark[row.token as keyof typeof TOKENS.color.dark];
      expect(lightVal).toBe(row.light);
      expect(darkVal).toBe(row.dark);
      expect(tokensCss).toContain(`${row.token}: ${row.light};`);
      expect(tokensCss).toContain(`${row.token}: ${row.dark};`);
    }
  });

  it("matches every type scale token in design-system.md §2.2", () => {
    const docTypes = parseTypeTable(designSystemMd);
    expect(docTypes.length).toBe(6);

    const typeKeys = Object.keys(TOKENS.type);
    expect(docTypes.map((r) => r.token)).toEqual(typeKeys);

    for (const row of docTypes) {
      const spec = TOKENS.type[row.token as keyof typeof TOKENS.type];
      expect(spec).toEqual({
        sizePx: row.sizePx,
        lineHeightPx: row.lineHeightPx,
        weight: row.weight,
      });
      expect(tokensCss).toContain(`${row.token}: ${row.sizePx}px;`);
      expect(tokensCss).toContain(`${row.token}-lh: ${row.lineHeightPx}px;`);
      expect(tokensCss).toContain(`${row.token}-w: ${row.weight};`);
    }
  });
});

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
    expect(docColors.length).toBe(49);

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
      expect(spec).toMatchObject({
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

function luminance(hex: string): number {
  const [r = 0, g = 0, b = 0] = [1, 3, 5].map((at) => {
    const part = parseInt(hex.slice(at, at + 2), 16) / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [low = 0, high = 0] = [luminance(a), luminance(b)].sort((x, y) => x - y);
  return (high + 0.05) / (low + 0.05);
}

describe.each(["light", "dark"] as const)("contrast, %s", (theme) => {
  const c = TOKENS.color[theme];
  const at = (name: string) => c[name as keyof typeof c];
  const statuses = ["ok", "warn", "danger", "info", "neutral"];

  it("keeps text at 4.5:1 on every fill it is used on", () => {
    const pairs: Array<[string, string]> = [
      ["--text", "--bg"],
      ["--text", "--surface"],
      ["--text-muted", "--surface-2"],
      ["--text-muted", "--selected"],
      ["--text-muted", "--accent-tint"],
      ["--on-accent", "--accent"],
      ["--on-accent", "--accent-hover"],
      ["--on-accent", "--accent-pressed"],
      ["--message-text", "--message-bg"],
      ["--text", "--surface-raised"],
      ["--on-accent", "--danger-fill"],
      ["--accent-text", "--bg"],
      ["--accent-text", "--surface"],
      ["--accent-text", "--accent-tint"],
      ...statuses.map((s): [string, string] => [`--${s}-text`, `--${s}-tint`]),
    ];
    for (const [text, fill] of pairs) {
      expect(contrast(at(text), at(fill)), `${text} on ${fill}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("keeps control edges, dots and the focus ring at 3:1", () => {
    for (const fill of ["--bg", "--surface"]) {
      for (const mark of ["--border", "--focus", "--accent", ...statuses.map((s) => `--${s}`)]) {
        expect(contrast(at(mark), at(fill)), `${mark} on ${fill}`).toBeGreaterThanOrEqual(3);
      }
    }
  });
});

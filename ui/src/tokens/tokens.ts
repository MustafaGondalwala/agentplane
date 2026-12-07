export interface ColorTokens {
  readonly "--bg": string;
  readonly "--surface": string;
  readonly "--surface-2": string;
  readonly "--border": string;
  readonly "--text": string;
  readonly "--text-muted": string;
  readonly "--accent": string;
  readonly "--ok": string;
  readonly "--warn": string;
  readonly "--danger": string;
  readonly "--info": string;
  readonly "--focus": string;
}

export interface TypeScaleToken {
  readonly sizePx: number;
  readonly lineHeightPx: number;
  readonly weight: number;
}

export const TOKENS = {
  color: {
    light: {
      "--bg": "#F7F8FA",
      "--surface": "#FFFFFF",
      "--surface-2": "#EEF1F5",
      "--border": "#7A8491",
      "--text": "#111827",
      "--text-muted": "#4B5563",
      "--accent": "#1D4ED8",
      "--ok": "#166534",
      "--warn": "#92400E",
      "--danger": "#B91C1C",
      "--info": "#075985",
      "--focus": "#1D4ED8",
    },
    dark: {
      "--bg": "#0B0F14",
      "--surface": "#111827",
      "--surface-2": "#1F2937",
      "--border": "#6B7280",
      "--text": "#F3F4F6",
      "--text-muted": "#9CA3AF",
      "--accent": "#60A5FA",
      "--ok": "#4ADE80",
      "--warn": "#FBBF24",
      "--danger": "#F87171",
      "--info": "#7DD3FC",
      "--focus": "#93C5FD",
    },
  } satisfies { light: ColorTokens; dark: ColorTokens },
  font: {
    "--font-sans":
      'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
    "--font-mono":
      "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
  },
  type: {
    "--t-xs": { sizePx: 12, lineHeightPx: 16, weight: 400 },
    "--t-sm": { sizePx: 14, lineHeightPx: 20, weight: 400 },
    "--t-md": { sizePx: 16, lineHeightPx: 24, weight: 400 },
    "--t-lg": { sizePx: 18, lineHeightPx: 26, weight: 600 },
    "--t-xl": { sizePx: 22, lineHeightPx: 30, weight: 600 },
    "--t-2xl": { sizePx: 28, lineHeightPx: 36, weight: 700 },
  } satisfies Record<string, TypeScaleToken>,
  spacePx: [4, 8, 12, 16, 24, 32, 48] as const,
  radius: {
    "--radius-control": "6px",
    "--radius-card": "8px",
  },
  motion: {
    "--motion-fast": "120ms",
    "--motion-slow": "200ms",
  },
} as const;

function formatEntries(entries: readonly (readonly [string, string])[], indent: string): string {
  return entries.map(([k, v]) => `${indent}${k}: ${v};`).join("\n");
}

export function generateTokensCss(): string {
  const lightColors = Object.entries(TOKENS.color.light);
  const darkColors = Object.entries(TOKENS.color.dark);
  const fonts = Object.entries(TOKENS.font);
  const typeSizes = Object.entries(TOKENS.type).flatMap(([name, spec]) => [
    [name, `${spec.sizePx}px`] as const,
    [`${name}-lh`, `${spec.lineHeightPx}px`] as const,
    [`${name}-w`, `${spec.weight}`] as const,
  ]);
  const spaces = TOKENS.spacePx.map((px) => [`--sp-${px}`, `${px}px`] as const);
  const radii = Object.entries(TOKENS.radius);
  const motion = Object.entries(TOKENS.motion);

  const rootBlock = [
    formatEntries(lightColors, "  "),
    formatEntries(fonts, "  "),
    formatEntries(typeSizes, "  "),
    formatEntries(spaces, "  "),
    formatEntries(radii, "  "),
    formatEntries(motion, "  "),
  ].join("\n\n");

  const darkMediaBlock = formatEntries(darkColors, "    ");
  const darkAttrBlock = formatEntries(darkColors, "  ");

  return (
    [
      "/* Generated from ui/src/tokens/tokens.ts (docs/ux/design-system.md §2). Do not edit by hand. */",
      `:root {\n${rootBlock}\n}`,
      `@media (prefers-color-scheme: dark) {\n  :root:not([data-theme="light"]) {\n${darkMediaBlock}\n  }\n}`,
      `:root[data-theme="dark"] {\n${darkAttrBlock}\n}`,
    ].join("\n\n") + "\n"
  );
}

export interface ColorTokens {
  readonly "--bg": string;
  readonly "--surface": string;
  readonly "--surface-raised": string;
  readonly "--surface-2": string;
  readonly "--surface-hover": string;
  readonly "--selected": string;
  readonly "--hairline": string;
  readonly "--border": string;
  readonly "--text": string;
  readonly "--text-muted": string;
  readonly "--accent": string;
  readonly "--accent-hover": string;
  readonly "--accent-pressed": string;
  readonly "--on-accent": string;
  readonly "--accent-text": string;
  readonly "--accent-tint": string;
  readonly "--focus": string;
  readonly "--ok": string;
  readonly "--ok-text": string;
  readonly "--ok-tint": string;
  readonly "--warn": string;
  readonly "--warn-text": string;
  readonly "--warn-tint": string;
  readonly "--danger": string;
  readonly "--danger-text": string;
  readonly "--danger-tint": string;
  readonly "--danger-fill": string;
  readonly "--info": string;
  readonly "--info-text": string;
  readonly "--info-tint": string;
  readonly "--neutral": string;
  readonly "--neutral-text": string;
  readonly "--neutral-tint": string;
  readonly "--mark-1-bg": string;
  readonly "--mark-1-text": string;
  readonly "--mark-2-bg": string;
  readonly "--mark-2-text": string;
  readonly "--mark-3-bg": string;
  readonly "--mark-3-text": string;
  readonly "--mark-4-bg": string;
  readonly "--mark-4-text": string;
  readonly "--mark-5-bg": string;
  readonly "--mark-5-text": string;
  readonly "--mark-6-bg": string;
  readonly "--mark-6-text": string;
  readonly "--mark-7-bg": string;
  readonly "--mark-7-text": string;
  readonly "--message-bg": string;
  readonly "--message-text": string;
}

export interface TypeScaleToken {
  readonly sizePx: number;
  readonly lineHeightPx: number;
  readonly weight: number;
  readonly letterSpacing?: string;
}

/** The values come from the design gate's token list (25 December): a calm workspace. */
export const TOKENS = {
  color: {
    light: {
      "--bg": "#F7F7F8",
      "--surface": "#FFFFFF",
      "--surface-raised": "#FFFFFF",
      "--surface-2": "#F1F1F4",
      "--surface-hover": "#F5F5F7",
      "--selected": "#EBEBF0",
      "--hairline": "#E7E7EC",
      "--border": "#858792",
      "--text": "#1A1B1F",
      "--text-muted": "#5F616B",
      "--accent": "#4F46E5",
      "--accent-hover": "#4338CA",
      "--accent-pressed": "#3730A3",
      "--on-accent": "#FFFFFF",
      "--accent-text": "#4338CA",
      "--accent-tint": "#EEF0FF",
      "--focus": "#4F46E5",
      "--ok": "#1A7F4B",
      "--ok-text": "#17693F",
      "--ok-tint": "#E3F4EA",
      "--warn": "#B45309",
      "--warn-text": "#8A4B0B",
      "--warn-tint": "#FDF0D9",
      "--danger": "#C8322B",
      "--danger-text": "#B42318",
      "--danger-tint": "#FDECEA",
      "--danger-fill": "#C8322B",
      "--info": "#0E7490",
      "--info-text": "#0B5F77",
      "--info-tint": "#DFF2F6",
      "--neutral": "#858792",
      "--neutral-text": "#4A4C55",
      "--neutral-tint": "#EAEAEF",
      "--mark-1-bg": "#E3ECFF",
      "--mark-1-text": "#2B4EA8",
      "--mark-2-bg": "#EEE7FF",
      "--mark-2-text": "#5B3BB0",
      "--mark-3-bg": "#DDF3EF",
      "--mark-3-text": "#0F5F56",
      "--mark-4-bg": "#FCEFD6",
      "--mark-4-text": "#7A4A05",
      "--mark-5-bg": "#FCE7F1",
      "--mark-5-text": "#9B2C63",
      "--mark-6-bg": "#E1F3E6",
      "--mark-6-text": "#1F6B3A",
      "--mark-7-bg": "#E8EAEE",
      "--mark-7-text": "#3D4350",
      "--message-bg": "#1A1B1F",
      "--message-text": "#FFFFFF",
    },
    dark: {
      "--bg": "#0E0F12",
      "--surface": "#18191E",
      "--surface-raised": "#1F2127",
      "--surface-2": "#212329",
      "--surface-hover": "#1E1F25",
      "--selected": "#272930",
      "--hairline": "#2B2D35",
      "--border": "#737685",
      "--text": "#EDEEF1",
      "--text-muted": "#A3A6B1",
      "--accent": "#5B5BD6",
      "--accent-hover": "#6663DB",
      "--accent-pressed": "#4F4FC4",
      "--on-accent": "#FFFFFF",
      "--accent-text": "#AAB4FF",
      "--accent-tint": "#1F2147",
      "--focus": "#8F97FF",
      "--ok": "#3FB97A",
      "--ok-text": "#74D9A3",
      "--ok-tint": "#12301F",
      "--warn": "#E0A23A",
      "--warn-text": "#F0BE6A",
      "--warn-tint": "#33250D",
      "--danger": "#F26A60",
      "--danger-text": "#FF9A91",
      "--danger-tint": "#3A1715",
      "--danger-fill": "#C4413A",
      "--info": "#3BB8D4",
      "--info-text": "#86D6E8",
      "--info-tint": "#0E2F38",
      "--neutral": "#737685",
      "--neutral-text": "#C5C7CF",
      "--neutral-tint": "#2C2E36",
      "--mark-1-bg": "#1B2A4D",
      "--mark-1-text": "#A9C2FF",
      "--mark-2-bg": "#2A2150",
      "--mark-2-text": "#C9B8FF",
      "--mark-3-bg": "#12332F",
      "--mark-3-text": "#7FD6C8",
      "--mark-4-bg": "#33270F",
      "--mark-4-text": "#EFC377",
      "--mark-5-bg": "#3A1B2B",
      "--mark-5-text": "#F5A8CB",
      "--mark-6-bg": "#15301F",
      "--mark-6-text": "#86D8A4",
      "--mark-7-bg": "#2A2D35",
      "--mark-7-text": "#C5C7CF",
      "--message-bg": "#1F2127",
      "--message-text": "#EDEEF1",
    },
  } satisfies { light: ColorTokens; dark: ColorTokens },
  font: {
    "--font-sans": '"Inter Variable", "Inter", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
    "--font-mono": "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
  },
  weight: {
    "--w-regular": "400",
    "--w-medium": "500",
    "--w-semibold": "600",
    "--w-bold": "700",
  },
  type: {
    "--t-xs": { sizePx: 12, lineHeightPx: 16, weight: 400 },
    "--t-sm": { sizePx: 14, lineHeightPx: 20, weight: 400 },
    "--t-md": { sizePx: 16, lineHeightPx: 24, weight: 400 },
    "--t-lg": { sizePx: 20, lineHeightPx: 28, weight: 600, letterSpacing: "-0.01em" },
    "--t-xl": { sizePx: 24, lineHeightPx: 32, weight: 600, letterSpacing: "-0.015em" },
    "--t-2xl": { sizePx: 30, lineHeightPx: 36, weight: 700, letterSpacing: "-0.02em" },
  } satisfies Record<string, TypeScaleToken>,
  spacePx: [2, 4, 8, 12, 16, 20, 24, 32, 40, 48, 64] as const,
  radius: {
    "--radius-tag": "4px",
    "--radius-control": "8px",
    "--radius-card": "12px",
    "--radius-pill": "999px",
  },
  size: {
    "--control-h": "36px",
    "--control-h-lg": "44px",
    "--target-min": "44px",
    "--row-min": "60px",
    "--header-h": "56px",
    "--menu-w": "220px",
    "--content-max": "980px",
  },
  motion: {
    "--motion-fast": "120ms",
    "--motion-slow": "200ms",
    "--ease": "cubic-bezier(.2, 0, 0, 1)",
  },
  focusRing: {
    "--focus-ring": "0 0 0 2px var(--surface), 0 0 0 4px var(--focus)",
  },
  elevation: {
    light: {
      "--shadow-card": "0 1px 2px rgba(16, 24, 40, .05), 0 1px 3px rgba(16, 24, 40, .04)",
      "--shadow-raised": "0 4px 12px -2px rgba(16, 24, 40, .10), 0 2px 4px -2px rgba(16, 24, 40, .06)",
      "--shadow-overlay": "0 16px 40px -8px rgba(16, 24, 40, .20), 0 4px 12px -4px rgba(16, 24, 40, .10)",
    },
    dark: {
      "--shadow-card": "0 1px 2px rgba(0, 0, 0, .40)",
      "--shadow-raised": "0 6px 16px -4px rgba(0, 0, 0, .55), 0 2px 4px -2px rgba(0, 0, 0, .40)",
      "--shadow-overlay": "0 20px 48px -12px rgba(0, 0, 0, .70)",
    },
  },
} as const;

function formatEntries(entries: readonly (readonly [string, string])[], indent: string): string {
  return entries.map(([k, v]) => `${indent}${k}: ${v};`).join("\n");
}

export function generateTokensCss(): string {
  const typeSizes = Object.entries(TOKENS.type as Record<string, TypeScaleToken>).flatMap(([name, spec]) => [
    [name, `${spec.sizePx}px`] as const,
    [`${name}-lh`, `${spec.lineHeightPx}px`] as const,
    [`${name}-w`, `${spec.weight}`] as const,
    ...(spec.letterSpacing ? [[`${name}-ls`, spec.letterSpacing] as const] : []),
  ]);
  const spaces = TOKENS.spacePx.map((px) => [`--sp-${px}`, `${px}px`] as const);
  const rootBlock = [
    Object.entries(TOKENS.color.light),
    Object.entries(TOKENS.font),
    Object.entries(TOKENS.weight),
    typeSizes,
    spaces,
    Object.entries(TOKENS.radius),
    Object.entries(TOKENS.elevation.light),
    Object.entries(TOKENS.focusRing),
    Object.entries(TOKENS.size),
    Object.entries(TOKENS.motion),
  ]
    .map((entries) => formatEntries(entries, "  "))
    .join("\n\n");
  const dark = [...Object.entries(TOKENS.color.dark), ...Object.entries(TOKENS.elevation.dark)];

  return (
    [
      "/* Generated from ui/src/tokens/tokens.ts (docs/ux/design-system.md §2). Do not edit by hand. */",
      `:root {\n${rootBlock}\n}`,
      `@media (prefers-color-scheme: dark) {\n  :root:not([data-theme="light"]) {\n${formatEntries(dark, "    ")}\n  }\n}`,
      `:root[data-theme="dark"] {\n${formatEntries(dark, "  ")}\n}`,
    ].join("\n\n") + "\n"
  );
}

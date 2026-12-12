import preact from "@preact/preset-vite";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [preact()],
  test: {
    environment: "jsdom",
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/types/**"],
      // Floors just under the baseline of issue #17. Raise them as tests land; never lower.
      thresholds: { statements: 55, lines: 55, branches: 68, functions: 46 },
    },
  },
});

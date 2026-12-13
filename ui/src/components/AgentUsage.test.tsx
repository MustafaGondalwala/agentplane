import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeUsage } from "../api/normalize";
import type { LoadPhase, UsageReport } from "../api/types";
import { AgentUsageView } from "./AgentUsage";

function text(usage: UsageReport | null, phase: LoadPhase = "ready", error: string | null = null): string {
  const container = document.body.appendChild(document.createElement("div"));
  render(<AgentUsageView phase={phase} usage={usage} error={error} onRetry={() => {}} />, container);
  return container.textContent ?? "";
}

const row = (cache_write: number | null) => ({
  agent_id: "w1",
  client: "antigravity",
  input: 1000,
  cache_write,
  cache_read: 2,
  output: 3,
});

describe("AgentUsageView", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("sums the days and says unknown for a count the app does not give", () => {
    const usage = normalizeUsage({ usage: { enabled_antigravity: true, rows: [row(null), row(null)] } });
    const shown = text(usage);
    expect(shown).toContain("2,000");
    expect(shown).toContain("unknown");
    expect(shown).toContain("Antigravity reader: on");
  });

  it("shows why an agent is not measured", () => {
    const usage = normalizeUsage({
      usage: {
        enabled: true,
        not_measured: ["w2"],
        not_measured_reasons: { w2: "no chat is bound to this agent" },
      },
    });
    expect(text(usage)).toContain("w2 · Not measured: no chat is bound to this agent");
  });

  it("says when both readers are off", () => {
    expect(text(normalizeUsage({ usage: {} }))).toContain("Both readers are off");
  });

  it("shows an error when the load fails", () => {
    expect(text(null, "error", "the daemon said no")).toContain("Could not load token use.");
  });
});

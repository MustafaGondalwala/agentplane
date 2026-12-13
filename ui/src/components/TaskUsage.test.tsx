import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import { TaskUsagePanel } from "./TaskUsage";

function usageOf(usage: Record<string, unknown>) {
  const detail = normalizeTaskDetail({ task: { task_id: "task_1", title: "T", state: "done", usage } });
  if (!detail.usage) throw new Error("no usage");
  return detail.usage;
}

function text(usage: Record<string, unknown>): string {
  const container = document.body.appendChild(document.createElement("div"));
  render(<TaskUsagePanel usage={usageOf(usage)} />, container);
  return container.textContent ?? "";
}

const COUNTS = { input: 1200, cache_write: 0, cache_read: 34000, output: 5 };

describe("TaskUsagePanel", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("shows the counts and says who is counted", () => {
    const shown = text({ known: true, partial: false, ...COUNTS });
    expect(shown).toContain("34,000");
    expect(shown).toContain("Assignee only");
    expect(shown).not.toContain("Partial");
  });

  it("says when the figure is partial", () => {
    expect(text({ known: true, partial: true, ...COUNTS })).toContain("Partial");
  });

  it("says unknown, never zero, when nothing can be tied to the task", () => {
    const shown = text({ known: false, input: null, output: null });
    expect(shown).toContain("Unknown: no token count");
    expect(shown).not.toContain("0");
  });
});

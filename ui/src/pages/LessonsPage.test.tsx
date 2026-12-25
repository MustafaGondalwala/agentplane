import { render } from "preact";
import { act } from "preact/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { normalizeLessons } from "../api/normalize";
import type { LoadPhase } from "../api/types";
import { LessonsView } from "./LessonsPage";

const BODY = {
  master: "off",
  waiting: [
    { id: "know_w1", title: "Waiting one", status: "proposed", evidence: ["app.py"], yours: true },
    { id: "know_w2", title: "Waiting two", status: "needs_review", evidence: [] },
  ],
  done: [
    {
      id: "act_1",
      action: "drop",
      rule: "one-task",
      reason: "Only once.",
      by: "boss",
      at: "2026-12-24T10:00:00+00:00",
      title: "Gone one",
      undone: false,
    },
    { id: "act_2", action: "keep", rule: "useful", by: "boss", at: "", title: "Back one", undone: true },
  ],
  kept: [{ id: "know_k1", title: "Kept one", summary: "BECAUSE x", modules: ["api"] }],
  drop_rules: ["outdated", "one-task"],
};

const actions = { onKeep: vi.fn(), onDrop: vi.fn(), onUndo: vi.fn(), onSwitch: vi.fn() };

function mount(body: unknown, phase: LoadPhase = "ready", failed: string | null = null): HTMLDivElement {
  const container = document.body.appendChild(document.createElement("div"));
  render(
    <LessonsView
      projectName="Core"
      phase={phase}
      model={body === null ? null : normalizeLessons(body)}
      error="daemon gone"
      asOf={null}
      onRetry={() => {}}
      busy={false}
      failed={failed}
      {...actions}
    />,
    container,
  );
  return container;
}

function press(view: HTMLElement, label: string): void {
  const button = [...view.querySelectorAll("button")].find((item) => item.textContent === label);
  act(() => button?.click());
}

describe("LessonsView", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.clearAllMocks();
  });

  it("shows what waits, what was done with rule and reason, and what is kept, with no ids", () => {
    const view = mount(BODY);
    const text = view.textContent ?? "";
    for (const part of [
      "Waiting one",
      "Only you can decide this one.",
      "Its proof changed",
      "No proof named.",
      "Dropped by boss",
      "because it is about one task only. Only once.",
      "Undone.",
      "Kept one",
      "api",
      "lesson work is off",
    ]) {
      expect(text).toContain(part);
    }
    expect(text).not.toMatch(/know_|act_/);
    expect(view.querySelector(".page-header h1")?.textContent).toBe("Lessons");
    expect(view.querySelectorAll(".page-sentence").length).toBe(1);
    expect(view.textContent).toContain("Done in the last 7 days");
    expect(view.textContent).not.toContain("Master did for lessons");
  });

  it("with the master on, waits for you counts only yours and lists the rest for the master", () => {
    const view = mount({ ...BODY, master: "on" });
    expect(view.querySelector(".page-sentence")?.textContent).toBe("1 lesson waits for you.");
    const yours = view.querySelector("[aria-labelledby='lessons-waiting-heading']");
    const master = view.querySelector("[aria-labelledby='lessons-master-heading']");
    expect(yours?.textContent).toContain("Waiting one");
    expect(yours?.textContent).not.toContain("Waiting two");
    expect(master?.textContent).toContain("The master will sort these");
    expect(master?.textContent).toContain("Waiting two");
    expect(master?.querySelectorAll("button").length).toBeGreaterThan(0);
    const keep = [...(master?.querySelectorAll("button") ?? [])].find((item) => item.textContent === "Keep");
    act(() => keep?.click());
    expect(actions.onKeep).toHaveBeenCalledWith("know_w2");
  });

  it("writes by you when the human decided, and keeps the master name otherwise", () => {
    const view = mount({
      ...BODY,
      done: [
        { id: "act_h", action: "keep", rule: "useful", reason: "Yes.", by: "human", at: "", title: "Mine", undone: false },
        { id: "act_m", action: "drop", rule: "outdated", reason: "Old.", by: "boss", at: "", title: "Theirs", undone: false },
      ],
    });
    expect(view.textContent).toContain("Kept by you");
    expect(view.textContent).toContain("Dropped by boss");
  });

  it("keeps, undoes and switches on; drop waits for a reason", () => {
    const view = mount(BODY);
    press(view, "Keep");
    expect(actions.onKeep).toHaveBeenCalledWith("know_w1");
    press(view, "Undo");
    expect(actions.onUndo).toHaveBeenCalledWith("act_1");
    press(view, "Let the master sort lessons");
    expect(actions.onSwitch).toHaveBeenCalledWith("on");
    press(view, "Drop");
    expect(actions.onDrop).not.toHaveBeenCalled();
    const select = view.querySelector("select") as HTMLSelectElement;
    act(() => {
      select.value = "outdated";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    press(view, "Drop");
    expect(actions.onDrop).toHaveBeenCalledWith("know_w1", "outdated");
  });

  it("offers to switch off when on, and says so when every part is empty", () => {
    const view = mount({ master: "on" });
    expect(view.textContent).toContain("No lesson waits.");
    expect(view.textContent).toContain("Nothing in the last seven days.");
    expect(view.textContent).toContain("No lesson is kept yet.");
    press(view, "Stop the master sorting lessons");
    expect(actions.onSwitch).toHaveBeenCalledWith("off");
  });

  it("shows loading, a read error and a refused change", () => {
    expect(mount(null, "loading").textContent).toContain("Reading lessons");
    expect(mount(null, "error").textContent).toContain("daemon gone");
    expect(mount(BODY, "ready", "too late").textContent).toContain("Not changed: too late");
  });
});

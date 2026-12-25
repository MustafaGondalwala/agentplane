import { describe, expect, it } from "vitest";
import type { TaskCard, TaskState } from "../api/types";
import { ageTone, columnOf, inColumn, listed, summaryLine, turnLine } from "./tasks";

const NOW = Date.parse("2026-12-25T12:00:00Z");
const ago = (count: number) => new Date(NOW - count * 86_400_000).toISOString();

function card(state: TaskState, age = 0, more: Partial<TaskCard> = {}): TaskCard {
  return {
    task_id: `${state}-${age}`,
    title: state,
    module: "",
    assignee: "dev-1",
    reviewer: "",
    qa_agent: "",
    state,
    next_action: "",
    updated_at: ago(age),
    prev_state: null,
    blocked_reason: null,
    ...more,
  };
}

describe("tasks by whose turn", () => {
  it("puts each state in its column", () => {
    const columns: Array<[TaskState, string | null]> = [
      ["intake", "not_started"],
      ["assigned", "working"],
      ["planning", "working"],
      ["plan_review", "your_turn"],
      ["in_progress", "working"],
      ["in_review", "working"],
      ["final_gate", "your_turn"],
      ["blocked", "hold"],
      ["done", "done"],
      ["cancelled", null],
    ];
    for (const [state, column] of columns) expect(columnOf(card(state))).toBe(column);
    expect(columnOf(card("assigned", 0, { assignee: "" }))).toBe("not_started");
  });

  it("turns amber at 3 days and red at 7, on started work only", () => {
    expect(ageTone(card("in_progress", 2), NOW)).toBeNull();
    expect(ageTone(card("in_progress", 3), NOW)).toBe("amber");
    expect(ageTone(card("in_progress", 7), NOW)).toBe("red");
    for (const state of ["intake", "plan_review", "blocked", "done"] as const) {
      expect(ageTone(card(state, 30), NOW)).toBeNull();
    }
  });

  it("says whose turn and for how long", () => {
    expect(turnLine(card("plan_review", 4), NOW)).toBe("Read the plan · waiting 4 days");
    expect(turnLine(card("final_gate", 1), NOW)).toBe("Read the result · waiting 1 day");
    expect(turnLine(card("in_progress", 5), NOW)).toBe("Stuck · 5 days");
  });

  it("keeps Done to 14 days, newest first, and lists open work with yours first", () => {
    const cards = [card("done", 20), card("done", 5), card("done", 1), card("intake", 9), card("in_progress", 4), card("plan_review", 1)];
    expect(inColumn(cards, "done", NOW).map((c) => c.task_id)).toEqual(["done-1", "done-5"]);
    expect(listed(cards, "open", NOW).map((c) => c.state)).toEqual(["plan_review", "in_progress", "intake"]);
    expect(listed(cards, "stuck", NOW).map((c) => c.state)).toEqual(["in_progress"]);
    expect(summaryLine(cards, NOW)).toBe("1 decision waits for you; the oldest has waited 1 day.");
    expect(summaryLine([], NOW)).toBe("Nothing waits for you.");
  });
});

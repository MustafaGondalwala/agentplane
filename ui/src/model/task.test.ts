import { describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import { blocked, currentPlan, lessonText, planChanges, turnSentence } from "./task";

const NOW = Date.parse("2026-12-25T12:00:00Z");

const plan = (id: string, status: string, files: string[]) => ({ plan_id: id, version: id, status, files_to_touch: files, steps: [] });

describe("task model", () => {
  it("lists what a waiting plan adds to all approved plans and never a removal", () => {
    const { plans } = normalizeTaskDetail({
      task: {
        task_id: "task_1",
        state: "plan_review",
        plans: [plan("1", "approved", ["a.py"]), plan("2", "approved", ["b.css"]), plan("3", "pending_approval", ["a.py", "c.py"])],
      },
    });

    expect(planChanges(plans)).toEqual({ files: ["c.py"], steps: [] });
    expect(currentPlan(plans)?.id).toBe("3");
    expect(planChanges(plans.slice(0, 2))).toBeNull();
  });

  it("says whose turn it is and how long it waited", () => {
    const detail = normalizeTaskDetail({
      task: {
        task_id: "task_1",
        state: "plan_review",
        plans: [plan("2", "pending_approval", [])],
        gates: [{ gate_id: "g", gate_type: "plan_approval", status: "pending", created_at: "2026-12-21T12:00:00Z" }],
      },
    });

    expect(turnSentence(detail, false, NOW)).toBe("Your turn: approve plan 2. It has waited 4 days.");
    expect(turnSentence(normalizeTaskDetail({ task: { task_id: "t", state: "planning", assignee: "dev-1" } }), false)).toBe(
      "Waiting for dev-1 to send a plan.",
    );
  });

  it("says why approval is blocked and who acts", () => {
    const records = { prs: [], gate2_ready: false, gate2_blockers: ["#306 has failing CI", "#306 has no QA verdict"] };

    expect(blocked(records, "dev-3", "tester-1")).toEqual([
      { why: "the automatic checks of pull request #306 failed", who: "dev-3 has to fix this. You do nothing yet." },
      { why: "pull request #306 is not tested yet", who: "tester-1 has to test it. You do nothing yet." },
    ]);
  });

  it("leaves the lesson id out of a shown lesson", () => {
    expect(lessonText("lesson know_1, learned by an agent, not a rule: X")).toBe("Learned by an agent, not a rule: X");
  });
});

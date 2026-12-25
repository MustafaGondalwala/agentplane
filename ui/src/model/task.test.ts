import { describe, expect, it } from "vitest";
import { normalizeTaskDetail } from "../api/normalize";
import { blocked, currentPlan, lessonText, planChanges, sentBackBy, turnSentence } from "./task";

const NOW = Date.parse("2026-12-25T12:00:00Z");

const plan = (id: string, status: string, files: string[]) => ({ plan_id: id, version: id, status, files_to_touch: files, steps: [] });

describe("task model", () => {
  const changed = (before: object, after: object) =>
    planChanges(
      normalizeTaskDetail({
        task: {
          task_id: "task_1",
          state: "plan_review",
          plans: [
            { plan_id: "1", version: 1, status: "approved", ...before },
            { plan_id: "2", version: 2, status: "pending_approval", ...after },
          ],
        },
      }).plans,
    );
  const small = { files_to_touch: ["a.py"], steps: ["build"], test_plan: ["run a"] };
  const wide = { files_to_touch: ["a.py", "tests/test_a.py"], steps: ["build", "ship"], test_plan: ["run a", "run b"] };

  it("lists what a waiting plan only adds and names a test file without its path", () => {
    const added = ["one test file", "step: ship", "check: run b"];
    expect(changed(small, wide)).toEqual({ since: "1", added, removed: [], filesStay: false });
  });

  it("lists removed steps and checks, never a removed file", () => {
    const removed = ["step: ship", "check: run b"];
    expect(changed(wide, small)).toEqual({ since: "1", added: [], removed, filesStay: true });
  });

  it("removes no file when a plan lists only new ones, and nothing when nothing changed", () => {
    expect(changed(small, { files_to_touch: ["b.py"], steps: ["build"], test_plan: ["run a"] })).toEqual({
      since: "1",
      added: ["file b.py"],
      removed: [],
      filesStay: true,
    });
    expect(changed(wide, wide)).toEqual({ since: "1", added: [], removed: [], filesStay: false });
  });

  it("counts a file of any approved plan as not new and compares removals with the last", () => {
    const { plans } = normalizeTaskDetail({
      task: {
        task_id: "task_1",
        state: "plan_review",
        plans: [plan("1", "approved", ["a.py"]), plan("2", "approved", ["b.css"]), plan("3", "pending_approval", ["a.py", "c.py"])],
      },
    });

    expect(planChanges(plans)).toEqual({ since: "2", added: ["file c.py"], removed: [], filesStay: true });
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

  it("says who sent the work back", () => {
    const back = (test: string, review: string, decidedAt = "2026-12-25T09:00:00Z") =>
      normalizeTaskDetail({
        task: {
          task_id: "task_1",
          state: "in_progress",
          assignee: "maker",
          delivered: { hand_in: { summary: "s", at: "2026-12-25T10:00:00Z" }, test: { verdict: test }, review: { verdict: review } },
        },
        decisions: [{ gate: 2, decision: "changes_requested", decided_by: "human", at: decidedAt }],
      });
    expect(sentBackBy(back("fail", "pass"))).toBe("tester");
    expect(turnSentence(back("", "changes_requested"), false)).toBe("The reviewer sent it back. maker is fixing it.");
    expect(turnSentence(back("pass", "pass", "2026-12-25T11:00:00Z"), false)).toBe("You asked for changes. maker is fixing it.");
    expect(sentBackBy(back("pass", "pass"))).toBeNull();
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

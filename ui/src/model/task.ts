/** What the Task page says, worked out from the task's own records. */
import type { PullRequestRecords, TaskDetail, TaskPlan } from "../api/types";
import { waitingFor } from "../format";

/** The plan that waits for the human, if one does. */
export function waitingPlan(plans: readonly TaskPlan[]): TaskPlan | null {
  return [...plans].reverse().find((plan) => plan.status === "pending_approval") ?? null;
}

/** The plan the page shows: the waiting one, else the last approved, else the last sent. */
export function currentPlan(plans: readonly TaskPlan[]): TaskPlan | null {
  const approved = [...plans].reverse().find((plan) => plan.status === "approved");
  return waitingPlan(plans) ?? approved ?? plans[plans.length - 1] ?? null;
}

export interface PlanChanges {
  /** The number of the last approved plan. */
  since: string;
  added: string[];
  removed: string[];
  /** True when the waiting plan does not name a file approved before; it stays allowed. */
  filesStay: boolean;
}

const TEST_FILE = /(^|\/)(tests?\/|test_[^/]*$)|[._](test|spec)\.[a-z]+$/;

/** Files by path; test files only counted. */
function fileLines(files: string[]): string[] {
  const tests = files.filter((file) => TEST_FILE.test(file)).length;
  const lines = files.filter((file) => !TEST_FILE.test(file)).map((file) => `file ${file}`);
  if (tests > 0) lines.push(tests === 1 ? "one test file" : `${tests} test files`);
  return lines;
}

/**
 * What the waiting plan adds to the approved plans, and which steps and checks of the last approved
 * one it drops; null when there is nothing to compare. Approved files add up, so none is removed.
 */
export function planChanges(plans: readonly TaskPlan[]): PlanChanges | null {
  const waiting = waitingPlan(plans);
  const approved = plans.filter((plan) => plan.status === "approved");
  const last = approved[approved.length - 1];
  if (!waiting || !last) return null;
  const without = (items: string[], others: string[]) => items.filter((item) => !others.includes(item));
  const lines = (files: string[], steps: string[], checks: string[]) => [
    ...fileLines(files),
    ...steps.map((step) => `step: ${step}`),
    ...checks.map((check) => `check: ${check}`),
  ];
  const approvedFiles = approved.flatMap((plan) => plan.files);
  return {
    since: last.version,
    added: lines(
      without(waiting.files, approvedFiles),
      without(waiting.steps, approved.flatMap((plan) => plan.steps)),
      without(waiting.checks, approved.flatMap((plan) => plan.checks)),
    ),
    removed: lines([], without(last.steps, waiting.steps), without(last.checks, waiting.checks)),
    filesStay: without(approvedFiles, waiting.files).length > 0,
  };
}

export interface Blocked {
  why: string;
  who: string;
}

/** Why the result cannot be approved yet, and who has to act, in plain words. */
export function blocked(records: PullRequestRecords | null, assignee: string, tester: string): Blocked[] {
  const worker = assignee || "the assignee";
  const checker = tester || "the tester";
  const fixes = `${worker} has to fix this. You do nothing yet.`;
  const tests = `${checker} has to test it. You do nothing yet.`;
  const rules: Array<[RegExp, (pr: string) => string, string]> = [
    [/^(#\d+) is a draft$/, (pr) => `pull request ${pr} is still a draft`, fixes],
    [/^(#\d+) has failing CI$/, (pr) => `the automatic checks of pull request ${pr} failed`, fixes],
    [/^(#\d+) has pending CI$/, (pr) => `the automatic checks of pull request ${pr} are still running`, "Wait for them to finish."],
    [/^(#\d+) has unknown CI$/, (pr) => `the automatic checks of pull request ${pr} have no known result`, fixes],
    [/^(#\d+) has no QA verdict$/, (pr) => `pull request ${pr} is not tested yet`, tests],
    [/^(#\d+) has a stale QA verdict$/, (pr) => `pull request ${pr} changed after it was tested`, tests],
    [/^(#\d+) failed QA$/, (pr) => `pull request ${pr} failed its test`, fixes],
  ];
  return (records?.gate2_blockers ?? []).map((blocker) => {
    for (const [pattern, why, who] of rules) {
      const found = pattern.exec(blocker);
      if (found?.[1]) return { why: why(found[1]), who };
    }
    return { why: blocker, who: "Ask the master." };
  });
}

/** Who sent the handed-in work back while it is being fixed; null when nobody did. */
export function sentBackBy(detail: TaskDetail): "tester" | "reviewer" | "you" | null {
  const { task, delivered, decisions } = detail;
  if (task.state !== "in_progress" || !delivered?.hand_in) return null;
  const { test, review, hand_in } = delivered;
  if (test.verdict && test.verdict !== "pass") return "tester";
  if (review.verdict && review.verdict !== "pass") return "reviewer";
  const since = hand_in.at ?? "";
  const asked = decisions.some(
    (item) => item.gate === 2 && item.decided_by === "human" && item.decision === "changes_requested" && item.at > since,
  );
  return asked ? "you" : null;
}

/** Whose turn it is, in one sentence. */
export function turnSentence(detail: TaskDetail, held: boolean, now = Date.now()): string {
  const { task } = detail;
  const gate = task.state === "plan_review" ? 1 : task.state === "final_gate" ? 2 : null;
  if (gate) {
    const pending = detail.pending_gates.find((item) => item.gate === gate);
    const waited = waitingFor(pending?.requested_at, now)?.replace(/^waiting /, "");
    if (gate === 2 && held) return "You cannot approve the result yet.";
    const plan = waitingPlan(detail.plans);
    const what = gate === 1 ? `approve plan${plan?.version ? ` ${plan.version}` : ""}` : "approve the result";
    return `Your turn: ${what}.${waited ? ` It has waited ${waited}.` : ""}`;
  }
  if (task.state === "done") return "Done. Nothing is needed from you.";
  if (task.state === "cancelled") return "Cancelled. Nothing is needed from you.";
  if (task.state === "blocked") return `Blocked${task.blocked_reason ? `: ${task.blocked_reason}` : ""}.`;
  if (task.state === "intake") return "Waiting for the master to assign this task.";
  const worker = task.assignee || "an assignee";
  if (task.state === "assigned" || task.state === "planning") {
    return detail.plans[detail.plans.length - 1]?.status === "changes_requested"
      ? `You asked for changes. ${worker} is writing a new plan.`
      : `Waiting for ${worker} to send a plan.`;
  }
  const sender = sentBackBy(detail);
  if (sender === "you") return `You asked for changes. ${worker} is fixing it.`;
  if (sender) return `The ${sender} sent it back. ${worker} is fixing it.`;
  return task.next_action || `Waiting for ${worker}.`;
}

/** A shown lesson without its id, which belongs in Details. */
export function lessonText(line: string): string {
  return line.replace(/^lesson \S+, /, "").replace(/^learned/, "Learned");
}

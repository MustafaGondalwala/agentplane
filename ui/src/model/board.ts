import type { TaskCard, TaskState, TicketFilter, TicketState } from "../api/types";

export const BOARD_COLUMNS = [
  "intake",
  "plan",
  "gate1",
  "dev",
  "rev_qa",
  "gate2",
  "done",
] as const;

export type BoardColumnId = (typeof BOARD_COLUMNS)[number];

export const COLUMN_LABEL: Record<(typeof BOARD_COLUMNS)[number], string> = {
  intake: "Intake",
  plan: "Plan",
  gate1: "Gate 1",
  dev: "Approved / in work",
  rev_qa: "Rev/QA",
  gate2: "Gate 2",
  done: "Done",
};

const COLUMN_FOR: Record<Exclude<TaskState, "blocked" | "cancelled">, (typeof BOARD_COLUMNS)[number]> = {
  intake: "intake",
  assigned: "intake",
  planning: "plan",
  plan_review: "gate1",
  in_progress: "dev",
  in_review: "rev_qa",
  final_gate: "gate2",
  done: "done",
};

export function columnForCard(card: TaskCard): (typeof BOARD_COLUMNS)[number] | "cancelled" | null {
  if (card.state === "cancelled") return "cancelled";
  if (card.state === "blocked") {
    if (!card.prev_state || card.prev_state === "blocked" || card.prev_state === "cancelled") return null;
    return COLUMN_FOR[card.prev_state];
  }
  return COLUMN_FOR[card.state];
}

export function stageName(state: TaskState): string {
  if (state === "blocked") return "Blocked";
  if (state === "cancelled") return "Cancelled";
  if (state === "plan_review") return "Gate 1";
  if (state === "final_gate") return "Gate 2";
  if (state === "in_review") return "Rev/QA";
  if (state === "in_progress") return "Approved / in work";
  if (state === "assigned" || state === "planning") return "Plan";
  if (state === "done") return "Done";
  return "Not started";
}

export function ticketGroup(state: TicketState): TicketFilter {
  if (state === "fixed") return "awaiting_verify";
  if (state === "deferred") return "deferred";
  if (state === "verified" || state === "closed" || state === "rejected" || state === "duplicate") {
    return "closed";
  }
  return "open";
}

export function ticketStateLabel(state: TicketState): string {
  if (state === "fixed") return "fixed, awaiting QA verify";
  return state;
}

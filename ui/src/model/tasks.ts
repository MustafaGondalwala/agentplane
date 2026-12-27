import type { TaskCard, TicketSummary } from "../api/types";
import { ticketGroup } from "./board";

export const COLUMNS = ["not_started", "your_turn", "working", "done", "hold"] as const;
export type Column = (typeof COLUMNS)[number];

export const AMBER_DAYS = 3;
export const RED_DAYS = 7;
export const DONE_DAYS = 14;

const DAY = 86_400_000;

/** Which column a task belongs to; cancelled tasks have none. */
export function columnOf(card: TaskCard): Column | null {
  if (card.state === "cancelled") return null;
  if (card.state === "done") return "done";
  if (card.state === "blocked") return "hold";
  if (card.state === "plan_review" || card.state === "final_gate") return "your_turn";
  if (card.state === "intake" || (card.state === "assigned" && !card.assignee)) return "not_started";
  return "working";
}

export function daysSince(iso: string, now: number): number {
  const then = Date.parse(iso);
  return Number.isNaN(then) ? 0 : Math.max(0, Math.floor((now - then) / DAY));
}

export function days(count: number): string {
  if (count === 0) return "less than a day";
  return count === 1 ? "1 day" : `${count} days`;
}

/** Colour shows age on started work only. */
export function ageTone(card: TaskCard, now: number): "amber" | "red" | null {
  if (columnOf(card) !== "working") return null;
  const age = daysSince(card.updated_at, now);
  if (age >= RED_DAYS) return "red";
  return age >= AMBER_DAYS ? "amber" : null;
}

export function isStuck(card: TaskCard, now: number): boolean {
  return ageTone(card, now) !== null;
}

/** Task, ticket, plan and gate ids are not for the human. */
export function withoutIds(text: string): string {
  return text.replace(/\b(task|tkt|plan|gate|order|ask)_[0-9a-f]{6,}\b/gi, "a task");
}

export function turnLine(card: TaskCard, now: number): string {
  const age = days(daysSince(card.updated_at, now));
  const column = columnOf(card);
  if (column === "your_turn") {
    return `${card.state === "plan_review" ? "Read the plan" : "Read the result"} · waiting ${age}`;
  }
  if (column === "not_started") return "No owner yet";
  if (column === "done") return `Done · ${card.updated_at.slice(0, 10)}`;
  if (column === "hold") return `On hold · ${age}`;
  if (isStuck(card, now)) return `Stuck · ${age}`;
  return `Agents working · ${age}`;
}

export function reasonLine(card: TaskCard): string {
  const who = card.assignee || "an agent";
  if (card.state === "blocked") return withoutIds(card.blocked_reason ?? "No reason recorded");
  if (card.state === "assigned" && card.assignee) return `Waits for ${who} to plan it`;
  if (card.state === "planning") return `Being planned by ${who}`;
  if (card.state === "in_progress") return `In work by ${who}`;
  if (card.state === "in_review") return withoutIds(card.next_action || "Waits for a review");
  return "";
}

export function kindLine(card: TaskCard): string {
  const kind = card.role === "research" ? "Research" : "Code";
  return card.assignee ? `${kind} · from ${card.assignee}` : kind;
}

export function sizeLabel(card: TaskCard): "Small" | "Big" | null {
  if (card.size === "small") return "Small";
  return card.size === "big" ? "Big" : null;
}

export function cardBadges(card: TaskCard): string[] {
  const badges: string[] = [];
  if (card.pr) badges.push(`Pull request · ${card.pr.state}`);
  if (card.files) badges.push(card.files === 1 ? "1 file" : `${card.files} files`);
  if (card.state === "blocked") badges.push("Blocked");
  return badges;
}

const oldestFirst = (a: TaskCard, b: TaskCard) => a.updated_at.localeCompare(b.updated_at);

/** The cards of one column: oldest first, but Done newest first and only the last 14 days. */
export function inColumn(cards: TaskCard[], column: Column, now: number): TaskCard[] {
  const found = cards.filter((card) => columnOf(card) === column).sort(oldestFirst);
  if (column !== "done") return found;
  return found.reverse().filter((card) => daysSince(card.updated_at, now) < DONE_DAYS);
}

export type ListFilter = "open" | "your_turn" | "stuck" | "not_started" | "done";

export const LIST_FILTERS: Array<{ id: ListFilter; label: string }> = [
  { id: "open", label: "Open" },
  { id: "your_turn", label: "Your turn" },
  { id: "stuck", label: "Stuck" },
  { id: "not_started", label: "Not started" },
  { id: "done", label: "Done" },
];

export function listed(cards: TaskCard[], filter: ListFilter, now: number): TaskCard[] {
  if (filter === "done") return cards.filter((c) => columnOf(c) === "done").sort(oldestFirst).reverse();
  const open = cards.filter((card) => {
    const column = columnOf(card);
    return column !== null && column !== "done";
  });
  if (filter === "your_turn" || filter === "not_started") {
    return open.filter((card) => columnOf(card) === filter).sort(oldestFirst);
  }
  if (filter === "stuck") return open.filter((card) => isStuck(card, now)).sort(oldestFirst);
  const rank = (card: TaskCard) => {
    if (columnOf(card) === "your_turn") return 0;
    if (isStuck(card, now)) return 1;
    return columnOf(card) === "not_started" ? 2 : 3;
  };
  return open.sort((a, b) => rank(a) - rank(b) || oldestFirst(a, b));
}

/** The line at the top of the Tasks page. */
export function summaryLine(cards: TaskCard[], now: number): string {
  const yours = listed(cards, "your_turn", now);
  const oldest = yours[0];
  if (!oldest) return "Nothing waits for you.";
  const count = yours.length === 1 ? "1 decision waits" : `${yours.length} decisions wait`;
  return `${count} for you; the oldest has waited ${days(daysSince(oldest.updated_at, now))}.`;
}

/** When the problem was filed; its last change when no filing date is there. */
const filedAt = (ticket: TicketSummary) => ticket.created_at || ticket.updated_at;

export function problemDays(ticket: TicketSummary, now: number): number {
  return daysSince(filedAt(ticket), now);
}

/** Newest filed first, so the ages in a list read in order. */
export function problemGroups(tickets: TicketSummary[]) {
  const newest = [...tickets].sort((a, b) => filedAt(b).localeCompare(filedAt(a)));
  return {
    open: newest.filter((t) => ["open", "awaiting_verify"].includes(ticketGroup(t.state))),
    hold: newest.filter((t) => ticketGroup(t.state) === "deferred"),
    closed: newest.filter((t) => ticketGroup(t.state) === "closed"),
  };
}

const PROBLEM_WORDS: Record<TicketSummary["state"], string> = {
  reported: "Reported, not looked at",
  triaged: "Looked at, no owner",
  deferred: "On hold",
  assigned: "Given to",
  fixing: "Being fixed by",
  fixed: "Fixed, waiting for a check",
  verified: "Checked",
  closed: "Closed",
  rejected: "Rejected",
  duplicate: "Already reported",
};

export function problemLine(ticket: TicketSummary): string {
  const words = PROBLEM_WORDS[ticket.state];
  return ticket.state === "assigned" || ticket.state === "fixing" ? `${words} ${ticket.owner || "an agent"}` : words;
}

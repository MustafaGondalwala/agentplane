import type { ThreadSummary } from "../api/types";

export interface MessageSections {
  forYou: ThreadSummary[];
  late: ThreadSummary[];
  orders: ThreadSummary[];
  talk: ThreadSummary[];
  earlier: ThreadSummary[];
}

const WAITING = new Set(["open", "escalated"]);

/** A message waits for the human: a question to them, or one that expired and nobody else moves. */
export function waitsForYou(thread: ThreadSummary): boolean {
  return thread.status === "escalated" || (thread.to_agent === "human" && thread.status === "open");
}

export function isLate(thread: ThreadSummary, now = Date.now()): boolean {
  const deadline = Date.parse(thread.deadline_at ?? "");
  return WAITING.has(thread.status) && !waitsForYou(thread) && deadline < now;
}

/** Who must act on a late message, in one sentence. */
export function whoActs(thread: ThreadSummary): string {
  return `${thread.to_agent} has not answered. ${thread.from_agent} follows it up; you need do nothing.`;
}

function sameDay(value: string | undefined, now: number): boolean {
  const then = new Date(value ?? "");
  return !Number.isNaN(then.getTime()) && then.toDateString() === new Date(now).toDateString();
}

export function splitMessages(threads: readonly ThreadSummary[], now = Date.now()): MessageSections {
  const found: MessageSections = { forYou: [], late: [], orders: [], talk: [], earlier: [] };
  const newest = [...threads].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? ""));
  for (const thread of newest) {
    if (waitsForYou(thread)) found.forYou.push(thread);
    else if (isLate(thread, now)) found.late.push(thread);
    else if (!sameDay(thread.created_at, now)) found.earlier.push(thread);
    else if (thread.kind === "order" && thread.from_agent !== "human") found.orders.push(thread);
    else found.talk.push(thread);
  }
  return found;
}

export function messagesSentence(forYou: number, decisions: number | null): string {
  const first =
    forYou === 0 ? "No message needs you." : `${forYou} ${forYou === 1 ? "message waits" : "messages wait"} for you.`;
  if (!decisions) return first;
  return `${first} ${decisions} ${decisions === 1 ? "decision waits" : "decisions wait"} for you on Home.`;
}

export function statusWord(thread: ThreadSummary): { tone: "info" | "warn" | "neutral"; word: string } {
  if (thread.status === "answered") return { tone: "neutral", word: "Answered" };
  if (thread.status === "closed") return { tone: "neutral", word: "Closed" };
  if (thread.status === "escalated") return { tone: "warn", word: "Not answered" };
  return { tone: "info", word: "Working" };
}

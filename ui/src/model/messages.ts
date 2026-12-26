import type { ControllerRow, ThreadSummary } from "../api/types";

export interface MessageSections {
  forYou: ThreadSummary[];
  late: ThreadSummary[];
  orders: ThreadSummary[];
  talk: ThreadSummary[];
  earlier: ThreadSummary[];
}

const WAITING = new Set(["open", "escalated"]);

/** A message waits for the human: a question to them, an expired question, or a blocked reply on their ask. */
export function waitsForYou(thread: ThreadSummary): boolean {
  if (thread.status === "escalated") return true;
  if (thread.to_agent === "human" && thread.status === "open") return true;
  return (
    thread.from_agent === "human" &&
    thread.status === "open" &&
    thread.last_author === thread.to_agent &&
    thread.last_status === "blocked"
  );
}

function stillWorking(thread: ThreadSummary, now: number): boolean {
  if (!thread.eta_at || thread.eta_late) return false;
  const eta = Date.parse(thread.eta_at);
  return !Number.isNaN(eta) && eta >= now;
}

export function isLate(thread: ThreadSummary, now = Date.now()): boolean {
  const deadline = Date.parse(thread.deadline_at ?? "");
  return WAITING.has(thread.status) && !waitsForYou(thread) && !stillWorking(thread, now) && deadline < now;
}

function agentOf(agents: readonly ControllerRow[] | undefined, id: string): ControllerRow | undefined {
  return agents?.find((row) => row.agent_id === id);
}

function isGone(agents: readonly ControllerRow[] | undefined, id: string): boolean {
  if (!agents) return false;
  const row = agentOf(agents, id);
  return !row || row.hidden === true || row.agent_status === "gone";
}

function masterToday(agents: readonly ControllerRow[] | undefined): string | null {
  const master = agents?.find(
    (row) => row.tier === "master" && row.hidden !== true && row.agent_status !== "gone",
  );
  return master?.agent_id ?? null;
}

/** Who must act on a late message, in one sentence. */
export function whoActs(thread: ThreadSummary, agents?: readonly ControllerRow[]): string {
  const unanswered = `${thread.to_agent} has not answered.`;
  if (thread.from_agent === "human") {
    return `${unanswered} You asked this. Open the message, or ask the master to follow it up.`;
  }
  if (isGone(agents, thread.from_agent)) {
    const master = masterToday(agents);
    if (master) return `${unanswered} ${master} follows it up; you need do nothing.`;
    return `${unanswered} Nobody follows it up.`;
  }
  return `${unanswered} ${thread.from_agent} follows it up; you need do nothing.`;
}

/** Keep the newest list, and add any open or escalated message it left out. */
export function joinThreads(...lists: readonly ThreadSummary[][]): ThreadSummary[] {
  const byId = new Map<string, ThreadSummary>();
  for (const list of lists) {
    for (const thread of list) {
      if (!byId.has(thread.thread_id)) byId.set(thread.thread_id, thread);
    }
  }
  return [...byId.values()];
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
  if (thread.eta_at) return { tone: "info", word: "Working" };
  return { tone: "info", word: "Waiting" };
}

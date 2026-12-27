import type { ControllerRow, TaskCard, TaskState } from "../api/types";
import { ageBetween } from "../format";

export type AgentGroupKey = "working" | "waiting" | "not reachable" | "gone" | "idle" | "old";

export interface AgentEntry {
  row: ControllerRow;
  /** What it holds and since when, in words. */
  line: string;
  open: number;
  /** Tasks of this agent that wait for the human. */
  forYou: number;
  /** Blocked tasks of an agent that cannot be reached: parked, not work it holds. */
  parked: TaskCard[];
}

export interface AgentGroup {
  key: AgentGroupKey;
  title: string;
  about: string;
  /** Shown closed until opened: nothing there needs a look. */
  folded: boolean;
  agents: AgentEntry[];
}

const FOR_YOU: ReadonlySet<TaskState> = new Set(["plan_review", "final_gate"]);
const FINISHED: ReadonlySet<TaskState> = new Set(["done", "cancelled"]);

const STATE_WORDS: Record<TaskState, string> = {
  intake: "not started",
  assigned: "not started",
  planning: "planning",
  plan_review: "plan waits for you",
  in_progress: "in work",
  in_review: "in review",
  final_gate: "result waits for you",
  done: "done",
  blocked: "blocked",
  cancelled: "cancelled",
};

const GROUPS: Array<Omit<AgentGroup, "agents">> = [
  { key: "not reachable", title: "Not reachable", about: "Holds work and was not heard from, for less than a day.", folded: false },
  { key: "gone", title: "Gone", about: "Holds work; its chat ended or was silent for a day.", folded: false },
  { key: "working", title: "Working", about: "Busy, or did something just now.", folded: false },
  { key: "waiting", title: "Waiting", about: "Waits for you, or listens with work of its own.", folded: false },
  { key: "idle", title: "No open work", about: "Nothing to do and nothing to look at.", folded: true },
  { key: "old", title: "Old agents", about: "Not seen for 7 days, with no open work.", folded: true },
];

function entry(row: ControllerRow, tasks: readonly TaskCard[], now: number, tasksKnown: boolean): AgentEntry {
  if (!tasksKnown) return { row, line: "", open: 0, forYou: 0, parked: [] };
  const held = tasks.filter((task) => task.assignee === row.agent_id && !FINISHED.has(task.state));
  const away = row.agent_status === "not reachable" || row.agent_status === "gone";
  const parked = away ? held.filter((task) => task.state === "blocked") : [];
  const open = held.filter((task) => !parked.includes(task));
  const forYou = open.filter((task) => FOR_YOU.has(task.state)).length;
  const first = open[0];
  const more = open.length > 1 ? ` · and ${open.length - 1} more` : "";
  const line = first
    ? `${first.title} · ${STATE_WORDS[first.state]} · ${ageBetween(first.updated_at, now)}${more}`
    : parked.length
      ? "only a parked task"
      : "no open task";
  return { row, line, open: open.length, forYou, parked };
}

/** Work that only waits for the human: a closed chat is fine, so the row sits in Waiting. */
export function waitsOnlyForYou(found: AgentEntry): boolean {
  const status = found.row.agent_status;
  return found.open > 0 && found.forYou === found.open && (status === "not reachable" || status === "gone");
}

/** The warnings worth showing: a closed chat that waits for you, or holds only parked work, is fine. */
export function shownWarnings(found: AgentEntry): ControllerRow["violations"] {
  const quiet = waitsOnlyForYou(found) || (found.open === 0 && found.parked.length > 0);
  return quiet
    ? found.row.violations.filter((item) => item.rule !== "deaf" && item.rule !== "stale")
    : found.row.violations;
}

/** One line for the tasks that wait on an agent nobody can reach. */
export function parkedSentence(groups: readonly AgentGroup[]): string {
  const parked = groups
    .flatMap((group) => group.agents)
    .flatMap((found) => found.parked.map((task) => `${task.title}, held by ${found.row.agent_id}`));
  if (parked.length === 0) return "";
  const what = parked.length === 1 ? "1 task is parked" : `${parked.length} tasks are parked`;
  return `${what}: ${parked.join("; ")}.`;
}

function groupOf(found: AgentEntry, tasksKnown: boolean): AgentGroupKey {
  const status = found.row.agent_status;
  if (found.row.hidden) return "old";
  if (status === "working") return "working";
  if (!tasksKnown) {
    if (status === "not reachable" || status === "gone") return status;
    return "waiting";
  }
  if (found.open === 0) return "idle";
  if (status === "not reachable" || status === "gone") {
    return waitsOnlyForYou(found) ? "waiting" : status;
  }
  return "waiting";
}

export function groupAgents(
  rows: readonly ControllerRow[],
  tasks: readonly TaskCard[],
  now = Date.now(),
  tasksKnown = true,
): AgentGroup[] {
  const entries = rows.map((row) => entry(row, tasks, now, tasksKnown));
  return GROUPS.map((group) => ({
    ...group,
    agents: entries.filter((found) => groupOf(found, tasksKnown) === group.key),
  })).filter((group) => group.agents.length > 0);
}

function agents(count: number): string {
  return count === 1 ? "1 agent" : `${count} agents`;
}

/** The one sentence first: what is happening, and what the reader can do. */
export function agentsSentence(
  groups: readonly AgentGroup[],
  alerts = 0,
): { sentence: string; action: string } {
  const size = (key: AgentGroupKey) => groups.find((group) => group.key === key)?.agents.length ?? 0;
  const working = size("working");
  const stuck = size("not reachable") + size("gone");
  const first = working === 0 ? "No agent is working now." : `${agents(working)} ${working === 1 ? "is" : "are"} working now.`;
  if (stuck === 0) {
    return {
      sentence: `${first} No work is stuck.`,
      action: alerts > 0 ? "Open an agent with a warning." : "Nothing for you to do here.",
    };
  }
  return {
    sentence: `${first} ${agents(stuck)} ${stuck === 1 ? "holds" : "hold"} work and cannot be reached.`,
    action: "Open its chat again, or ask the master to give the work to another agent.",
  };
}

import { useState } from "preact/hooks";
import { loadConcerns, loadTasks, loadTickets } from "../api/client";
import type { Concern, LoadPhase, TaskCard, TicketSummary } from "../api/types";
import { useRead, type ReadResult } from "../api/useRead";
import { PageHeader } from "../components/PageHeader";
import { ProblemList } from "../components/ProblemList";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { TaskBoard } from "../components/TaskBoard";
import { TaskList } from "../components/TaskList";
import { formatTime } from "../format";
import { days, problemDays, problemGroups, summaryLine } from "../model/tasks";
import { useProject } from "../project-context";
import "../styles/tasks.css";

export type TasksTab = "board" | "list" | "problems";

export interface Read<T> {
  phase: LoadPhase;
  data: T | null;
  error: string | null;
  asOf: string | null;
  retry: () => void;
}

/** How many are open, how many have no owner and how old the oldest is; then the worst and what to do. */
function problemSummary(tickets: TicketSummary[] | null, now: number): { sentence: string; hint?: string; open: number } {
  if (!tickets) return { sentence: "These are the problems your agents reported.", open: 0 };
  const open = problemGroups(tickets).open;
  const count = open.length;
  if (count === 0) return { sentence: "No problem is open.", open: 0 };

  const free = open.filter((ticket) => !ticket.owner).length;
  let owners = `${free} ${free === 1 ? "has" : "have"} no owner yet`;
  if (free === 0) owners = count === 1 ? "it has an owner" : "each has an owner";
  else if (free === count) owners = count === 1 ? "it has no owner yet" : "none has an owner yet";
  const oldest = Math.max(...open.map((ticket) => problemDays(ticket, now)));
  const subject = count === 1 ? "It" : "The oldest";
  const age = oldest === 0 ? `${subject} was filed today.` : `${subject} is ${days(oldest)} old.`;
  const sentence = `${count === 1 ? "1 problem is" : `${count} problems are`} open; ${owners}. ${age}`;

  const worst = ["blocker", "major"]
    .map((severity) => open.filter((ticket) => ticket.severity === severity))
    .find((found) => found.length > 0);
  // The list is newest first, so the last one has waited longest.
  const named = worst?.[worst.length - 1];
  let which = "";
  if (worst && named) {
    const blocker = named.severity === "blocker";
    const one = blocker ? "One is a blocker" : "One is major";
    const several = `${worst.length} are ${blocker ? "blockers" : "major"}, among them`;
    which = `${worst.length === 1 ? one : several}: ${named.title.replace(/\.$/, "")}. `;
  }
  return { sentence, hint: `${which}To fix one, tell the master in its chat.`, open: count };
}

export function TasksView({
  projectId,
  tab: first = "board",
  tasks,
  tickets,
  concerns,
  cutFinished = false,
  now = Date.now(),
}: {
  projectId: string;
  tab?: TasksTab;
  tasks: Read<TaskCard[]>;
  tickets: Read<TicketSummary[]>;
  concerns: Read<Concern[]>;
  cutFinished?: boolean;
  now?: number;
}) {
  const [tab, setTab] = useState<TasksTab>(first);
  const problems = tab === "problems";
  const read: Read<unknown> = problems ? tickets : tasks;
  const what = problems ? "problems" : "tasks";
  const about = problems ? problemSummary(tickets.data, now) : null;
  const sentence = about
    ? about.sentence
    : tasks.data
      ? summaryLine(tasks.data, now)
      : "These are the tasks of this project.";
  const hint = about
    ? about.hint
    : tasks.data && cutFinished
      ? "Old finished tasks are left out. Open tasks are all here."
      : undefined;
  // One Retry: on the Problems tab it reads the concerns again too.
  const retry = problems
    ? () => {
        tickets.retry();
        concerns.retry();
      }
    : tasks.retry;

  return (
    <>
      <PageHeader
        title={problems ? "Problems" : "Tasks"}
        sentence={sentence}
        tone={about && about.open > 0 ? "wait" : "calm"}
        {...(hint ? { hint } : {})}
      />
      {problems ? null : (
        <div class="filters">
          {(["board", "list"] as const).map((id) => (
            <button key={id} type="button" class="filter" aria-pressed={tab === id} onClick={() => setTab(id)}>
              {id === "board" ? "Board" : "List"}
            </button>
          ))}
        </div>
      )}
      {read.phase === "loading" && !read.data ? <LoadingState label={`Loading ${what}…`} /> : null}
      {read.phase === "error" ? (
        <ErrorState title={`Could not load ${what}.`} message={read.error} asOf={read.asOf} onRetry={retry} />
      ) : null}
      {problems ? (
        <>
          {tickets.data ? <ProblemList projectId={projectId} tickets={tickets.data} now={now} /> : null}
          <Concerns read={concerns} card={tickets.phase === "ready"} />
        </>
      ) : tasks.data ? (
        tasks.data.length === 0 ? (
          <EmptyState title="No tasks yet. Tell the master your first goal, in its chat." />
        ) : tab === "board" ? (
          <TaskBoard projectId={projectId} cards={tasks.data} now={now} />
        ) : (
          <TaskList projectId={projectId} cards={tasks.data} now={now} />
        )
      ) : null}
    </>
  );
}

/**
 * Concerns agents raised that are not tickets; nothing is shown while there is none. Its own error
 * card shows only when the problems were read, else the card above already says it.
 */
function Concerns({ read, card }: { read: Read<Concern[]>; card: boolean }) {
  if (read.phase === "error" && card) {
    return <ErrorState title="Could not load concerns." message={read.error} asOf={null} onRetry={read.retry} />;
  }
  if (!read.data || read.data.length === 0) return null;
  return (
    <details class="folded">
      <summary>Concerns ({read.data.length})</summary>
      <ul>
        {read.data.map((concern) => (
          <li key={concern.concern_id}>
            {concern.raised_by} · {concern.status} · {formatTime(concern.created_at)}
          </li>
        ))}
      </ul>
    </details>
  );
}

function shown<T>(read: ReadResult<T>): Read<T> {
  return {
    phase: read.phase,
    data: read.data,
    error: read.error,
    asOf: read.asOf ? formatTime(read.asOf) : null,
    retry: read.retry,
  };
}

export function TasksPage({ tab = "board" }: { tab?: TasksTab }) {
  const { id } = useProject();
  const tasks = useRead(`tasks:${id}`, () => loadTasks(id));
  const tickets = useRead(`tickets:${id}`, () => loadTickets(id));
  const concerns = useRead(`concerns:${id}`, () => loadConcerns(id));
  const cards: ReadResult<TaskCard[]> = { ...tasks, data: tasks.data?.tasks ?? null };
  return (
    <TasksView
      key={`${id}:${tab}`}
      projectId={id}
      tab={tab}
      tasks={shown(cards)}
      tickets={shown(tickets)}
      concerns={shown(concerns)}
      cutFinished={Boolean(tasks.data?.truncated)}
    />
  );
}

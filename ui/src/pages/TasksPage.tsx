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
import { problemGroups, summaryLine } from "../model/tasks";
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

function problemSentence(tickets: TicketSummary[] | null): string {
  if (!tickets) return "These are the problems your agents reported.";
  const open = problemGroups(tickets).open.length;
  if (open === 0) return "No problem is open.";
  return open === 1 ? "1 problem is open." : `${open} problems are open.`;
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
  const sentence = problems
    ? problemSentence(tickets.data)
    : tasks.data
      ? summaryLine(tasks.data, now)
      : "These are the tasks of this project.";
  const hint =
    !problems && tasks.data && cutFinished
      ? "Old finished tasks are left out. Open tasks are all here."
      : undefined;

  return (
    <>
      <PageHeader
        title={problems ? "Problems" : "Tasks"}
        sentence={sentence}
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
        <ErrorState title={`Could not load ${what}.`} message={read.error} asOf={read.asOf} onRetry={read.retry} />
      ) : null}
      {problems ? (
        <>
          {tickets.data ? <ProblemList projectId={projectId} tickets={tickets.data} now={now} /> : null}
          <Concerns read={concerns} />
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

/** Concerns agents raised that are not tickets; nothing is shown while there is none. */
function Concerns({ read }: { read: Read<Concern[]> }) {
  if (read.phase === "error") {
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

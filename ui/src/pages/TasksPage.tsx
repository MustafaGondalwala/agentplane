import { useState } from "preact/hooks";
import { loadTasks, loadTickets } from "../api/client";
import type { LoadPhase, TaskCard, TicketSummary } from "../api/types";
import { useRead } from "../api/useRead";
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

export function TasksView({
  projectId,
  tab: first = "board",
  tasks,
  tickets,
  now = Date.now(),
}: {
  projectId: string;
  tab?: TasksTab;
  tasks: Read<TaskCard[]>;
  tickets: Read<TicketSummary[]>;
  now?: number;
}) {
  const [tab, setTab] = useState<TasksTab>(first);
  const open = tickets.data ? problemGroups(tickets.data).open.length : null;
  const tabs: Array<{ id: TasksTab; label: string }> = [
    { id: "board", label: "Board" },
    { id: "list", label: "List" },
    { id: "problems", label: open === null ? "Problems" : `Problems (${open})` },
  ];
  const read: Read<unknown> = tab === "problems" ? tickets : tasks;
  const what = tab === "problems" ? "problems" : "tasks";

  return (
    <>
      <h1 class="page-title">Tasks</h1>
      <div class="tabs">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            class="tab"
            aria-pressed={tab === item.id}
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {read.phase === "loading" && !read.data ? <LoadingState label={`Loading ${what}…`} /> : null}
      {read.phase === "error" ? (
        <ErrorState title={`Could not load ${what}.`} message={read.error} asOf={read.asOf} onRetry={read.retry} />
      ) : null}
      {tab === "problems" ? (
        tickets.data ? (
          <ProblemList projectId={projectId} tickets={tickets.data} now={now} />
        ) : null
      ) : tasks.data ? (
        tasks.data.length === 0 ? (
          <EmptyState title="No tasks yet. Tell the master your first goal, in its chat." />
        ) : (
          <>
            <p class="sentence-first">{summaryLine(tasks.data, now)}</p>
            {tab === "board" ? (
              <TaskBoard projectId={projectId} cards={tasks.data} now={now} />
            ) : (
              <TaskList projectId={projectId} cards={tasks.data} now={now} />
            )}
          </>
        )
      ) : null}
    </>
  );
}

export function TasksPage({ tab = "board" }: { tab?: TasksTab }) {
  const { id } = useProject();
  const tasks = useRead(`tasks:${id}`, () => loadTasks(id));
  const tickets = useRead(`tickets:${id}`, () => loadTickets(id));
  const shown = <T,>(read: typeof tasks | typeof tickets, data: T | null): Read<T> => ({
    phase: read.phase,
    data,
    error: read.error,
    asOf: read.asOf ? formatTime(read.asOf) : null,
    retry: read.retry,
  });
  return (
    <TasksView
      key={`${id}:${tab}`}
      projectId={id}
      tab={tab}
      tasks={shown(tasks, tasks.data)}
      tickets={shown(tickets, tickets.data)}
    />
  );
}

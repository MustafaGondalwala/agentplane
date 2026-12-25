import { useState } from "preact/hooks";
import { loadTasks } from "../api/client";
import type { LoadPhase, TaskCard } from "../api/types";
import { useRead } from "../api/useRead";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { formatTime, projectHref } from "../format";
import { BOARD_COLUMNS, COLUMN_LABEL, columnForCard, type BoardColumnId } from "../model/board";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

function CardBody({ projectId, card }: { projectId: string; card: TaskCard }) {
  return (
    <>
      <a href={projectHref(projectId, "tasks", card.task_id)}>{card.title}</a>
      <p class="muted mono">{card.task_id}</p>
      <p>
        {card.assignee || "Unassigned"} · reviewer {card.reviewer || "—"} · QA {card.qa_agent || "—"}
      </p>
      {card.next_action ? (
        <p>{card.next_action}</p>
      ) : card.state !== "done" && card.state !== "cancelled" ? (
        <p>No next action recorded.</p>
      ) : null}
      {card.state === "blocked" ? (
        <StatusPill tone="warn">Blocked{card.blocked_reason ? `: ${card.blocked_reason}` : ""}</StatusPill>
      ) : null}
      <p class="muted">{formatTime(card.updated_at)}</p>
    </>
  );
}

export function BoardView({
  projectId,
  projectName,
  phase,
  cards,
  error,
  asOf,
  onRetry,
}: {
  projectId: string;
  projectName: string;
  phase: LoadPhase;
  cards: TaskCard[] | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
}) {
  const [asTable, setAsTable] = useState(false);
  const [showCancelled, setShowCancelled] = useState(false);
  const [showAllDone, setShowAllDone] = useState(false);
  const visible = (cards ?? []).filter((card) => showCancelled || card.state !== "cancelled");
  const cancelled = (cards ?? []).filter((card) => card.state === "cancelled");
  const unplaced = visible.filter((card) => columnForCard(card) === null);

  return (
    <>
      <PageHeader
        title="Tasks"
        sentence="These are the tasks of this project, grouped by stage."
        hint="Open a task to read its plan and decide."
      />
      {phase === "loading" && !cards ? <LoadingState label="Loading tasks…" /> : null}
      {phase === "error" ? (
        <ErrorState title="Could not load tasks." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {cards && cards.length === 0 ? (
        <EmptyState title="No tasks yet. Create a goal, then a task linked to it." />
      ) : null}
      {cards && cards.length > 0 && visible.length === 0 ? (
        <EmptyState title="No tasks on the board. Cancelled tasks are hidden.">
          <button type="button" class="btn" onClick={() => setShowCancelled(true)}>
            Show cancelled
          </button>
        </EmptyState>
      ) : null}
      {cards && visible.length > 0 ? (
        <div class="stack">
          <div class="cluster">
            <button
              type="button"
              class="chip"
              aria-pressed={asTable}
              onClick={() => setAsTable((value) => !value)}
            >
              {asTable ? "Show as columns" : "Show as table"}
            </button>
            <button
              type="button"
              class="chip"
              aria-pressed={showCancelled}
              onClick={() => setShowCancelled((value) => !value)}
            >
              Cancelled ({cancelled.length})
            </button>
          </div>
          {asTable ? (
            <div class="table-wrap">
              <table class="data-table">
                <caption>Tasks</caption>
                <thead>
                  <tr>
                    <th scope="col">Title</th>
                    <th scope="col">Stage</th>
                    <th scope="col">Assignee</th>
                    <th scope="col">Reviewer</th>
                    <th scope="col">QA</th>
                    <th scope="col">Next action</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((card) => {
                    const column = columnForCard(card);
                    return (
                      <tr key={card.task_id}>
                        <th scope="row">
                          <a href={projectHref(projectId, "tasks", card.task_id)}>{card.title}</a>
                          {card.state === "blocked" ? (
                            <StatusPill tone="warn">
                              Blocked{card.blocked_reason ? `: ${card.blocked_reason}` : ""}
                            </StatusPill>
                          ) : null}
                        </th>
                        <td data-label="Stage">{column && column !== "cancelled" ? COLUMN_LABEL[column] : card.state}</td>
                        <td data-label="Assignee">{card.assignee || "—"}</td>
                        <td data-label="Reviewer">{card.reviewer || "—"}</td>
                        <td data-label="QA">{card.qa_agent || "—"}</td>
                        <td data-label="Next action">{card.next_action || "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div class="board">
              {BOARD_COLUMNS.map((column: BoardColumnId) => {
                const inColumn = visible.filter((card) => columnForCard(card) === column);
                const ordered =
                  column === "done"
                    ? [...inColumn].sort((a, b) => b.updated_at.localeCompare(a.updated_at))
                    : inColumn;
                const shown =
                  column === "done" && !showAllDone && ordered.length > 10
                    ? ordered.slice(0, 10)
                    : ordered;
                return (
                  <section key={column} class="board-col" aria-labelledby={`col-${column}`}>
                    <h2 id={`col-${column}`}>
                      {COLUMN_LABEL[column]} ({inColumn.length})
                    </h2>
                    {inColumn.length === 0 ? <p class="muted">None</p> : null}
                    {shown.map((card) => (
                      <article key={card.task_id} class="task-card">
                        <CardBody projectId={projectId} card={card} />
                      </article>
                    ))}
                    {column === "done" && ordered.length > 10 ? (
                      <button
                        type="button"
                        class="btn"
                        onClick={() => setShowAllDone((value) => !value)}
                      >
                        {showAllDone ? "Show latest 10" : `Show all (${ordered.length})`}
                      </button>
                    ) : null}
                  </section>
                );
              })}
            </div>
          )}
          {unplaced.length > 0 ? (
            <section aria-labelledby="blocked-unknown">
              <h2 id="blocked-unknown">Blocked, previous stage unknown</h2>
              {unplaced.map((card) => (
                <article key={card.task_id} class="task-card">
                  <CardBody projectId={projectId} card={card} />
                </article>
              ))}
            </section>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

export function BoardPage() {
  const { id, name } = useProject();
  const read = useRead(`tasks:${id}`, () => loadTasks(id));
  return (
    <BoardView
      projectId={id}
      projectName={name}
      phase={read.phase}
      cards={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
    />
  );
}

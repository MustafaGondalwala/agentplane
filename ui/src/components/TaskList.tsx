import { useState } from "preact/hooks";
import type { TaskCard } from "../api/types";
import { projectHref } from "../format";
import {
  ageTone,
  columnOf,
  days,
  daysSince,
  isStuck,
  LIST_FILTERS,
  listed,
  reasonLine,
  turnLine,
  type ListFilter,
} from "../model/tasks";

function stage(card: TaskCard, now: number): string {
  const column = columnOf(card);
  if (column === "your_turn") return "Your turn";
  if (column === "not_started") return "Not started";
  if (column === "done") return "Done";
  if (column === "hold") return "On hold";
  return isStuck(card, now) ? "Stuck" : "Agents working";
}

export function TaskList({ projectId, cards, now }: { projectId: string; cards: TaskCard[]; now: number }) {
  const [filter, setFilter] = useState<ListFilter>("open");
  const rows = listed(cards, filter, now);
  return (
    <>
      <div class="filters">
        {LIST_FILTERS.map((item) => (
          <button
            key={item.id}
            type="button"
            class="filter"
            aria-pressed={filter === item.id}
            onClick={() => setFilter(item.id)}
          >
            {item.label} ({listed(cards, item.id, now).length})
          </button>
        ))}
      </div>
      {rows.length === 0 ? <p class="tasks-note">No tasks here.</p> : null}
      <ul class="plain-list">
        {rows.map((card) => {
          const tone = ageTone(card, now);
          return (
            <li key={card.task_id} class="plain-row">
              <div>
                <p class="plain-card-quiet">{stage(card, now)}</p>
                <a class="plain-card-title" href={projectHref(projectId, "tasks", card.task_id)}>
                  {card.title}
                </a>
                <p class="plain-card-quiet">{reasonLine(card) || turnLine(card, now)}</p>
              </div>
              <p class={tone ? `plain-row-age is-${tone}` : "plain-row-age"}>
                {days(daysSince(card.updated_at, now))}
              </p>
            </li>
          );
        })}
      </ul>
    </>
  );
}

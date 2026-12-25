import type { TaskCard } from "../api/types";
import { projectHref } from "../format";
import {
  ageTone,
  cardBadges,
  inColumn,
  kindLine,
  reasonLine,
  sizeLabel,
  turnLine,
  type Column,
} from "../model/tasks";

const HEADINGS: Array<{ id: Column; title: string; hint: string }> = [
  { id: "not_started", title: "Not started", hint: "no owner yet" },
  { id: "your_turn", title: "Your turn", hint: "oldest first" },
  { id: "working", title: "Agents working", hint: "longest first" },
  { id: "done", title: "Done", hint: "last 14 days, newest first" },
];

export function TaskCardView({ projectId, card, now }: { projectId: string; card: TaskCard; now: number }) {
  const tone = ageTone(card, now);
  const size = sizeLabel(card);
  const reason = reasonLine(card);
  const badges = cardBadges(card);
  return (
    <article class={tone ? `plain-card is-${tone}` : "plain-card"}>
      <a class="plain-card-title" href={projectHref(projectId, "tasks", card.task_id)}>
        {card.title}
      </a>
      {card.for_you ? <p class="plain-card-for-you">{card.for_you}</p> : null}
      <p class="plain-card-turn">{turnLine(card, now)}</p>
      <p class="plain-card-quiet">{kindLine(card)}</p>
      {reason ? <p class="plain-card-quiet">{reason}</p> : null}
      {size || badges.length > 0 ? (
        <p class="plain-card-badges">
          {size ? <span class={`badge badge-${size.toLowerCase()}`}>{size}</span> : null}
          {badges.map((badge) => (
            <span key={badge} class="badge">
              {badge}
            </span>
          ))}
        </p>
      ) : null}
    </article>
  );
}

export function TaskBoard({ projectId, cards, now }: { projectId: string; cards: TaskCard[]; now: number }) {
  const held = inColumn(cards, "hold", now);
  return (
    <>
      <p class="tasks-note">Colour shows age on started work only: amber after 3 days without change, red after 7.</p>
      <div class="turn-board">
        {HEADINGS.map((column) => {
          const shown = inColumn(cards, column.id, now);
          return (
            <section key={column.id} class="turn-col" aria-labelledby={`turn-${column.id}`}>
              <h2 id={`turn-${column.id}`}>
                {column.title} ({shown.length})
              </h2>
              <p class="plain-card-quiet">{column.hint}</p>
              {shown.length === 0 ? <p class="plain-card-quiet">None</p> : null}
              {shown.map((card) => (
                <TaskCardView key={card.task_id} projectId={projectId} card={card} now={now} />
              ))}
            </section>
          );
        })}
      </div>
      <details class="folded">
        <summary>On hold ({held.length})</summary>
        {held.map((card) => (
          <TaskCardView key={card.task_id} projectId={projectId} card={card} now={now} />
        ))}
      </details>
    </>
  );
}

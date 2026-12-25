import type { TicketSummary } from "../api/types";
import { projectHref } from "../format";
import { problemGroups, problemLine } from "../model/tasks";

function Rows({ projectId, tickets, now }: { projectId: string; tickets: TicketSummary[]; now: number }) {
  return (
    <ul class="plain-list">
      {tickets.map((ticket) => (
        <li key={ticket.ticket_id} class="plain-row">
          <div>
            <p class="plain-card-quiet">
              {ticket.short_id || "no short name"} · {ticket.severity}
            </p>
            <a class="plain-card-title" href={projectHref(projectId, "tickets", ticket.ticket_id)}>
              {ticket.title}
            </a>
            <p class="plain-card-quiet">{problemLine(ticket, now)}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function ProblemList({ projectId, tickets, now }: { projectId: string; tickets: TicketSummary[]; now: number }) {
  const groups = problemGroups(tickets);
  return (
    <>
      <h2>Open ({groups.open.length})</h2>
      {groups.open.length === 0 ? <p class="tasks-note">No problems are open.</p> : null}
      <Rows projectId={projectId} tickets={groups.open} now={now} />
      <details class="folded">
        <summary>On hold ({groups.hold.length})</summary>
        <Rows projectId={projectId} tickets={groups.hold} now={now} />
      </details>
      <details class="folded">
        <summary>Closed ({groups.closed.length})</summary>
        <Rows projectId={projectId} tickets={groups.closed} now={now} />
      </details>
    </>
  );
}

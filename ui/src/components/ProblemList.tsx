import type { TicketSummary } from "../api/types";
import { projectHref } from "../format";
import { days, problemDays, problemGroups, problemLine } from "../model/tasks";
import { StatusPill } from "./states";

function Rows({ projectId, tickets, now }: { projectId: string; tickets: TicketSummary[]; now: number }) {
  return (
    <ul class="plain-list">
      {tickets.map((ticket) => {
        const age = problemDays(ticket, now);
        const serious = ticket.severity === "blocker" || ticket.severity === "major";
        return (
          <li key={ticket.ticket_id} class="plain-row">
            <div>
              <p class="cluster">
                <span class="plain-card-quiet">{ticket.short_id || "no short name"}</span>
                <StatusPill tone={serious ? "danger" : "neutral"}>
                  {ticket.severity.charAt(0).toUpperCase() + ticket.severity.slice(1)}
                </StatusPill>
              </p>
              <a class="plain-card-title" href={projectHref(projectId, "tickets", ticket.ticket_id)}>
                {ticket.title}
              </a>
              <p class="plain-card-quiet">{problemLine(ticket)}</p>
            </div>
            <span class="plain-row-age plain-card-quiet">{age === 0 ? "today" : days(age)}</span>
          </li>
        );
      })}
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

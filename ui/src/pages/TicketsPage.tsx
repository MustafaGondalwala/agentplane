import { useState } from "preact/hooks";
import { loadConcerns, loadTicket, loadTickets, ticketAction } from "../api/client";
import type { Concern, LoadPhase, TicketDetail, TicketFilter, TicketState, TicketSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { Dialog } from "../components/Dialog";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { formatTime, projectHref, requestId } from "../format";
import { ticketGroup, ticketStateLabel } from "../model/board";
import { useProject } from "../project-context";

const FILTERS: Array<{ id: TicketFilter; label: string }> = [
  { id: "open", label: "Open" },
  { id: "awaiting_verify", label: "Awaiting verify" },
  { id: "closed", label: "Closed" },
];

function stateTone(state: TicketState): "ok" | "warn" | "danger" | "neutral" {
  if (state === "fixed" || state === "verified") return "warn";
  if (state === "rejected") return "danger";
  if (state === "closed" || state === "duplicate") return "neutral";
  return "ok";
}

export function TicketsView({
  projectId,
  projectName,
  phase,
  tickets,
  error,
  asOf,
  onRetry,
  concernsPhase,
  concerns,
  concernsError,
  onRetryConcerns,
}: {
  projectId: string;
  projectName: string;
  phase: LoadPhase;
  tickets: TicketSummary[] | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  concernsPhase: LoadPhase;
  concerns: Concern[] | null;
  concernsError: string | null;
  onRetryConcerns: () => void;
}) {
  const [filter, setFilter] = useState<TicketFilter>("open");
  const rows = (tickets ?? []).filter((ticket) => ticketGroup(ticket.state) === filter);
  return (
    <>
      <h1 class="page-title">{projectName} · Tickets</h1>
      <div class="filters">
        {FILTERS.map((item) => (
          <button
            key={item.id}
            type="button"
            class="chip"
            aria-pressed={filter === item.id}
            onClick={() => setFilter(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {phase === "loading" && !tickets ? <LoadingState label="Loading tickets…" /> : null}
      {phase === "error" ? (
        <ErrorState title="Could not load tickets." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {tickets && rows.length === 0 ? (
        <EmptyState
          title={
            tickets.length === 0
              ? "No tickets. QA files tickets when a concern is accepted."
              : "No matches for this filter."
          }
        />
      ) : null}
      {rows.length > 0 ? (
        <div class="table-wrap">
          <table class="data-table">
            <caption>Tickets</caption>
            <thead>
              <tr>
                <th scope="col">Id</th>
                <th scope="col">Severity</th>
                <th scope="col">Title</th>
                <th scope="col">Owner</th>
                <th scope="col">State</th>
                <th scope="col">QA</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((ticket) => (
                <tr key={ticket.ticket_id}>
                  <td class="mono">{ticket.ticket_id}</td>
                  <td>{ticket.severity}</td>
                  <th scope="row">
                    <a href={projectHref(projectId, "tickets", ticket.ticket_id)}>{ticket.title}</a>
                  </th>
                  <td>{ticket.owner || "—"}</td>
                  <td>
                    <StatusPill tone={stateTone(ticket.state)}>{ticketStateLabel(ticket.state)}</StatusPill>
                  </td>
                  <td>{ticket.qa_agent || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <section aria-labelledby="concerns-heading">
        <h2 id="concerns-heading">Concerns{concerns ? ` (${concerns.length})` : ""}</h2>
        {concernsPhase === "loading" && !concerns ? <LoadingState label="Loading concerns…" /> : null}
        {concernsPhase === "error" ? (
          <ErrorState title="Could not load concerns." message={concernsError} asOf={null} onRetry={onRetryConcerns} />
        ) : null}
        {concerns && concerns.length === 0 ? <p>No concerns.</p> : null}
        {concerns && concerns.length > 0 ? (
          <ul>
            {concerns.map((concern) => (
              <li key={concern.concern_id}>
                {concern.concern_id} · {concern.raised_by} · {concern.status} · {formatTime(concern.created_at)}
              </li>
            ))}
          </ul>
        ) : null}
      </section>
    </>
  );
}

export function TicketsPage() {
  const { id, name } = useProject();
  const read = useRead(`tickets:${id}`, () => loadTickets(id));
  const concerns = useRead(`concerns:${id}`, () => loadConcerns(id));
  return (
    <TicketsView
      projectId={id}
      projectName={name}
      phase={read.phase}
      tickets={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
      concernsPhase={concerns.phase}
      concerns={concerns.data}
      concernsError={concerns.error}
      onRetryConcerns={concerns.retry}
    />
  );
}

export function TicketView({
  projectId,
  projectName,
  phase,
  detail,
  error,
  asOf,
  onRetry,
  onClose,
  onReject,
  onVerify,
}: {
  projectId: string;
  projectName: string;
  phase: LoadPhase;
  detail: TicketDetail | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  onClose: (note: string, request_id: string) => Promise<void>;
  onReject: (reason: string, request_id: string) => Promise<void>;
  onVerify: (passed: boolean, note: string, request_id: string) => Promise<void>;
}) {
  const ticket = detail?.ticket ?? null;
  const [action, setAction] = useState<"close" | "reject" | "verify" | null>(null);
  const [passed, setPassed] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionId, setActionId] = useState(() => requestId());
  const terminal = ticket?.state === "closed" || ticket?.state === "rejected" || ticket?.state === "duplicate";
  return (
    <>
      <p>
        <a href={projectHref(projectId, "tickets")}>Tickets</a>
      </p>
      <h1 class="page-title">{projectName} · {ticket ? ticket.title : "Ticket"}</h1>
      {phase === "loading" && !detail ? <LoadingState label="Loading ticket…" /> : null}
      {phase === "error" && !detail ? (
        <ErrorState title="Could not load this ticket." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {ticket && detail ? (
        <div class="stack">
          <p>
            {ticket.ticket_id} · {ticket.severity} ·{" "}
            <StatusPill tone={stateTone(ticket.state)}>{ticketStateLabel(ticket.state)}</StatusPill>
            · owner {ticket.owner || "—"} · QA {ticket.qa_agent || "—"}
          </p>
          {ticket.state === "fixed" ? <p>Waiting for {ticket.qa_agent || "QA"} to verify.</p> : null}
          {detail.root_cause ? <p>Root cause: {detail.root_cause}</p> : null}
          {detail.acceptance.length > 0 ? (
            <section>
              <h2>Acceptance</h2>
              <ul>
                {detail.acceptance.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </section>
          ) : null}
          {detail.evidence.length > 0 ? (
            <section>
              <h2>Evidence</h2>
              <ul>
                {detail.evidence.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </section>
          ) : null}
          {detail.changed_files.length > 0 ? (
            <section>
              <h2>Changed files</h2>
              <ul>
                {detail.changed_files.map((item) => (
                  <li key={item} class="mono">
                    {item}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          <section>
            <h2>Timeline</h2>
            {detail.timeline.length === 0 ? <p>No timeline entries.</p> : null}
            <ul>
              {detail.timeline.map((entry) => (
                <li key={`${entry.at}-${entry.summary}`}>
                  {formatTime(entry.at)} · {entry.summary}
                </li>
              ))}
            </ul>
          </section>
          {terminal ? <p>This ticket is {ticket.state}.</p> : null}
          {!terminal ? (
            <div class="cluster">
              {ticket.state === "fixed" || ticket.state === "verified" ? (
                <button type="button" class="btn" onClick={() => { setActionError(null); setAction("close"); }}>
                  Close
                </button>
              ) : null}
              {ticket.state === "fixed" ? (
                <button type="button" class="btn" onClick={() => { setActionError(null); setAction("verify"); }}>
                  Verify
                </button>
              ) : null}
              <button type="button" class="btn btn--danger" onClick={() => { setActionError(null); setAction("reject"); }}>
                Reject
              </button>
            </div>
          ) : null}
          {action ? (
            <Dialog
              title={`${action} ${ticket.ticket_id}`}
              description={
                action === "verify"
                  ? `Record QA verification for ${ticket.title} in ${projectName}.`
                  : `${action === "close" ? "Close" : "Reject"} ${ticket.title} in ${projectName}.`
              }
              confirmLabel={action === "close" ? "Close ticket" : action === "reject" ? "Reject ticket" : "Record verification"}
              tone={action === "reject" ? "danger" : "primary"}
              note="required"
              error={actionError}
              pending={false}
              onCancel={() => setAction(null)}
              onConfirm={(note) => {
                const run =
                  action === "close"
                    ? onClose(note, actionId)
                    : action === "reject"
                      ? onReject(note, actionId)
                      : onVerify(passed, note, actionId);
                void run
                  .then(() => {
                    setAction(null);
                    setActionId(requestId());
                  })
                  .catch((err: unknown) => {
                    setActionError(err instanceof Error ? err.message : "The ticket was not updated.");
                  });
              }}
            >
              {action === "verify" ? (
                <label class="cluster">
                  <input type="checkbox" checked={passed} onChange={(event) => setPassed(event.currentTarget.checked)} />
                  <span>Passed</span>
                </label>
              ) : null}
            </Dialog>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

export function TicketPage({ ticketId }: { ticketId: string }) {
  const { id, name } = useProject();
  const read = useRead(`ticket:${id}:${ticketId}`, () => loadTicket(id, ticketId), (detail) => detail.as_of || null);
  return (
    <TicketView
      projectId={id}
      projectName={name}
      phase={read.phase}
      detail={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
      onClose={async (note, req) => {
        await ticketAction(id, ticketId, "close", { note, request_id: req });
        read.retry();
      }}
      onReject={async (note, req) => {
        await ticketAction(id, ticketId, "reject", { note, request_id: req });
        read.retry();
      }}
      onVerify={async (passed, note, req) => {
        await ticketAction(id, ticketId, "verify", { note, passed, request_id: req });
        read.retry();
      }}
    />
  );
}

import { useState } from "preact/hooks";
import { loadConcerns, loadTicket, loadTickets, ticketAction } from "../api/client";
import type { Concern, LoadPhase, TicketDetail, TicketFilter, TicketState, TicketSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { Dialog } from "../components/Dialog";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { ageBetween, formatTime, projectHref, requestId } from "../format";
import { ticketGroup, ticketStateLabel } from "../model/board";
import { filterTickets, groupTicketsByModule, ticketShortId } from "../model/tickets";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

const FILTERS: Array<{ id: TicketFilter | "all"; label: string }> = [
  { id: "all", label: "All states" },
  { id: "open", label: "Open" },
  { id: "awaiting_verify", label: "Awaiting verify" },
  { id: "deferred", label: "Deferred" },
  { id: "closed", label: "Closed" },
];

/** Viewer used for the Mine filter while mocks are on (human dashboard). */
export const TICKETS_VIEWER_ID = "human";

function stateTone(state: TicketState): "ok" | "warn" | "danger" | "neutral" {
  if (state === "fixed" || state === "verified") return "warn";
  if (state === "rejected") return "danger";
  if (state === "closed" || state === "duplicate" || state === "deferred") return "neutral";
  return "ok";
}

function TicketLinks({
  projectId,
  ticket,
}: {
  projectId: string;
  ticket: TicketSummary;
}) {
  const parts: Array<{ href: string; label: string }> = [];
  if (ticket.task_id) {
    const state = ticket.task_state ? ` (${ticket.task_state})` : "";
    parts.push({ href: projectHref(projectId, "tasks", ticket.task_id), label: `task ${ticket.task_id}${state}` });
  }
  for (const number of ticket.pr_numbers) {
    parts.push({ href: `#pr-${number}`, label: `PR #${number}` });
  }
  for (const kid of ticket.knowledge_ids) {
    parts.push({ href: `#knowledge-${encodeURIComponent(kid)}`, label: kid });
  }
  if (parts.length === 0) return <span>—</span>;
  return (
    <span class="ticket-links">
      {parts.map((part, index) => (
        <span key={part.href}>
          {index > 0 ? " · " : null}
          <a href={part.href}>{part.label}</a>
        </span>
      ))}
    </span>
  );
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
  viewerId = TICKETS_VIEWER_ID,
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
  viewerId?: string;
}) {
  const [filter, setFilter] = useState<TicketFilter | "all">("all");
  const [mine, setMine] = useState(false);
  const [staleOnly, setStaleOnly] = useState(false);
  const now = Date.now();
  const rows = filterTickets(tickets ?? [], {
    group: filter,
    mine,
    stale: staleOnly,
    viewerId,
  });
  const groups = groupTicketsByModule(rows);
  return (
    <>
      <PageHeader
        title="Problems"
        sentence="These are the problems your agents reported."
        hint="Filter them, then open one to read its history."
      />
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
        <button
          type="button"
          class="chip"
          aria-pressed={mine}
          onClick={() => setMine((value) => !value)}
        >
          Mine
        </button>
        <button
          type="button"
          class="chip"
          aria-pressed={staleOnly}
          onClick={() => setStaleOnly((value) => !value)}
        >
          Stale
        </button>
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
      {groups.map((group) => (
        <section key={group.module} class="ticket-module" aria-labelledby={`module-${group.module}`}>
          <h2 id={`module-${group.module}`} class="ticket-module-title">
            Module {group.module}
          </h2>
          {group.states.map((stateGroup) => (
            <div key={`${group.module}-${stateGroup.state}`} class="ticket-state-block">
              <h3 class="ticket-state-title">
                <StatusPill tone={stateTone(stateGroup.state)}>
                  {ticketStateLabel(stateGroup.state)}
                </StatusPill>
              </h3>
              <div class="table-wrap">
                <table class="data-table">
                  <caption>
                    {group.module} · {ticketStateLabel(stateGroup.state)}
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Id</th>
                      <th scope="col">Severity</th>
                      <th scope="col">Title</th>
                      <th scope="col">Age</th>
                      <th scope="col">Owner</th>
                      <th scope="col">ETA</th>
                      <th scope="col">Links</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stateGroup.tickets.map((ticket) => (
                      <tr key={ticket.ticket_id}>
                        <td data-label="Id" class="mono">
                          {ticketShortId(ticket)}
                          {ticket.stale ? (
                            <>
                              {" "}
                              <StatusPill tone="warn">stale</StatusPill>
                            </>
                          ) : null}
                        </td>
                        <td data-label="Severity">{ticket.severity}</td>
                        <th scope="row">
                          <a href={projectHref(projectId, "tickets", ticket.ticket_id)}>{ticket.title}</a>
                        </th>
                        <td data-label="Age">{ageBetween(ticket.updated_at, now)}</td>
                        <td data-label="Owner">{ticket.owner || "—"}</td>
                        <td data-label="ETA">{ticket.eta_at ? formatTime(ticket.eta_at) : "—"}</td>
                        <td data-label="Links">
                          <TicketLinks projectId={projectId} ticket={ticket} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </section>
      ))}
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
        <a href={projectHref(projectId, "tickets")}>Problems</a>
      </p>
      <PageHeader
        title={ticket ? ticket.title : "Problem"}
        sentence="This is one problem an agent reported, with its history."
      />
      {phase === "loading" && !detail ? <LoadingState label="Loading ticket…" /> : null}
      {phase === "error" && !detail ? (
        <ErrorState title="Could not load this ticket." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {ticket && detail ? (
        <div class="stack">
          <p>
            {ticket.short_id ? `${ticket.short_id} · ` : ""}
            {ticket.ticket_id} · {ticket.severity} ·{" "}
            <StatusPill tone={stateTone(ticket.state)}>{ticketStateLabel(ticket.state)}</StatusPill>{" "}
            · owner {ticket.owner || "—"} · QA {ticket.qa_agent || "—"}
          </p>
          {ticket.task_id ? (
            <p>
              Task{" "}
              <a href={projectHref(projectId, "tasks", ticket.task_id)}>{ticket.task_id}</a>
              {ticket.task_state ? ` · ${ticket.task_state}` : ""}
            </p>
          ) : null}
          {ticket.state === "fixed" ? <p>Waiting for {ticket.qa_agent || "QA"} to verify.</p> : null}
          {ticket.state === "deferred" ? (
            <p>
              Deferred. Reason: {detail.timeline[detail.timeline.length - 1]?.summary ?? "none recorded"}. It sends no reminders and waits for triage.
            </p>
          ) : null}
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
              {ticket.state === "verified" ? (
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
              title={`${action === "close" ? "Close" : action === "reject" ? "Reject" : "Verify"} ${ticketShortId(ticket)}`}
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

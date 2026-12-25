import { useState } from "preact/hooks";
import { loadTicket, ticketAction } from "../api/client";
import type { LoadPhase, TicketDetail, TicketState } from "../api/types";
import { useRead } from "../api/useRead";
import { Dialog } from "../components/Dialog";
import { ErrorState, LoadingState, StatusPill } from "../components/states";
import { formatTime, projectHref, requestId } from "../format";
import { ticketStateLabel } from "../model/board";
import { ticketShortId } from "../model/tickets";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

function stateTone(state: TicketState): "ok" | "warn" | "danger" | "neutral" {
  if (state === "fixed" || state === "verified") return "warn";
  if (state === "rejected") return "danger";
  if (state === "closed" || state === "duplicate" || state === "deferred") return "neutral";
  return "ok";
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

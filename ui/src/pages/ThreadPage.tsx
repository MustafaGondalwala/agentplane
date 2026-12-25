import { useState } from "preact/hooks";
import { closeThread, extendThread, loadThread, replyToThread } from "../api/client";
import type { LoadPhase, ReplyStatus, ThreadDetail, ThreadSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { Dialog } from "../components/Dialog";
import { ErrorState, LoadingState } from "../components/states";
import { formatTime, projectHref, requestId } from "../format";
import { waitsForYou } from "../model/messages";
import { useProject } from "../project-context";
import "../styles/messages.css";

const REPLIES: ReplyStatus[] = ["working", "blocked", "done", "answered", "declined"];
const ANSWERS: ReplyStatus[] = ["answered", "done", "declined"];

function etaLabel(thread: ThreadSummary): string {
  if (thread.eta_late) return `▲ ETA passed ${formatTime(thread.eta_at)}`;
  if (thread.eta_at) return `ETA ${formatTime(thread.eta_at)}`;
  return "No ETA";
}

export function ThreadView({
  projectId,
  projectName,
  phase,
  detail,
  error,
  asOf,
  onRetry,
  onReply,
  onClose,
  onExtend,
}: {
  projectId: string;
  projectName: string;
  phase: LoadPhase;
  detail: ThreadDetail | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  onReply: (input: {
    status: ReplyStatus;
    body: string;
    eta_minutes: number | null;
    choice?: string;
    request_id: string;
  }) => Promise<void>;
  onClose: (note: string, request_id: string) => Promise<void>;
  onExtend: (note: string, request_id: string) => Promise<void>;
}) {
  const thread = detail?.thread ?? null;
  // The daemon takes replies from the two parties, and the human's answer to an expired question.
  // Anyone else moderates with close and extend.
  const expired = thread !== null && thread.status === "escalated";
  const yours = thread !== null && waitsForYou(thread);
  // The human's own expired question gets no answer from them, only close or extend.
  const canReply = yours && thread.from_agent !== "human";
  const [status, setStatus] = useState<ReplyStatus>("answered");
  const [body, setBody] = useState("");
  const [eta, setEta] = useState("");
  const [choice, setChoice] = useState("");
  const [replyError, setReplyError] = useState<string | null>(null);
  const [replyId, setReplyId] = useState(() => requestId());
  const [closing, setClosing] = useState(false);
  const [closeError, setCloseError] = useState<string | null>(null);
  const [closeId, setCloseId] = useState(() => requestId());
  const [extending, setExtending] = useState(false);
  const [extendError, setExtendError] = useState<string | null>(null);

  return (
    <>
      <p>
        <a href={projectHref(projectId, "messages")}>Messages</a>
      </p>
      <h1 class="page-title">{thread ? thread.subject : "Message"}</h1>
      {phase === "loading" && !detail ? <LoadingState label="Loading thread…" /> : null}
      {phase === "error" && !detail ? (
        <ErrorState title="Could not load this thread." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {thread ? (
        <div class="stack">
          <p>
            {thread.kind} · {thread.from_agent} → {thread.to_agent} · {thread.status} · {etaLabel(thread)}
          </p>
          <ol>
            {(detail?.messages ?? []).map((message) => (
              <li key={message.msg_id}>
                <strong>{message.author}</strong> {formatTime(message.created_at)} · {message.role}
                {message.status_line ? ` · ${message.status_line}` : ""}
                {message.eta_at ? ` · ETA ${formatTime(message.eta_at)}` : ""}
                {message.choice ? ` · chose ${message.choice}` : ""}
                <p>{message.body}</p>
              </li>
            ))}
          </ol>
          {detail && detail.options.length > 0 ? <p>Options offered: {detail.options.join(", ")}</p> : null}
          {yours ? (
            <form
              class="stack"
              onSubmit={(event) => {
                event.preventDefault();
                if (status === "working" && eta.trim().length === 0) {
                  setReplyError("ETA is required while status is working.");
                  return;
                }
                if (body.trim().length === 0) {
                  setReplyError("Write a reply. The text is kept.");
                  return;
                }
                const minutes = eta.trim().length === 0 ? null : Number(eta);
                if (minutes !== null && !Number.isFinite(minutes)) {
                  setReplyError("ETA minutes must be a number.");
                  return;
                }
                setReplyError(null);
                void onReply({
                  status,
                  body: body.trim(),
                  eta_minutes: minutes,
                  ...(choice ? { choice } : {}),
                  request_id: replyId,
                })
                  .then(() => {
                    setChoice("");
                    setBody("");
                    setEta("");
                    setReplyId(requestId());
                  })
                  .catch((err: unknown) => {
                    setReplyError(err instanceof Error ? err.message : "Could not send the reply.");
                  });
              }}
            >
              {canReply ? (
                <>
                <h2>Reply as human</h2>
                {expired ? <p>This {thread.kind} expired. Your answer goes to {thread.from_agent}.</p> : null}
                <label class="field">
                  <span>Status</span>
                  <select
                    value={status}
                    onChange={(event) => setStatus(event.currentTarget.value as ReplyStatus)}
                  >
                    {(expired ? ANSWERS : REPLIES).map((item) => (
                      <option key={item} value={item}>
                        {item}
                      </option>
                    ))}
                  </select>
                </label>
                {detail && detail.options.length > 0 ? (
                  <label class="field">
                    <span>Choice (optional)</span>
                    <select name="choice" value={choice} onChange={(event) => setChoice(event.currentTarget.value)}>
                      <option value="">No choice</option>
                      {detail.options.map((option) => (
                        <option key={option} value={option}>
                          {option}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : null}
                <label class="field">
                  <span>Reply</span>
                  <textarea value={body} rows={3} onInput={(event) => setBody(event.currentTarget.value)} />
                </label>
                <label class="field">
                  <span>{status === "working" ? "ETA minutes (required)" : "ETA minutes (optional)"}</span>
                  <input inputMode="numeric" value={eta} onInput={(event) => setEta(event.currentTarget.value)} />
                </label>
                {replyError ? <p class="field-error">{replyError}</p> : null}
                <button type="submit" class="btn btn--primary">
                  Send reply
                </button>
                </>
              ) : (
                <p>Your question expired without an answer. Extend it or close it.</p>
              )}
              <div class="cluster">
                <button type="button" class="btn" onClick={() => setClosing(true)}>
                  Close thread
                </button>
                <button
                  type="button"
                  class="btn"
                  onClick={() => {
                    setExtendError(null);
                    setExtending(true);
                  }}
                >
                  Extend thread
                </button>
              </div>
            </form>
          ) : (
            <p class="muted">Read only: this message does not wait for you.</p>
          )}
          {closing ? (
            <Dialog
              title={`Close ${thread.thread_id}`}
              description={`Close this ${thread.kind} in ${projectName}. A closing note is required.`}
              confirmLabel="Close thread"
              tone="danger"
              note="required"
              error={closeError}
              pending={false}
              onCancel={() => setClosing(false)}
              onConfirm={(note) => {
                void onClose(note, closeId)
                  .then(() => setClosing(false))
                  .catch((err: unknown) => {
                    setCloseError(err instanceof Error ? err.message : "Could not close the thread.");
                  });
              }}
            />
          ) : null}
          {extending ? (
            <Dialog
              title={`Extend ${thread.thread_id}`}
              description={`Extend this ${thread.kind} in ${projectName}.`}
              confirmLabel="Extend thread"
              tone="primary"
              note="optional"
              error={extendError}
              pending={false}
              onCancel={() => setExtending(false)}
              onConfirm={(note) => {
                void onExtend(note, requestId())
                  .then(() => setExtending(false))
                  .catch((err: unknown) => {
                    setExtendError(err instanceof Error ? err.message : "Could not extend the thread.");
                  });
              }}
            />
          ) : null}
        </div>
      ) : null}
    </>
  );
}

export function ThreadPage({ threadId }: { threadId: string }) {
  const { id, name } = useProject();
  const read = useRead(`thread:${id}:${threadId}`, () => loadThread(id, threadId), (detail) => detail.as_of || null);
  return (
    <ThreadView
      projectId={id}
      projectName={name}
      phase={read.phase}
      detail={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
      onReply={async (input) => {
        await replyToThread(id, threadId, input);
        read.retry();
      }}
      onClose={async (note, req) => {
        await closeThread(id, threadId, note, req);
        read.retry();
      }}
      onExtend={async (note, req) => {
        await extendThread(id, threadId, note, req);
        read.retry();
      }}
    />
  );
}

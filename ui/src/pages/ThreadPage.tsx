import { useState } from "preact/hooks";
import { closeThread, extendThread, loadThread, replyToThread } from "../api/client";
import type { LoadPhase, ReplyStatus, ThreadDetail, ThreadSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { PageHeader } from "../components/PageHeader";
import { ErrorState, LoadingState } from "../components/states";
import { formatTime, projectHref, requestId } from "../format";
import { waitsForYou } from "../model/messages";
import { useProject } from "../project-context";
import "../styles/messages.css";

const REPLIES: ReplyStatus[] = ["working", "blocked", "done", "answered", "declined"];
const ANSWERS: ReplyStatus[] = ["answered", "done", "declined"];

function withLastAuthor(detail: ThreadDetail): ThreadSummary {
  const last = detail.messages.at(-1);
  if (!last) return detail.thread;
  return { ...detail.thread, last_author: last.author, last_status: last.status_line };
}

export function ThreadView({
  projectId,
  phase,
  detail,
  error,
  asOf,
  onRetry,
  onReply,
  onClose,
  onAskAgain,
}: {
  projectId: string;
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
  onClose?: () => Promise<void>;
  onAskAgain?: () => Promise<void>;
}) {
  const thread = detail ? withLastAuthor(detail) : null;
  const expired = thread !== null && thread.status === "escalated";
  const ownExpired = thread !== null && thread.from_agent === "human" && expired;
  const yours = thread !== null && waitsForYou(thread);
  const canReply = yours && !ownExpired;
  const [status, setStatus] = useState<ReplyStatus>("answered");
  const [body, setBody] = useState("");
  const [eta, setEta] = useState("");
  const [choice, setChoice] = useState("");
  const [replyError, setReplyError] = useState<string | null>(null);
  const [replyId, setReplyId] = useState(() => requestId());
  const sentence = !thread
    ? "This is one message, oldest first."
    : ownExpired
      ? "Your question expired. Close it or ask again."
      : canReply
        ? "This message waits for you. Read it, then answer."
        : "Read only: this message does not wait for you.";

  return (
    <>
      <p>
        <a href={projectHref(projectId, "messages")}>Messages</a>
      </p>
      <PageHeader title={thread ? thread.subject : "Message"} sentence={sentence} />
      {phase === "loading" && !detail ? <LoadingState label="Loading message…" /> : null}
      {phase === "error" && !detail ? (
        <ErrorState title="Could not load this message." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {thread ? (
        <div class="stack">
          <p class="muted">
            {thread.from_agent} to {thread.to_agent}
            {thread.status === "answered" ? " · Answered" : thread.status === "closed" ? " · Closed" : ""}
          </p>
          <ol>
            {(detail?.messages ?? []).map((message) => (
              <li key={message.msg_id}>
                <strong>{message.author}</strong> {formatTime(message.created_at)}
                {message.status_line ? ` · ${message.status_line}` : ""}
                {message.choice ? ` · chose ${message.choice}` : ""}
                <p>{message.body}</p>
              </li>
            ))}
          </ol>
          {detail && detail.options.length > 0 ? <p>Options offered: {detail.options.join(", ")}</p> : null}
          {canReply ? (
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
              <h2>Your answer</h2>
              {expired ? <p>This question expired. Your answer goes to {thread.from_agent}.</p> : null}
              <label class="field">
                <span>Status</span>
                <select value={status} onChange={(event) => setStatus(event.currentTarget.value as ReplyStatus)}>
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
            </form>
          ) : ownExpired ? (
            <div class="stack">
              <p>Your question expired without an answer.</p>
              {replyError ? <p class="field-error">{replyError}</p> : null}
              <button
                type="button"
                class="btn btn--primary"
                onClick={() => {
                  setReplyError(null);
                  void onClose?.().catch((err: unknown) => {
                    setReplyError(err instanceof Error ? err.message : "Could not close the question.");
                  });
                }}
              >
                Close
              </button>
              <button
                type="button"
                class="btn"
                onClick={() => {
                  setReplyError(null);
                  void onAskAgain?.().catch((err: unknown) => {
                    setReplyError(err instanceof Error ? err.message : "Could not ask again.");
                  });
                }}
              >
                Ask again
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

export function ThreadPage({ threadId }: { threadId: string }) {
  const { id } = useProject();
  const read = useRead(`thread:${id}:${threadId}`, () => loadThread(id, threadId), (detail) => detail.as_of || null);
  return (
    <ThreadView
      projectId={id}
      phase={read.phase}
      detail={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
      onReply={async (input) => {
        await replyToThread(id, threadId, input);
        read.retry();
      }}
      onClose={async () => {
        await closeThread(id, threadId, "Closed from Messages.", requestId());
        read.retry();
      }}
      onAskAgain={async () => {
        await extendThread(id, threadId, "Asked again from Messages.", requestId());
        read.retry();
      }}
    />
  );
}

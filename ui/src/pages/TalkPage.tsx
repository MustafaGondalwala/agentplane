import { useState } from "preact/hooks";
import {
  closeThread,
  extendThread,
  loadAgents,
  loadThread,
  loadThreads,
  replyToThread,
  sendAsk,
} from "../api/client";
import type {
  AgentListItem,
  LoadPhase,
  ReplyStatus,
  ThreadDetail,
  ThreadStatus,
  ThreadSummary,
} from "../api/types";
import { useRead } from "../api/useRead";
import { Dialog } from "../components/Dialog";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { formatTime, projectHref, requestId } from "../format";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

const FILTERS: Array<{ id: ThreadStatus; label: string }> = [
  { id: "open", label: "Open" },
  { id: "answered", label: "Answered" },
  { id: "escalated", label: "Escalated" },
  { id: "closed", label: "Closed" },
];

const REPLIES: ReplyStatus[] = ["working", "blocked", "done", "answered", "declined"];
const ANSWERS: ReplyStatus[] = ["answered", "done", "declined"];

function roundLabel(thread: ThreadSummary): string {
  return `Round ${thread.round} of ${thread.max_rounds || "—"}`;
}

function etaLabel(thread: ThreadSummary): string {
  if (thread.eta_late) return `▲ ETA passed ${formatTime(thread.eta_at)}`;
  if (thread.eta_at) return `ETA ${formatTime(thread.eta_at)}`;
  return "No ETA";
}

export function TalkView({
  projectId,
  projectName,
  phase,
  threads,
  error,
  asOf,
  onRetry,
  filter,
  onFilter,
  agents,
  agentsError,
  onSend,
}: {
  projectId: string;
  projectName: string;
  phase: LoadPhase;
  threads: ThreadSummary[] | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  filter: ThreadStatus;
  onFilter: (status: ThreadStatus) => void;
  agents: AgentListItem[] | null;
  agentsError: string | null;
  onSend: (input: { to: string; text: string; order: boolean; options: string[]; request_id: string }) => Promise<void>;
}) {
  const [to, setTo] = useState("");
  const [text, setText] = useState("");
  const [options, setOptions] = useState("");
  const [order, setOrder] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [request, setRequest] = useState(() => requestId());

  return (
    <>
      <PageHeader
        title="Messages"
        sentence="This is what your agents asked and told each other."
        hint="Open a message to read it or reply."
      />
      <div class="filters">
        {FILTERS.map((item) => (
          <button
            key={item.id}
            type="button"
            class="chip"
            aria-pressed={filter === item.id}
            onClick={() => onFilter(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>
      {phase === "loading" && !threads ? <LoadingState label="Loading threads…" /> : null}
      {phase === "error" ? (
        <ErrorState title="Could not load threads." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {threads && threads.length === 0 ? (
        <EmptyState
          title={
            filter === "open"
              ? "No threads yet. Start one with New ask."
              : `No ${filter} threads.`
          }
        />
      ) : null}
      {threads && threads.length > 0 ? (
        <div class="table-wrap">
          <table class="data-table">
            <caption>Asks and orders</caption>
            <thead>
              <tr>
                <th scope="col">Kind</th>
                <th scope="col">From</th>
                <th scope="col">To</th>
                <th scope="col">Subject</th>
                <th scope="col">Status</th>
                <th scope="col">ETA</th>
                <th scope="col">Round</th>
              </tr>
            </thead>
            <tbody>
              {threads.map((thread) => (
                <tr key={thread.thread_id}>
                  <td data-label="Kind">{thread.kind}</td>
                  <td data-label="From">{thread.from_agent}</td>
                  <td data-label="To">{thread.to_agent}</td>
                  <th scope="row">
                    <a href={projectHref(projectId, "talk", thread.thread_id)}>{thread.subject}</a>
                  </th>
                  <td data-label="Status">
                    <StatusPill tone={thread.status === "escalated" ? "warn" : "neutral"}>{thread.status}</StatusPill>
                  </td>
                  <td data-label="ETA">{etaLabel(thread)}</td>
                  <td data-label="Round">{roundLabel(thread)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <form
        class="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (!to || text.trim().length === 0) {
            setSendError("Choose an agent and write the question. The text is kept.");
            return;
          }
          setSendError(null);
          void onSend({
            to,
            text: text.trim(),
            order,
            options: options.split(",").map((item) => item.trim()).filter(Boolean),
            request_id: request,
          })
            .then(() => {
              setText("");
              setOptions("");
              setOrder(false);
              setRequest(requestId());
            })
            .catch((err: unknown) => {
              setSendError(err instanceof Error ? err.message : "Could not send. The thread was not created.");
            });
        }}
      >
        <h2>New ask</h2>
        <label class="field">
          <span>To</span>
          <select value={to} onChange={(event) => setTo(event.currentTarget.value)}>
            <option value="">Choose an agent</option>
            {(agents ?? []).map((agent) => (
              <option key={agent.agent_id} value={agent.agent_id}>
                {agent.agent_id}
              </option>
            ))}
          </select>
        </label>
        {agentsError ? <p class="field-error">Could not load agents for this project. {agentsError}</p> : null}
        <label class="field">
          <span>Question</span>
          <textarea value={text} rows={3} onInput={(event) => setText(event.currentTarget.value)} />
        </label>
        <label class="field">
          <span>Options, comma separated (optional)</span>
          <input value={options} onInput={(event) => setOptions(event.currentTarget.value)} />
        </label>
        <label class="cluster">
          <input
            type="checkbox"
            checked={order}
            onChange={(event) => setOrder(event.currentTarget.checked)}
          />
          <span>Send as order. Orders are accepted only from a human or the master.</span>
        </label>
        {sendError ? <p class="field-error">{sendError} Your text is kept.</p> : null}
        <button type="submit" class="btn btn--primary" disabled={!agents || agents.length === 0}>
          Send
        </button>
      </form>
    </>
  );
}

export function TalkPage() {
  const { id, name } = useProject();
  const [filter, setFilter] = useState<ThreadStatus>("open");
  const read = useRead(`threads:${id}:${filter}`, () => loadThreads(id, filter));
  const agents = useRead(`agents:${id}`, () => loadAgents(id));
  return (
    <TalkView
      projectId={id}
      projectName={name}
      phase={read.phase}
      threads={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
      filter={filter}
      onFilter={setFilter}
      agents={agents.data}
      agentsError={agents.error}
      onSend={async (input) => {
        await sendAsk(id, input);
        read.retry();
      }}
    />
  );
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
  const canReply =
    thread !== null &&
    (expired ? thread.from_agent !== "human" : thread.from_agent === "human" || thread.to_agent === "human");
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
        <a href={projectHref(projectId, "talk")}>Messages</a>
      </p>
      <PageHeader
        title={thread ? thread.subject : "Message"}
        sentence="This is one conversation between agents, oldest first."
      />
      {phase === "loading" && !detail ? <LoadingState label="Loading thread…" /> : null}
      {phase === "error" && !detail ? (
        <ErrorState title="Could not load this thread." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {thread ? (
        <div class="stack">
          <p>
            {thread.kind} {thread.thread_id} · {thread.from_agent} → {thread.to_agent} · {thread.status} ·{" "}
            {etaLabel(thread)} · {roundLabel(thread)}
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
          {thread.status !== "closed" ? (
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
                <p>
                  This {thread.kind} is between {thread.from_agent} and {thread.to_agent}. You can close or extend
                  it, not reply.
                </p>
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
            <p>This thread is closed.</p>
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

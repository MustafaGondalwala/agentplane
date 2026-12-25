import { loadHome, loadThreads } from "../api/client";
import type { LoadPhase, ThreadSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { formatTime, projectHref } from "../format";
import { isLate, messagesSentence, splitMessages, whoActs } from "../model/messages";
import { useProject } from "../project-context";
import "../styles/messages.css";

function Rows({ projectId, threads }: { projectId: string; threads: ThreadSummary[] }) {
  return (
    <ul class="messages-list">
      {threads.map((thread) => (
        <li key={thread.thread_id}>
          <a href={projectHref(projectId, "messages", thread.thread_id)}>{thread.subject}</a>
          <span class="muted">
            {formatTime(thread.created_at)} · {thread.from_agent} to {thread.to_agent}
          </span>
          <StatusPill tone={thread.status === "escalated" ? "warn" : "neutral"}>{thread.status}</StatusPill>
          {isLate(thread) ? (
            <span class="messages-late">
              ▲ Not answered since {formatTime(thread.deadline_at)}. {whoActs(thread)}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** Read only: nothing here sends or closes a message. */
export function MessagesView({
  projectId,
  phase,
  threads,
  decisions,
  error,
  onRetry,
}: {
  projectId: string;
  phase: LoadPhase;
  threads: ThreadSummary[] | null;
  decisions: number | null;
  error: string | null;
  onRetry: () => void;
}) {
  const sections = splitMessages(threads ?? []);
  const open = [
    { title: "Waiting for you", rows: sections.forYou },
    { title: "Not answered", rows: sections.late },
    { title: "From the master, today", rows: sections.orders },
  ];
  const folded = [
    { title: "Between agents today: reviews, questions and answers", rows: sections.talk },
    { title: "Earlier days", rows: sections.earlier },
  ];
  return (
    <>
      <h1 class="page-title">Messages</h1>
      {phase === "loading" && !threads ? <LoadingState label="Loading messages…" /> : null}
      {phase === "error" ? <ErrorState title="Could not load the messages." message={error} onRetry={onRetry} /> : null}
      {threads && threads.length === 0 ? <EmptyState title="No agent has sent a message in this project yet." /> : null}
      {threads && threads.length > 0 ? (
        <>
          <p class="messages-sentence">{messagesSentence(sections.forYou.length, decisions)}</p>
          <p class="muted">
            Read only: what the master asked agents to do for you today, newest first. Talk between agents is folded.
          </p>
          {open
            .filter((section) => section.rows.length > 0)
            .map((section) => (
              <section class="messages-card" key={section.title}>
                <h2>{section.title}</h2>
                <Rows projectId={projectId} threads={section.rows} />
              </section>
            ))}
          {folded
            .filter((section) => section.rows.length > 0)
            .map((section) => (
              <details class="messages-card" key={section.title}>
                <summary>
                  {section.title} ({section.rows.length})
                </summary>
                <Rows projectId={projectId} threads={section.rows} />
              </details>
            ))}
        </>
      ) : null}
    </>
  );
}

export function MessagesPage() {
  const { id } = useProject();
  const read = useRead(`messages:${id}`, () => loadThreads(id, "all"));
  const home = useRead(`messages-home:${id}`, () => loadHome());
  const decisions =
    home.data?.attention?.filter((item) => item.project === id && item.kind === "gate").length ?? null;
  return (
    <MessagesView
      projectId={id}
      phase={read.phase}
      threads={read.data}
      decisions={decisions}
      error={read.error}
      onRetry={read.retry}
    />
  );
}

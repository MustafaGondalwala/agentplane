import { loadController, loadHome, loadThreads } from "../api/client";
import type { ControllerRow, LoadPhase, ThreadSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { waitingItems } from "../components/HomeRows";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { formatTime, projectHref } from "../format";
import { joinThreads, messagesSentence, splitMessages, statusWord, whoActs } from "../model/messages";
import { useProject } from "../project-context";
import "../styles/messages.css";

const HINT =
  "Read only: what the master asked agents to do for you today, newest first. Talk between agents is folded.";

function Rows({ projectId, threads }: { projectId: string; threads: ThreadSummary[] }) {
  return (
    <ul class="messages-list">
      {threads.map((thread) => {
        const pill = statusWord(thread);
        return (
          <li key={thread.thread_id}>
            <a href={projectHref(projectId, "messages", thread.thread_id)}>{thread.subject}</a>
            <span class="messages-meta">
              {formatTime(thread.created_at)} · {thread.from_agent} to {thread.to_agent}
            </span>
            <StatusPill tone={pill.tone}>{pill.word}</StatusPill>
          </li>
        );
      })}
    </ul>
  );
}

function LateBanner({
  projectId,
  thread,
  agents,
}: {
  projectId: string;
  thread: ThreadSummary;
  agents?: readonly ControllerRow[];
}) {
  return (
    <div class="banner banner--warn messages-late">
      <p>
        <strong>Not answered since {formatTime(thread.deadline_at)}</strong>
      </p>
      <p>
        {thread.from_agent} wrote to {thread.to_agent}:{" "}
        <a href={projectHref(projectId, "messages", thread.thread_id)}>{thread.subject}</a>.{" "}
        {agents ? whoActs(thread, agents) : whoActs(thread)}
      </p>
    </div>
  );
}

function LateWarnings({
  projectId,
  threads,
  agents,
}: {
  projectId: string;
  threads: ThreadSummary[];
  agents?: readonly ControllerRow[];
}) {
  if (threads.length === 0) return null;
  if (threads.length <= 3) {
    return (
      <>
        {threads.map((thread) => (
          <LateBanner
            key={thread.thread_id}
            projectId={projectId}
            thread={thread}
            {...(agents ? { agents } : {})}
          />
        ))}
      </>
    );
  }
  return (
    <>
      <div class="banner banner--warn messages-late">
        <p>
          <strong>{threads.length} messages are not answered</strong>
        </p>
      </div>
      <details class="messages-card">
        <summary>The late messages ({threads.length})</summary>
        {threads.map((thread) => (
          <LateBanner
            key={thread.thread_id}
            projectId={projectId}
            thread={thread}
            {...(agents ? { agents } : {})}
          />
        ))}
      </details>
    </>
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
  agents,
}: {
  projectId: string;
  phase: LoadPhase;
  threads: ThreadSummary[] | null;
  decisions: number | null;
  error: string | null;
  onRetry: () => void;
  agents?: readonly ControllerRow[];
}) {
  const sections = splitMessages(threads ?? []);
  const sentence = !threads
    ? phase === "error"
      ? "The messages could not be loaded."
      : "Loading messages…"
    : threads.length > 0
      ? messagesSentence(sections.forYou.length, decisions)
      : messagesSentence(0, decisions);
  const open = [
    { title: "Waiting for you", caption: "Open a row to read it and answer.", rows: sections.forYou },
    { title: "From the master, today", caption: "Orders the master sent because of what you asked.", rows: sections.orders },
  ];
  const folded = [
    { title: "Between agents today: reviews, questions and answers", rows: sections.talk },
    { title: "Earlier days", rows: sections.earlier },
  ];
  return (
    <>
      <PageHeader title="Messages" sentence={sentence} hint={HINT} />
      {phase === "loading" && !threads ? <LoadingState label="Loading messages…" /> : null}
      {phase === "error" ? <ErrorState title="Could not load the messages." message={error} onRetry={onRetry} /> : null}
      {threads && threads.length === 0 ? <EmptyState title="No agent has sent a message in this project yet." /> : null}
      {threads && threads.length > 0 ? (
        <>
          {open
            .filter((section) => section.rows.length > 0)
            .map((section) => (
              <section class="messages-card" key={section.title}>
                <h2>{section.title}</h2>
                <p class="messages-caption">{section.caption}</p>
                <Rows projectId={projectId} threads={section.rows} />
              </section>
            ))}
          <LateWarnings projectId={projectId} threads={sections.late} {...(agents ? { agents } : {})} />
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
  const read = useRead(`messages:${id}`, async () => {
    const [newest, open, escalated, mine] = await Promise.all([
      loadThreads(id, "all"),
      loadThreads(id, "open"),
      loadThreads(id, "escalated"),
      loadThreads(id, "all", "human"),
    ]);
    return joinThreads(newest, open, escalated, mine);
  });
  const home = useRead(`messages-home:${id}`, () => loadHome());
  const agents = useRead(`messages-agents:${id}`, () => loadController(id));
  const scoped = home.data
    ? {
        ...home.data,
        attention: home.data.attention?.filter((item) => item.project === id) ?? null,
        stuck: (home.data.stuck ?? []).filter((item) => item.project === id),
        not_started: (home.data.not_started ?? []).filter((item) => item.project === id),
      }
    : null;
  const counted = new Set(splitMessages(read.data ?? []).forYou.map((thread) => thread.thread_id));
  const decisions = scoped ? waitingItems(scoped).filter((item) => !counted.has(item.id)).length : null;
  return (
    <MessagesView
      projectId={id}
      phase={read.phase}
      threads={read.data}
      decisions={decisions}
      error={read.error}
      onRetry={read.retry}
      {...(agents.data ? { agents: agents.data.rows } : {})}
    />
  );
}

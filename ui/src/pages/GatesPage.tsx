import { useState } from "preact/hooks";
import { decideGate, loadGates, loadPulls } from "../api/client";
import type { GateDecisionName, GateItem, LoadPhase, PullRequestRecords } from "../api/types";
import { useRead } from "../api/useRead";
import { GateDecision } from "../components/GateDecision";
import { PrTable } from "../components/PrTable";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatTime, oldestFirst, projectHref, requestId, waitingFor } from "../format";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

function GateRows({
  projectId,
  projectName,
  group,
  title,
  items,
  expandedId,
  onToggle,
  pullsPhase,
  pulls,
  pullsError,
  pullsAsOf,
  onRetryPulls,
  onDecide,
  now,
}: {
  projectId: string;
  projectName: string;
  group: "ready" | "held";
  title: string;
  items: GateItem[];
  expandedId: string | null;
  onToggle: (id: string) => void;
  pullsPhase: LoadPhase;
  pulls: PullRequestRecords | null;
  pullsError: string | null;
  pullsAsOf: string | null;
  onRetryPulls: () => void;
  onDecide: (gateId: string, decision: GateDecisionName, note: string, head: string | null) => Promise<void>;
  now: number;
}) {
  // The decision that has waited longest comes first in each group.
  const rows = oldestFirst(
    items.filter((item) => (item.blockers.length > 0) === (group === "held")),
    (item) => item.requested_at,
  );
  if (rows.length === 0 && group === "held") return null;
  return (
    <section class="stack" aria-labelledby={`gates-${group}-heading`}>
      <h2 id={`gates-${group}-heading`}>{title}</h2>
      {rows.length === 0 ? <p>Nothing is ready for your decision.</p> : null}
      {rows.map((item) => {
        const gate = item.gate;
        const open = gate === 2 && expandedId === item.gate_id;
        const waiting = waitingFor(item.requested_at, now);
        return (
          <article key={item.gate_id} class="card">
            <h3>
              <a href={projectHref(projectId, "tasks", item.task_id)}>{item.title}</a>
            </h3>
            <p class="muted">
              Gate {gate}
              {waiting ? ` · ${waiting}` : ""}
            </p>
            <details>
              <summary>Details</summary>
              <p class="muted mono">
                gate {item.gate_id} · task {item.task_id} · requested {formatTime(item.requested_at)}
              </p>
            </details>
            {item.blockers.length > 0 ? <p class="banner banner--warn">▲ {item.blockers.join("; ")}</p> : null}
            {gate === 1 ? (
              <p>
                <a href={projectHref(projectId, "tasks", item.task_id)}>Read the plan and decide</a>
              </p>
            ) : (
              <button type="button" class="btn btn--ghost" aria-expanded={open} onClick={() => onToggle(item.gate_id)}>
                {open ? "Hide" : "Review and decide"}
              </button>
            )}
            {open ? (
              <PrTable
                phase={pullsPhase}
                records={pulls}
                error={pullsError}
                asOf={pullsAsOf}
                onRetry={onRetryPulls}
              />
            ) : null}
            {open ? (
              <GateDecision
                projectName={projectName}
                taskTitle={item.title}
                gate={gate}
                records={pulls}
                recordsPhase={pullsPhase}
                onDecide={(decision, note, head) => onDecide(item.gate_id, decision, note, head)}
              />
            ) : null}
          </article>
        );
      })}
    </section>
  );
}

export function GatesView({
  projectId,
  projectName,
  phase,
  items,
  error,
  asOf,
  onRetry,
  expandedId,
  onToggle,
  pullsPhase,
  pulls,
  pullsError,
  pullsAsOf,
  onRetryPulls,
  onDecide,
  now = Date.now(),
}: {
  projectId: string;
  projectName: string;
  phase: LoadPhase;
  items: GateItem[] | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  expandedId: string | null;
  onToggle: (id: string) => void;
  pullsPhase: LoadPhase;
  pulls: PullRequestRecords | null;
  pullsError: string | null;
  pullsAsOf: string | null;
  onRetryPulls: () => void;
  onDecide: (gateId: string, decision: GateDecisionName, note: string, head: string | null) => Promise<void>;
  /** The clock the waiting times count from; tests pass one. */
  now?: number;
}) {
  return (
    <>
      <PageHeader
        title="Gate centre"
        sentence="Here you decide plans (Gate 1) and results (Gate 2)."
        hint="Gate 2 shows the pull request records for the task."
      />
      {phase === "loading" && !items ? <LoadingState label="Loading gates…" /> : null}
      {phase === "error" && !items ? (
        <ErrorState title="Could not load gates." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {phase === "error" && items ? (
        <ErrorState title="Could not load gates." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {items && items.length === 0 ? (
        <EmptyState title="No gates waiting. Gates appear here when a plan or a final review needs a human decision." />
      ) : null}
      {items && items.length > 0 ? (
        <div class="stack">
          <GateRows
            projectId={projectId}
            projectName={projectName}
            group="ready"
            title="Ready for you"
            items={items}
            expandedId={expandedId}
            onToggle={onToggle}
            pullsPhase={pullsPhase}
            pulls={pulls}
            pullsError={pullsError}
            pullsAsOf={pullsAsOf}
            onRetryPulls={onRetryPulls}
            onDecide={onDecide}
            now={now}
          />
          <GateRows
            projectId={projectId}
            projectName={projectName}
            group="held"
            title="Waiting for someone else"
            items={items}
            expandedId={expandedId}
            onToggle={onToggle}
            pullsPhase={pullsPhase}
            pulls={pulls}
            pullsError={pullsError}
            pullsAsOf={pullsAsOf}
            onRetryPulls={onRetryPulls}
            onDecide={onDecide}
            now={now}
          />
        </div>
      ) : null}
    </>
  );
}

export function GatesPage() {
  const { id, name } = useProject();
  const read = useRead(`gates:${id}`, () => loadGates(id));
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const expanded = (read.data ?? []).find((item) => item.gate_id === expandedId) ?? null;
  const pulls = useRead(
    expanded && expanded.gate === 2 ? `pulls:${id}:${expanded.task_id}` : `pulls:idle:${id}`,
    () =>
      expanded && expanded.gate === 2
        ? loadPulls(id, expanded.task_id)
        : Promise.resolve({ prs: [], gate2_ready: false, gate2_blockers: [] }),
  );
  return (
    <GatesView
      projectId={id}
      projectName={name}
      phase={read.phase}
      items={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
      expandedId={expandedId}
      onToggle={(gateId) => setExpandedId((current) => (current === gateId ? null : gateId))}
      pullsPhase={pulls.phase}
      pulls={expanded?.gate === 2 ? pulls.data : null}
      pullsError={pulls.error}
      pullsAsOf={pulls.asOf ? formatTime(pulls.asOf) : null}
      onRetryPulls={pulls.retry}
      onDecide={async (gateId, decision, note, head) => {
        await decideGate(id, gateId, {
          decision,
          note,
          expected_head_sha: head,
          request_id: requestId(),
        });
        read.retry();
      }}
    />
  );
}

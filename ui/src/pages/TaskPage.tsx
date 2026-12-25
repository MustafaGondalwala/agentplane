import { useState } from "preact/hooks";
import { decideGate, linkPullRequest, loadPulls, loadTask } from "../api/client";
import type { LoadPhase, PullRequestRecords, TaskDetail } from "../api/types";
import { useRead } from "../api/useRead";
import { GateDecision } from "../components/GateDecision";
import { PageHeader } from "../components/PageHeader";
import { PrTable } from "../components/PrTable";
import { ErrorState, LoadingState, StatusPill } from "../components/states";
import { TaskUsagePanel } from "../components/TaskUsage";
import { formatTime, projectHref, requestId, waitingFor } from "../format";
import { COLUMN_LABEL, stageName } from "../model/board";
import { useProject } from "../project-context";

const STEPS = ["intake", "plan", "gate1", "dev", "rev_qa", "gate2", "done"] as const;

function stepIndex(task: TaskDetail["task"]): number {
  if (task.state === "plan_review") return 2;
  if (task.state === "planning") return 1;
  if (task.state === "in_progress") return 3;
  if (task.state === "in_review") return 4;
  if (task.state === "final_gate") return 5;
  if (task.state === "done") return 6;
  if (task.state === "blocked" && task.prev_state) return stepIndex({ ...task, state: task.prev_state, prev_state: null });
  return 0;
}

/** Who acts next while the task has not started work; null once it has. */
export function nextActor(task: TaskDetail["task"]): string | null {
  if (task.state === "intake") return "Waiting for the master to assign this task.";
  if (task.state === "assigned" || task.state === "planning") {
    return task.assignee
      ? `Waiting for ${task.assignee} to send a plan.`
      : "Waiting for an assignee to send a plan.";
  }
  return null;
}

export function TaskView({
  projectId,
  projectName,
  phase,
  detail,
  error,
  asOf,
  onRetry,
  pullsPhase,
  pulls,
  pullsError,
  pullsAsOf,
  onRetryPulls,
  onDecide,
  onLink,
  now = Date.now(),
}: {
  projectId: string;
  projectName: string;
  phase: LoadPhase;
  detail: TaskDetail | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  pullsPhase: LoadPhase;
  pulls: PullRequestRecords | null;
  pullsError: string | null;
  pullsAsOf: string | null;
  onRetryPulls: () => void;
  onDecide: (gate: 1 | 2, decision: "approved" | "changes_requested" | "rejected", note: string, head: string | null) => Promise<void>;
  onLink: (number: number) => Promise<void>;
  /** The clock the waiting time counts from; tests pass one. */
  now?: number;
}) {
  const task = detail?.task ?? null;
  const current = task ? stepIndex(task) : 0;
  const gate = task?.state === "plan_review" ? 1 : task?.state === "final_gate" ? 2 : null;
  const pending = gate ? (detail?.pending_gates.find((item) => item.gate === gate) ?? null) : null;
  const waiting = pending ? waitingFor(pending.requested_at, now) : null;
  // Gate 2 text and the pull request box appear only once development has started (stepIndex 3+).
  const started = current >= 3;
  // An unknown task shows one error, the task's own, so the pull request box appears only for a loaded task.
  // A cancelled task keeps its box when it has linked pull requests: the records are shown whatever the stage.
  const hasRecords = (pulls?.prs.length ?? 0) > 0;
  const showPulls = Boolean(task) && (started || hasRecords);
  // Before Gate 1 the page says who acts; later, the server's sentence names the actor (review, blocked).
  const actor = task ? (nextActor(task) ?? (task.next_action || null)) : null;
  // A pull request, not a missing verdict, can be what holds Gate 2; the sentence above says which.
  const heldByRecords = (pulls?.gate2_blockers.length ?? 0) > 0;
  const plans = (
    <section aria-labelledby="plans-heading">
      <h2 id="plans-heading">Plans</h2>
      {detail && detail.plans.length === 0 ? <p>No plan has been submitted.</p> : null}
      {detail?.plans.map((plan) => (
        <article key={plan.id} class="card">
          <h3>
            Plan {plan.version} · {plan.id}
          </h3>
          <p>{plan.summary}</p>
          <p>
            Validation {plan.validation.passed} of {plan.validation.total} passed.
          </p>
          {plan.validation.scope_violations.length > 0 ? (
            <p class="banner banner--warn">Scope: {plan.validation.scope_violations.join("; ")}</p>
          ) : null}
          {plan.validation.warnings
            // The scope warning has its own line above.
            .filter((warning) => !warning.startsWith("files outside allowed module scope"))
            .map((warning) => (
              <p key={warning} class="banner banner--warn">
                Warning: {warning}
              </p>
            ))}
          {plan.steps.length > 0 ? (
            <ol>
              {plan.steps.map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
          ) : null}
          {plan.test_plan ? <p>Test plan: {plan.test_plan}</p> : null}
          {plan.files.length > 0 ? (
            <>
              <p>Files the plan may change:</p>
              <ul>
                {plan.files.map((file) => (
                  <li key={file} class="mono">
                    {file}
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </article>
      ))}
    </section>
  );
  return (
    <>
      <p>
        <a href={projectHref(projectId, "tasks")}>Tasks</a>
      </p>
      <PageHeader
        title={task ? task.title : "Task"}
        sentence={
          !task
            ? "This page shows one task."
            : gate
              ? "This task waits for your decision."
              : "Nothing is needed from you on this task now."
        }
        {...(task && gate ? { hint: "Read the plan, then decide below it." } : {})}
      />
      {phase === "loading" && !detail ? <LoadingState label="Loading task…" /> : null}
      {phase === "error" && !detail ? (
        <ErrorState title="Could not load this task." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {task ? (
        <div class="stack">
          {phase === "error" ? (
            <ErrorState title="Could not load this task." message={error} asOf={asOf} onRetry={onRetry} />
          ) : null}
          <p>
            {task.module || "no module"} · {task.assignee || "unassigned"}
          </p>
          <details>
            <summary>Details</summary>
            <p class="muted mono">
              task {task.task_id}
              {pending ? ` · gate ${pending.gate_id}` : ""}
              {pending?.requested_at ? ` · requested ${formatTime(pending.requested_at)}` : ""}
            </p>
          </details>
          {task.state !== "cancelled" ? (
            <p class="stepper" aria-hidden="true">
              {STEPS.map((step, index) => (
                <span key={step} class={index < current ? "is-done" : index === current ? "is-current" : ""}>
                  {index <= current ? "●" : "○"} {COLUMN_LABEL[step]}
                </span>
              ))}
            </p>
          ) : null}
          {detail?.for_you ? (
            <>
              <p>For you: {detail.for_you}</p>
              {detail.description ? (
                <details>
                  <summary>For the agent</summary>
                  <p>{detail.description}</p>
                </details>
              ) : null}
            </>
          ) : null}
          <p>Current stage: {stageName(task.state)}{task.state === "blocked" && task.blocked_reason ? ` — ${task.blocked_reason}` : ""}</p>
          {actor ? <p>{actor}</p> : null}
          {task.state === "blocked" ? <StatusPill tone="warn">Blocked</StatusPill> : null}
          {gate === 1 ? (
            <>
              {detail?.description && !detail.for_you ? <p>Task: {detail.description}</p> : null}
              {plans}
            </>
          ) : null}
          {gate && waiting ? (
            <p>
              Gate {gate} · {waiting}
            </p>
          ) : null}
          {gate ? (
            <GateDecision
              projectName={projectName}
              taskTitle={task.title}
              gate={gate}
              records={gate === 2 ? pulls : null}
              recordsPhase={gate === 2 ? pullsPhase : "unused"}
              onDecide={(decision, note, head) => onDecide(gate, decision, note, head)}
            />
          ) : started && !heldByRecords && task.state !== "done" && task.state !== "cancelled" ? (
            <p>Gate 2 opens after QA verdict.</p>
          ) : null}
          {detail?.usage ? <TaskUsagePanel usage={detail.usage} /> : null}
          {gate === 1 ? null : plans}
          <section aria-labelledby="decisions-heading">
            <h2 id="decisions-heading">Decisions</h2>
            {detail && detail.decisions.length === 0 ? <p>No gate decision recorded.</p> : null}
            <ul>
              {detail?.decisions.map((decision) => (
                <li key={`${decision.gate}-${decision.at}`}>
                  Gate {decision.gate} {decision.decision.replaceAll("_", " ")} by {decision.decided_by} at {formatTime(decision.at)}
                  {decision.note ? ` — ${decision.note}` : ""}
                </li>
              ))}
            </ul>
          </section>
        </div>
      ) : null}
      {showPulls ? (
      <PrTable
        phase={pullsPhase}
        records={pulls}
        error={pullsError}
        asOf={pullsAsOf}
        onRetry={onRetryPulls}
        onLink={onLink}
      />
      ) : null}
    </>
  );
}

export function TaskPage({ taskId }: { taskId: string }) {
  const { id, name } = useProject();
  const read = useRead(`task:${id}:${taskId}`, () => loadTask(id, taskId), (detail) => detail.as_of || null);
  const pulls = useRead(`task-pulls:${id}:${taskId}`, () => loadPulls(id, taskId), () => null);
  const [linkId, setLinkId] = useState(() => requestId());
  return (
    <TaskView
      projectId={id}
      projectName={name}
      phase={read.phase}
      detail={read.data}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={read.retry}
      pullsPhase={pulls.phase}
      pulls={pulls.data}
      pullsError={pulls.error}
      pullsAsOf={pulls.asOf ? formatTime(pulls.asOf) : null}
      onRetryPulls={pulls.retry}
      onDecide={async (gate, decision, note, head) => {
        const pending = read.data?.pending_gates.find((item) => item.gate === gate);
        if (!pending) {
          throw new Error("This task has no pending gate id to decide.");
        }
        await decideGate(id, pending.gate_id, {
          decision,
          note,
          expected_head_sha: head,
          request_id: requestId(),
        });
        read.retry();
        pulls.retry();
      }}
      onLink={async (number) => {
        await linkPullRequest(id, taskId, number, linkId);
        setLinkId(requestId());
        pulls.retry();
      }}
    />
  );
}

import { useState } from "preact/hooks";
import { decideGate, linkPullRequest, loadPulls, loadTask } from "../api/client";
import type { LoadPhase, PullRequestRecords, TaskDetail } from "../api/types";
import { useRead } from "../api/useRead";
import { DeliveredCard } from "../components/Delivered";
import { expectedHead, GateDecision } from "../components/GateDecision";
import { PageHeader } from "../components/PageHeader";
import { PlanAdds, PlanView, ShownLessons } from "../components/PlanView";
import { Decisions, EarlierOwners, EarlierPlans } from "../components/TaskHistory";
import { PrTable } from "../components/PrTable";
import { ErrorState, LoadingState, StatusPill } from "../components/states";
import { TaskFilesPanel } from "../components/TaskFiles";
import { TaskUsagePanel } from "../components/TaskUsage";
import { formatTime, projectHref, requestId, shortSha } from "../format";
import { stageName } from "../model/board";
import { blocked, currentPlan, planChanges, sentBackBy, turnSentence } from "../model/task";
import { useProject } from "../project-context";
import "../styles/task.css";

/** States in which work has started. */
const STARTED = ["in_progress", "in_review", "final_gate", "done"];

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
  const gate = task?.state === "plan_review" ? 1 : task?.state === "final_gate" ? 2 : null;
  const pending = gate ? (detail?.pending_gates.find((item) => item.gate === gate) ?? null) : null;
  // The pull request box appears once development has started, or when a record exists, so a
  // cancelled task still shows its linked pull requests.
  const reached = task?.state === "blocked" ? task.prev_state : task?.state;
  const started = STARTED.includes(reached ?? "");
  const showPulls = Boolean(task) && (started || (pulls?.prs.length ?? 0) > 0);
  const plan = detail ? currentPlan(detail.plans) : null;
  const changes = detail ? planChanges(detail.plans) : null;
  const holds = gate === 2 && task ? blocked(pulls, task.assignee, task.qa_agent) : [];
  const head = gate === 2 ? expectedHead(pulls) : null;
  const heldByRecords = (pulls?.gate2_blockers.length ?? 0) > 0;
  const sentence = detail ? turnSentence(detail, holds.length > 0, now) : "This page shows one task.";
  const notStarted = task?.state === "intake" || (task?.state === "assigned" && !task.assignee);
  // With nothing to decide, the server's line names who acts (review, a blocked task). Before the
  // start it only says the sentence again.
  const next = task && !gate && !notStarted && task.next_action !== sentence ? task.next_action : "";
  const sentBack = detail ? sentBackBy(detail) : null;
  const read = gate === 2 ? "Read what was delivered, then decide." : "Read what it gives you and the plan, then decide.";
  const hint = gate ? (holds.length === 0 ? read : "") : sentBack ? "Nothing is needed from you." : next;
  const showDelivered = Boolean(sentBack) || ["in_review", "final_gate", "done"].includes(task?.state ?? "");
  const finished = task?.state === "done" || task?.state === "cancelled";
  const waits = task?.state === "blocked" || holds.length > 0;
  const tone = task?.state === "done" ? "done" : waits ? "wait" : gate ? "decide" : "calm";
  return (
    <>
      <p>
        <a href={projectHref(projectId, "tasks")}>Tasks</a>
      </p>
      <PageHeader
        title={task ? task.title : "Task"}
        sentence={sentence}
        tone={tone}
        {...(hint ? { hint } : {})}
      />
      {phase === "loading" && !detail ? <LoadingState label="Loading task…" /> : null}
      {phase === "error" && !detail ? (
        <ErrorState title="Could not load this task." message={error} asOf={asOf} onRetry={onRetry} />
      ) : null}
      {detail && task ? (
        <div class="stack">
          {phase === "error" ? (
            <ErrorState title="Could not load this task." message={error} asOf={asOf} onRetry={onRetry} />
          ) : null}
          <p class="cluster">
            <StatusPill tone={task.state === "blocked" ? "warn" : task.state === "done" ? "ok" : "neutral"}>
              {gate === 1 ? "Plan review" : gate === 2 ? "Result review" : notStarted ? "Not started" : stageName(task.state)}
            </StatusPill>
            <span class="muted">
              {[task.module, task.assignee || "No owner yet"].filter(Boolean).join(" · ")}
            </span>
          </p>
          {detail.for_you ? (
            <section class="card" aria-labelledby="for-you-heading">
              <h2 id="for-you-heading">For you</h2>
              <p>{detail.for_you}</p>
            </section>
          ) : null}
          {detail.description ? (
            <details>
              <summary>For the agent</summary>
              <p>{detail.description}</p>
            </details>
          ) : null}
          {changes ? <PlanAdds changes={changes} /> : null}
          {showDelivered && detail.delivered ? (
            <DeliveredCard delivered={detail.delivered} hasPull={(pulls?.prs.length ?? 0) > 0} finished={finished} />
          ) : null}
          {gate ? (
            <GateDecision
              projectName={projectName}
              taskTitle={task.title}
              gate={gate}
              heading={gate === 1 ? "You decide: is this plan right?" : "You decide: is the result right?"}
              labels={{
                approved: gate === 1 ? `Approve plan${plan?.version ? ` ${plan.version}` : ""}` : "Approve the result",
                changes_requested: "Ask for changes",
                rejected: "Reject",
              }}
              size={detail.size}
              holds={holds}
              records={gate === 2 ? pulls : null}
              recordsPhase={gate === 2 ? pullsPhase : "unused"}
              onDecide={(decision, note, head) => onDecide(gate, decision, note, head)}
            />
          ) : (
            <>
              {detail.size ? <p class="task-size">{detail.size.reason}</p> : null}
              {started && !heldByRecords && task.state !== "done" && task.state !== "cancelled" ? (
                <p>You can approve the result after the review and the test pass.</p>
              ) : null}
            </>
          )}
          {showPulls ? (
            <PrTable
              phase={pullsPhase}
              records={pulls}
              error={pullsError}
              asOf={pullsAsOf}
              onRetry={onRetryPulls}
              {...(finished ? {} : { onLink })}
              sayWhy={gate !== 2}
            />
          ) : null}
          {plan ? <PlanView plan={plan} /> : <p>No plan has been submitted.</p>}
          {plan ? <ShownLessons plan={plan} /> : null}
          <TaskFilesPanel projectId={projectId} taskId={task.task_id} />
          {detail.usage ? <TaskUsagePanel usage={detail.usage} /> : null}
          <EarlierPlans plans={detail.plans} shown={plan} />
          <EarlierOwners work={detail.earlier_work} />
          <Decisions decisions={detail.decisions} reviews={detail.reviews} />
          <details>
            <summary>Details</summary>
            <p class="muted mono">
              task {task.task_id}
              {pending ? ` · gate ${pending.gate_id}` : ""}
              {pending?.requested_at ? ` · requested ${formatTime(pending.requested_at)}` : ""}
              {head ? ` · approval is checked against version ${shortSha(head)}` : ""}
            </p>
          </details>
        </div>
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

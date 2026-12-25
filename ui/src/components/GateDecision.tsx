import { useState } from "preact/hooks";
import type { GateDecisionName, LoadPhase, PullRequestRecords, WorkSize } from "../api/types";
import type { Blocked } from "../model/task";
import { Dialog } from "./Dialog";

const CHOICES: Array<{ decision: GateDecisionName; label: string; tone: "primary" | "secondary" | "danger"; note: "required" | "optional" }> = [
  { decision: "approved", label: "Approve", tone: "primary", note: "optional" },
  { decision: "changes_requested", label: "Request changes", tone: "secondary", note: "required" },
  { decision: "rejected", label: "Reject", tone: "danger", note: "required" },
];

export function expectedHead(records: PullRequestRecords | null): string | null {
  if (!records) return null;
  const open = records.prs.filter((pr) => pr.state === "draft" || pr.state === "ready");
  if (open.length !== 1) return null;
  return open[0]?.head_sha ?? null;
}

export function GateDecision({
  projectName,
  taskTitle,
  gate,
  records,
  recordsPhase,
  onDecide,
  labels = {},
  size = null,
  heading,
  holds = [],
}: {
  projectName: string;
  taskTitle: string;
  gate: 1 | 2;
  records: PullRequestRecords | null;
  recordsPhase: LoadPhase | "unused";
  onDecide: (decision: GateDecisionName, note: string, expectedHeadSha: string | null) => Promise<void>;
  /** Words for the buttons; a button without one reads as its action. */
  labels?: Partial<Record<GateDecisionName, string>>;
  /** The work size and why, shown where the decision is made. */
  size?: WorkSize | null;
  /** The question above the buttons, while approval is not blocked. */
  heading?: string;
  /** Why approval is blocked and who acts, in plain words, instead of the server's blockers. */
  holds?: readonly Blocked[];
}) {
  const [choice, setChoice] = useState<(typeof CHOICES)[number] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const unknown = gate === 2 && recordsPhase !== "ready";
  const blockers = records?.gate2_blockers ?? [];
  const noPrs = gate === 2 && recordsPhase === "ready" && (records?.prs.length ?? 0) === 0;
  const notReady = gate === 2 && recordsPhase === "ready" && records?.gate2_ready !== true;
  let approveReason: string | null = null;
  if (unknown) approveReason = "You cannot decide until the records load.";
  else if (blockers.length > 0) approveReason = blockers.join("; ");
  else if (notReady) approveReason = "The result is not ready to approve. Ask the master.";
  const held = !unknown && approveReason !== null;
  const head = expectedHead(records);
  const reasonId = `gate-${gate}-reason`;

  const name = (item: (typeof CHOICES)[number]) => labels[item.decision] ?? item.label;
  const button = (item: (typeof CHOICES)[number]) => (
    <button
      key={item.decision}
      type="button"
      class={`btn btn--${item.tone}`}
      disabled={unknown || (item.decision === "approved" && approveReason !== null)}
      aria-describedby={item.decision === "approved" && approveReason && gate === 2 ? reasonId : undefined}
      onClick={() => {
        setError(null);
        setChoice(item);
      }}
    >
      {name(item)}
    </button>
  );

  return (
    <section class={held ? "stack card task-held" : "stack"} aria-labelledby="gate-decision-heading">
      <h2 id="gate-decision-heading">
        {held ? "You cannot approve the result yet" : (heading ?? "Waiting for your decision")}
      </h2>
      {heading ? null : <p class="muted">Project {projectName}. The approve button stays visible when it cannot be used.</p>}
      {noPrs ? <p class="muted">No pull request is linked to this task.</p> : null}
      {approveReason ? (
        <div id={reasonId}>
          {holds.length > 0 ? (
            <dl>
              <dt>Why</dt>
              {holds.map(({ why }) => (
                <dd key={why}>{`${why.charAt(0).toUpperCase()}${why.slice(1)}.`}</dd>
              ))}
              <dt>Who acts</dt>
              {[...new Set(holds.map((hold) => hold.who))].map((who) => (
                <dd key={who}>{who}</dd>
              ))}
            </dl>
          ) : (
            <p>{approveReason}</p>
          )}
        </div>
      ) : null}
      {size ? <p class="task-size">{size.reason}</p> : null}
      <div class="cluster">
        {CHOICES.filter((item) => item.decision !== "rejected").map(button)}
        <details class="task-stop">
          <summary>Or stop this work</summary>
          {CHOICES.filter((item) => item.decision === "rejected").map(button)}
        </details>
      </div>
      {choice ? (
        <Dialog
          title={name(choice)}
          description={`${name(choice)} for “${taskTitle}” in ${projectName}.`}
          confirmLabel={name(choice)}
          tone={choice.tone === "secondary" ? "primary" : choice.tone}
          note={choice.note}
          error={error}
          pending={pending}
          onCancel={() => {
            if (!pending) setChoice(null);
          }}
          onConfirm={(note) => {
            setPending(true);
            setError(null);
            void onDecide(choice.decision, note, head)
              .then(() => setChoice(null))
              .catch((err: unknown) => {
                setError(err instanceof Error ? err.message : "The gate was not decided.");
              })
              .finally(() => setPending(false));
          }}
        />
      ) : null}
    </section>
  );
}

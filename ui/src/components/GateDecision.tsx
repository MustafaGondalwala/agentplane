import { useState } from "preact/hooks";
import type { GateDecisionName, LoadPhase, PullRequestRecords, WorkSize } from "../api/types";
import { shortSha } from "../format";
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
  blockedReason,
}: {
  projectName: string;
  taskTitle: string;
  gate: 1 | 2;
  records: PullRequestRecords | null;
  recordsPhase: LoadPhase | "unused";
  onDecide: (decision: GateDecisionName, note: string, expectedHeadSha: string | null) => Promise<void>;
  /** Plain words for the buttons; a button without one reads "<action> Gate N". */
  labels?: Partial<Record<GateDecisionName, string>>;
  /** The work size and why, shown where the decision is made. */
  size?: WorkSize | null;
  /** The question above the buttons; without one it names the gate. */
  heading?: string;
  /** Why approval is blocked, in plain words, instead of the server's blockers. */
  blockedReason?: string | null;
}) {
  const [choice, setChoice] = useState<(typeof CHOICES)[number] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const unknown = gate === 2 && recordsPhase !== "ready";
  const blockers = records?.gate2_blockers ?? [];
  const noPrs = gate === 2 && recordsPhase === "ready" && (records?.prs.length ?? 0) === 0;
  const notReady = gate === 2 && recordsPhase === "ready" && records?.gate2_ready !== true;
  let approveReason: string | null = null;
  if (unknown) approveReason = "Gate decision is disabled until the records load.";
  else if (blockers.length > 0) approveReason = blockers.join("; ");
  else if (notReady) approveReason = "Gate 2 is not ready.";
  const head = expectedHead(records);
  const reasonId = `gate-${gate}-reason`;

  const name = (item: (typeof CHOICES)[number]) => labels[item.decision] ?? `${item.label} Gate ${gate}`;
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
    <section class="stack" aria-labelledby="gate-decision-heading">
      <h2 id="gate-decision-heading">
        {heading ?? `Gate ${gate} · waiting for your decision`}
      </h2>
      {heading ? null : (
        <p class="muted">
          Project {projectName}. The approve button stays visible when it cannot be used.
          {head ? ` Approval is checked against head ${shortSha(head)}.` : ""}
        </p>
      )}
      {heading && head ? <p class="muted">Approval is checked against version {shortSha(head)}.</p> : null}
      {noPrs ? <p class="muted">No pull request is linked to this task.</p> : null}
      {approveReason && gate === 2 ? <p id={reasonId} class="banner banner--warn">▲ {blockedReason ?? approveReason}</p> : null}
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

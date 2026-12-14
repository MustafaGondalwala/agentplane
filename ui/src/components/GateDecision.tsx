import { useState } from "preact/hooks";
import type { GateDecisionName, LoadPhase, PullRequestRecords } from "../api/types";
import { shortSha } from "../format";
import { Dialog } from "./Dialog";

const CHOICES: Array<{ decision: GateDecisionName; label: string; tone: "primary" | "danger"; note: "required" | "optional" }> = [
  { decision: "approved", label: "Approve", tone: "primary", note: "optional" },
  { decision: "changes_requested", label: "Request changes", tone: "danger", note: "required" },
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
}: {
  projectName: string;
  taskTitle: string;
  gate: 1 | 2;
  records: PullRequestRecords | null;
  recordsPhase: LoadPhase | "unused";
  onDecide: (decision: GateDecisionName, note: string, expectedHeadSha: string | null) => Promise<void>;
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

  return (
    <section class="stack" aria-labelledby="gate-decision-heading">
      <h2 id="gate-decision-heading">
        {gate === 1 ? "Gate 1" : "Gate 2"} · waiting for your decision
      </h2>
      <p class="muted">
        Project {projectName}. The approve button stays visible when it cannot be used.
        {head ? ` Approval is checked against head ${shortSha(head)}.` : ""}
      </p>
      {noPrs ? <p class="muted">No pull request is linked to this task.</p> : null}
      {approveReason && gate === 2 ? <p id={reasonId} class="banner banner--warn">▲ {approveReason}</p> : null}
      <div class="cluster">
        {CHOICES.map((item) => {
          const disabled = unknown || (item.decision === "approved" && approveReason !== null);
          return (
            <button
              key={item.decision}
              type="button"
              class={item.tone === "danger" ? "btn btn--danger" : "btn btn--primary"}
              disabled={disabled}
              aria-describedby={item.decision === "approved" && approveReason && gate === 2 ? reasonId : undefined}
              onClick={() => {
                setError(null);
                setChoice(item);
              }}
            >
              {item.label} Gate {gate}
            </button>
          );
        })}
      </div>
      {choice ? (
        <Dialog
          title={`${choice.label} Gate ${gate}`}
          description={`${choice.label} Gate ${gate} for “${taskTitle}” in ${projectName}.`}
          confirmLabel={`${choice.label} Gate ${gate}`}
          tone={choice.tone}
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

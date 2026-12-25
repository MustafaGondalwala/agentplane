import type { EarlierWork, GateDecisionRecord, ReviewRecord, TaskPlan } from "../api/types";
import { formatTime } from "../format";

const REPLACED: Record<string, string> = {
  replaced: "replaced by a newer plan before it was decided",
  changes_requested: "you asked for changes",
  rejected: "rejected",
  approved: "approved",
  validation_failed: "refused by the check",
};

/** Plans other than the one shown, folded. */
export function EarlierPlans({ plans, shown }: { plans: readonly TaskPlan[]; shown: TaskPlan | null }) {
  const earlier = plans.filter((plan) => plan.id !== shown?.id);
  if (earlier.length === 0) return null;
  return (
    <section aria-labelledby="earlier-plans-heading">
      <h2 id="earlier-plans-heading">Earlier</h2>
      {earlier.map((plan) => (
        <details key={plan.id}>
          <summary>
            Plan {plan.version}
            {REPLACED[plan.status] ? ` · ${REPLACED[plan.status]}` : ""}
          </summary>
          <p>{plan.parts.for_you || plan.summary}</p>
        </details>
      ))}
    </section>
  );
}

function who(by: string): string {
  return by === "human" ? "You" : by;
}

function decided(record: GateDecisionRecord): string {
  const what = record.gate === 1 ? "the plan" : "the result";
  if (record.decision === "approved") return `${who(record.decided_by)} approved ${what}`;
  if (record.decision === "changes_requested") return `${who(record.decided_by)} asked for changes to ${what}`;
  return `${who(record.decided_by)} ${record.decision.replaceAll("_", " ")} ${what}`;
}

/** Gate decisions and the reviews that sent work back, oldest first. */
export function Decisions({ decisions, reviews }: { decisions: readonly GateDecisionRecord[]; reviews: readonly ReviewRecord[] }) {
  const rows = [
    // A plan replaced by its author is not a decision; Earlier says it.
    ...decisions
      .filter((record) => record.decision !== "replaced")
      .map((record) => ({ at: record.at, text: decided(record), note: record.note })),
    ...reviews
      .filter((review) => review.verdict === "fail")
      .map((review) => ({
        at: review.at,
        text: `${review.kind === "qa_test" ? "The tester" : "The reviewer"} ${review.reviewer} sent it back`,
        note: review.summary,
      })),
  ].sort((a, b) => a.at.localeCompare(b.at));
  return (
    <section aria-labelledby="decisions-heading">
      <h2 id="decisions-heading">Decisions</h2>
      {rows.length === 0 ? <p>No decision recorded.</p> : null}
      <ul>
        {rows.map((row) => (
          <li key={`${row.at}-${row.text}`}>
            {row.text}
            {row.at ? `, ${formatTime(row.at)}` : ""}
            {row.note ? `: ${row.note}` : ""}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Where earlier owners left work, folded. */
export function EarlierOwners({ work }: { work: readonly EarlierWork[] }) {
  if (work.length === 0) return null;
  return (
    <details class="task-earlier">
      <summary>Earlier owners' work ({work.length})</summary>
      {work.map((entry) => (
        <dl key={entry.agent}>
          <dt>{entry.agent}</dt>
          {entry.folder ? <dd>Folder: <span class="mono">{entry.folder}</span></dd> : null}
          {entry.branch ? <dd>Branch: <span class="mono">{entry.branch}</span></dd> : null}
          {entry.commit ? <dd>Last commit: {entry.commit}</dd> : null}
          {entry.uncommitted.length > 0 ? (
            <dd>Uncommitted files: <span class="mono">{entry.uncommitted.join(", ")}</span></dd>
          ) : null}
        </dl>
      ))}
    </details>
  );
}

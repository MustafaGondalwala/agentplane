import type { PlanParts, TaskPlan } from "../api/types";
import { lessonText, type PlanChanges } from "../model/task";

const PARTS: Array<[keyof PlanParts, string]> = [
  ["for_you", "What changes for you and why"],
  ["notice", "What you will notice"],
  ["risk_and_undo", "Risk and how to undo it"],
  ["proof", "How we prove it"],
  ["not_included", "Not included"],
];

/** What the waiting plan changes against what was approved before. */
export function PlanAdds({ changes }: { changes: PlanChanges }) {
  const rows = [
    ...changes.added.map((text) => ({ word: "Added", text })),
    ...changes.removed.map((text) => ({ word: "Removed", text })),
  ];
  return (
    <section class="card task-changes" aria-labelledby="changes-heading">
      <h2 id="changes-heading">What changed since you approved {changes.since ? `plan ${changes.since}` : "the plan"}</h2>
      {rows.length === 0 ? (
        <p>
          {changes.filesStay
            ? "No step or check was added or removed, and no file was added."
            : "Nothing was added or removed: the files, steps and checks are the same."}
        </p>
      ) : (
        <ul>
          {rows.map(({ word, text }) => (
            <li key={`${word} ${text}`}>
              <strong>{word}:</strong> {text}
            </li>
          ))}
        </ul>
      )}
      {changes.filesStay ? <p>The files you approved before stay allowed.</p> : null}
      <p class="muted">Worked out from the plans, not written by an agent.</p>
    </section>
  );
}

/** One plan in plain words; the text for the agent is folded. */
export function PlanView({ plan }: { plan: TaskPlan }) {
  const written = PARTS.filter(([key]) => plan.parts[key]);
  const problems = [...plan.validation.scope_violations.map((item) => `Scope: ${item}`), ...plan.validation.warnings
    // The scope warning has its own line.
    .filter((warning) => !warning.startsWith("files outside allowed module scope"))
    .map((warning) => `Warning: ${warning}`)];
  return (
    <section class="card task-plan" aria-labelledby={`plan-${plan.id}`}>
      <h2 id={`plan-${plan.id}`}>{plan.version ? `Plan ${plan.version}${plan.status === "changes_requested" ? ", you asked for changes" : " in plain words"}` : "The plan"}</h2>
      {written.length > 0 ? (
        written.map(([key, heading]) => (
          <div key={key}>
            <h3>{heading}</h3>
            <p>{plan.parts[key]}</p>
          </div>
        ))
      ) : (
        <>
          <p class="muted">This plan was written before the five parts.</p>
          <p>{plan.summary}</p>
        </>
      )}
      {problems.map((problem) => (
        <p key={problem} class="banner banner--warn">{problem}</p>
      ))}
      <details>
        <summary>For the agent: steps, files and checks</summary>
        {written.length > 0 ? <p>{plan.summary}</p> : null}
        <p>
          Plan {plan.id}. Validation {plan.validation.passed} of {plan.validation.total} passed.
        </p>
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
                <li key={file} class="mono">{file}</li>
              ))}
            </ul>
          </>
        ) : null}
      </details>
    </section>
  );
}

/** The lessons this plan was shown; nothing when there were none. */
export function ShownLessons({ plan }: { plan: TaskPlan }) {
  if (plan.lessons.length === 0) return null;
  return (
    <section class="card task-lessons" aria-labelledby="lessons-heading">
      <h2 id="lessons-heading">Lessons this plan was shown</h2>
      <ul>
        {plan.lessons.map((line) => (
          <li key={line}>{lessonText(line)}</li>
        ))}
      </ul>
    </section>
  );
}

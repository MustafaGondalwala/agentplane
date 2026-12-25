import type { PlanParts, TaskPlan } from "../api/types";
import { lessonText, type PlanChanges } from "../model/task";

const PARTS: Array<[keyof PlanParts, string]> = [
  ["for_you", "What changes for you and why"],
  ["notice", "What you will notice"],
  ["risk_and_undo", "Risk and how to undo it"],
  ["proof", "How we prove it"],
  ["not_included", "Not included"],
];

/** What the waiting plan adds to what was approved before. */
export function PlanAdds({ changes }: { changes: PlanChanges }) {
  return (
    <section class="card task-changes" aria-labelledby="changes-heading">
      <h2 id="changes-heading">What this plan adds to what you approved</h2>
      {changes.files.length === 0 && changes.steps.length === 0 ? <p>No new file and no new step.</p> : null}
      {changes.files.length > 0 ? (
        <>
          <p>New files:</p>
          <ul>
            {changes.files.map((file) => (
              <li key={file} class="mono">{file}</li>
            ))}
          </ul>
        </>
      ) : null}
      {changes.steps.length > 0 ? (
        <>
          <p>New steps:</p>
          <ul>
            {changes.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ul>
        </>
      ) : null}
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
      <h2 id={`plan-${plan.id}`}>{plan.version ? `Plan ${plan.version} in plain words` : "The plan"}</h2>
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

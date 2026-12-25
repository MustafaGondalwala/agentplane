import type { Delivered, WorkCheck } from "../api/types";
import { formatTime, shortSha } from "../format";

const paragraphs = (text: string) => text.trim().split(/\n\s*\n/);

/** Whether the handed-in work was reviewed or tested, in one line. */
function checkLine(label: "Reviewed" | "Tested", check: WorkCheck, finished: boolean): string {
  const [role, verb] = label === "Reviewed" ? ["reviewer", "review"] : ["tester", "test"];
  const next = (what: string) => (check.who ? `${check.who} has to ${what}.` : `The master has to choose a ${role}.`);
  if (!check.verdict) return finished ? `${label}: not done.` : `${label}: not yet. ${next("do it")}`;
  const passed = check.verdict === "pass";
  if (passed && check.older) {
    return `${label}: an older version passed.${finished ? "" : ` ${next(`${verb} the new one`)}`}`;
  }
  return `${label}: ${passed ? "passed" : "failed"}. By ${check.by}, ${formatTime(check.at)}.`;
}

/** What was handed in, and who reviewed and tested it. A finished task asks nobody to act. */
export function DeliveredCard({
  delivered,
  hasPull,
  finished,
}: {
  delivered: Delivered;
  hasPull: boolean;
  finished: boolean;
}) {
  const { hand_in, review, test } = delivered;
  const [first, ...rest] = hand_in?.summary.trim() ? paragraphs(hand_in.summary) : [];
  const checks = [
    { label: "Reviewed" as const, noteTitle: "Review notes", check: review },
    { label: "Tested" as const, noteTitle: "Test notes", check: test },
  ];
  return (
    <section class="card task-delivered" aria-labelledby="delivered-heading">
      <h2 id="delivered-heading">What was delivered</h2>
      {hand_in && first ? (
        <>
          <p>{first}</p>
          <p class="muted task-by">
            In the words of {hand_in.by}, handed in {formatTime(hand_in.at)}.
          </p>
        </>
      ) : (
        <p>
          No summary was handed in for this result.
          {finished ? "" : ` Ask for changes if you want one${hasPull ? ", or read the pull request" : ""}.`}
        </p>
      )}
      {checks.map(({ label, check }) => (
        <div key={label}>
          <p>{checkLine(label, check, finished)}</p>
          {check.verdict && check.verdict !== "pass" && check.note ? <p>{paragraphs(check.note)[0]}</p> : null}
        </div>
      ))}
      {hand_in || review.note || test.note ? (
        <details>
          <summary>For the agent: the full notes, checks and files</summary>
          {rest.length > 0 ? <p>{rest.join("\n\n")}</p> : null}
          {hand_in?.test_summary ? <p>{hand_in.test_summary}</p> : null}
          {hand_in && hand_in.changed_files.length > 0 ? (
            <ul>
              {hand_in.changed_files.map((file) => (
                <li key={file} class="mono">
                  {file}
                </li>
              ))}
            </ul>
          ) : null}
          {checks.map(({ label, noteTitle, check }) =>
            check.note ? (
              <p key={label}>
                {noteTitle}: {check.note}
              </p>
            ) : null,
          )}
          {hand_in?.commit ? <p class="muted mono">version {shortSha(hand_in.commit)}</p> : null}
        </details>
      ) : null}
    </section>
  );
}

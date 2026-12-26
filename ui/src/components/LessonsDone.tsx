import type { LessonDecision } from "../api/types";
import { formatTime } from "../format";

const WORDS: Record<string, string> = {
  useful: "it is useful",
  duplicate: "it was said already",
  automatic: "it is an automatic copy",
  "no-evidence": "nothing shows it is true",
  "one-task": "it is about one task only",
  outdated: "it is no longer true",
  "no-use": "it would change nothing",
  contradicts: "it goes against another rule",
  "evidence-gone": "its proof is gone",
};

const DID: Record<string, string> = {
  keep: "Kept",
  merge: "Merged",
  drop: "Dropped",
  retire: "Retired",
  restore: "Restored",
};

export function ruleWords(rule: string): string {
  return WORDS[rule] ?? rule;
}

/** What was decided about lessons in the last seven days, each with its Undo. */
export function LessonsDone({
  title = "Done in the last 7 days",
  done,
  busy,
  onUndo,
}: {
  title?: string;
  done: LessonDecision[];
  busy: boolean;
  onUndo: (actionId: string) => void;
}) {
  return (
    <section aria-labelledby="lessons-done-heading">
      <h2 id="lessons-done-heading">{title}</h2>
      {done.length === 0 ? (
        <p class="muted">Nothing in the last seven days.</p>
      ) : (
        <ul class="lessons-list">
          {done.map((item) => (
            <li key={item.id} class="card">
              <p class="lessons-title">{item.title || "A lesson"}</p>
              <p class="muted">
                {DID[item.action] ?? item.action} by {item.by === "human" ? "you" : item.by}, {formatTime(item.at)}, because{" "}
                {ruleWords(item.rule)}. {item.reason}
              </p>
              {item.undone ? (
                <p class="muted">Undone.</p>
              ) : (
                <button type="button" class="btn btn--ghost" disabled={busy} onClick={() => onUndo(item.id)}>
                  Undo
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

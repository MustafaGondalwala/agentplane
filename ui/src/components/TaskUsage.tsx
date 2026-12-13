import type { TaskUsage } from "../api/types";

const ROWS = [
  ["input", "New input"],
  ["cache_write", "Cache write"],
  ["cache_read", "Cache read"],
  ["output", "Output"],
] as const;

export function TaskUsagePanel({ usage }: { usage: TaskUsage }) {
  return (
    <section aria-labelledby="usage-heading">
      <h2 id="usage-heading">Token use</h2>
      {usage.known ? (
        <>
          <dl>
            {ROWS.map(([key, label]) => (
              <div key={key}>
                <dt>{label}</dt>
                <dd>{usage[key]?.toLocaleString("en-US") ?? "unknown"}</dd>
              </div>
            ))}
          </dl>
          {usage.partial ? (
            <p>Partial: some of the time on this task has no count that can be tied to it.</p>
          ) : null}
        </>
      ) : (
        <p>Unknown: no token count can be tied to this task.</p>
      )}
      <p>Assignee only. Reviewer, tester and master time is not counted.</p>
    </section>
  );
}

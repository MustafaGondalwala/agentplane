import { loadUsage } from "../api/client";
import type { LoadPhase, UsageReport } from "../api/types";
import { useRead } from "../api/useRead";
import { useProject } from "../project-context";
import { EmptyState, ErrorState, LoadingState } from "./states";

const COLUMNS = [
  ["input", "New input"],
  ["cache_write", "Cache write"],
  ["cache_read", "Cache read"],
  ["output", "Output"],
] as const;

function readers(usage: UsageReport): string {
  if (!usage.claude_on && !usage.antigravity_on) {
    return "Both readers are off: no token counts are being read. Only a person can turn one on.";
  }
  const on = (value: boolean) => (value ? "on" : "off");
  return `Claude Code reader: ${on(usage.claude_on)}. Antigravity reader: ${on(usage.antigravity_on)}.`;
}

export function AgentUsageView({
  phase,
  usage,
  error,
  onRetry,
  hide,
}: {
  phase: LoadPhase;
  usage: UsageReport | null;
  error: string | null;
  onRetry: () => void;
  /** Old agents whose "Not measured" line is left out. */
  hide?: ReadonlySet<string> | undefined;
}) {
  const notMeasured = usage?.not_measured.filter((agent) => !hide?.has(agent.agent_id)) ?? [];
  return (
    <section aria-labelledby="usage-heading">
      <h2 id="usage-heading">Token use</h2>
      {phase === "loading" && !usage ? <LoadingState label="Loading token use…" /> : null}
      {phase === "error" ? (
        <ErrorState title="Could not load token use." message={error} onRetry={onRetry} />
      ) : null}
      {usage ? (
        <>
          <p class="muted">{readers(usage)}</p>
          {usage.agents.length === 0 && notMeasured.length === 0 ? (
            <EmptyState title={`No token counts in the last ${usage.days} days.`} />
          ) : null}
          {usage.agents.length > 0 ? (
            <div class="table-wrap">
              <table class="data-table">
                <caption>Tokens of the last {usage.days} days, per agent and app.</caption>
                <thead>
                  <tr>
                    <th scope="col">Agent</th>
                    <th scope="col">App</th>
                    {COLUMNS.map(([key, label]) => (
                      <th key={key} scope="col">
                        {label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {usage.agents.map((row) => (
                    <tr key={`${row.agent_id} ${row.client}`}>
                      <th scope="row" class="mono">
                        {row.agent_id}
                      </th>
                      <td data-label="App">{row.client}</td>
                      {COLUMNS.map(([key, label]) => (
                        <td key={key} data-label={label}>
                          {row[key]?.toLocaleString("en-US") ?? "unknown"}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
          {notMeasured.length > 0 ? (
            <ul>
              {notMeasured.map((agent) => (
                <li key={agent.agent_id}>
                  <span class="mono">{agent.agent_id}</span> · Not measured: {agent.reason}
                </li>
              ))}
            </ul>
          ) : null}
        </>
      ) : null}
    </section>
  );
}

export function AgentUsage({ hide }: { hide?: ReadonlySet<string> }) {
  const { id } = useProject();
  const read = useRead(`usage:${id}`, () => loadUsage(id));
  return <AgentUsageView phase={read.phase} usage={read.data} error={read.error} onRetry={read.retry} hide={hide} />;
}

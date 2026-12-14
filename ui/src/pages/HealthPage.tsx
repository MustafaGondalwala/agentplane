import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";
import { loadProjectHealth } from "../api/client";
import type { HealthAgent, HealthAlert, HealthItem, LoadPhase, ProjectHealthModel } from "../api/types";
import { useRead } from "../api/useRead";
import { AgentUsage } from "../components/AgentUsage";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { ageBetween, formatTime } from "../format";
import { useProject } from "../project-context";

/** Controller item health that is already broken; any other non-ok value is a warning. */
const DANGER_HEALTH = new Set([
  "deaf",
  "escalated",
  "unowned_paths",
  "wrong_worktree",
  "wrong_project",
  "pr_not_draft",
]);

function needsAttention(item: HealthItem): boolean {
  return item.health !== "ok";
}

function listenerTone(value: string): "ok" | "danger" | "neutral" {
  if (value === "up") return "ok";
  if (value === "down") return "danger";
  return "neutral";
}

function observedTone(value: string): "ok" | "warn" | "danger" | "neutral" {
  if (value === "active") return "ok";
  if (value === "quiet") return "warn";
  if (value === "offline") return "danger";
  return "neutral";
}

function itemHealthTone(value: string): "warn" | "danger" {
  return DANGER_HEALTH.has(value) ? "danger" : "warn";
}

function agentFindings(agent: HealthAgent, items: HealthItem[]): string {
  const fromAlerts = agent.alerts;
  const fromItems = items
    .filter((item) => item.owner === agent.agent_id && needsAttention(item))
    .map((item) => item.health);
  const all = [...new Set([...fromAlerts, ...fromItems])];
  return all.length === 0 ? "—" : all.join(", ");
}

export function HealthView({
  projectName,
  phase,
  model,
  error,
  asOf,
  onRetry,
  tokenUse,
}: {
  projectName: string;
  phase: LoadPhase;
  model: ProjectHealthModel | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  /** The token section, told which agents this page is hiding. */
  tokenUse?: (hide: ReadonlySet<string>) => ComponentChildren;
}) {
  const agents = model?.agents ?? [];
  const [showAll, setShowAll] = useState(false);
  const hidden = agents.filter((agent) => agent.hidden).length;
  const listed = showAll ? agents : agents.filter((agent) => !agent.hidden);
  const notListed = new Set(agents.filter((agent) => !listed.includes(agent)).map((agent) => agent.agent_id));
  const items = model?.items ?? [];
  const alerts = model?.alerts ?? [];
  const findings = items.filter(needsAttention);
  const now = Date.now();

  return (
    <div class="stack">
      <h1 class="page-title">{projectName} · Health</h1>
      <p class="lede">
        Controller table from project health: declared status, observed activity, listener, current tool,
        inbox count, and the items the controller says need attention. Open alerts only (E1).
      </p>
      {model?.lease ? (
        <p class="muted">
          Lease held by {model.lease.owner} until {formatTime(model.lease.expires_at)}.
        </p>
      ) : null}

      {phase === "loading" && !model ? <LoadingState label="Loading health…" /> : null}
      {phase === "error" ? (
        <ErrorState
          title="Could not load project health."
          message={error}
          asOf={asOf}
          onRetry={onRetry}
        />
      ) : null}

      {model && agents.length === 0 ? (
        <EmptyState title="No agents are registered in this project yet." />
      ) : null}

      {agents.length > 0 ? (
        <section aria-labelledby="health-agents-heading">
          <h2 id="health-agents-heading">Controller</h2>
          {hidden > 0 ? (
            <button type="button" class="btn btn--ghost" aria-pressed={showAll} onClick={() => setShowAll(!showAll)}>
              {showAll ? `Hide old agents (${hidden})` : `Show all (${hidden} hidden)`}
            </button>
          ) : null}
          <div class="table-wrap">
            <table class="data-table">
              <caption>
                Declared status is set by the agent. Observed activity comes from the monitor. Listener is up
                or down. Inbox is a count.
              </caption>
              <thead>
                <tr>
                  <th scope="col">Agent</th>
                  <th scope="col">Declared</th>
                  <th scope="col">Observed</th>
                  <th scope="col">Listener</th>
                  <th scope="col">Current tool</th>
                  <th scope="col">Inbox</th>
                  <th scope="col">Findings</th>
                  <th scope="col">Heavy</th>
                </tr>
              </thead>
              <tbody>
                {listed.map((agent) => (
                  <tr key={agent.agent_id}>
                    <th scope="row">
                      <span class="mono">{agent.agent_id}</span>
                      {agent.tier ? <span class="muted"> · {agent.tier}</span> : null}
                    </th>
                    <td data-label="Declared">{agent.declared_status}</td>
                    <td data-label="Observed">
                      <StatusPill tone={observedTone(agent.observed_activity)}>
                        {agent.observed_activity}
                      </StatusPill>
                    </td>
                    <td data-label="Listener">
                      <StatusPill tone={listenerTone(agent.listener)}>{agent.listener}</StatusPill>
                    </td>
                    <td data-label="Current tool">
                      {agent.last_tool
                        ? `${agent.last_tool} · ${ageBetween(agent.tool_started_at, now)}`
                        : "—"}
                    </td>
                    <td data-label="Inbox">{agent.inbox}</td>
                    <td data-label="Findings">{agentFindings(agent, items)}</td>
                    <td data-label="Heavy">{agent.heavy_job ? "heavy" : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      <section aria-labelledby="health-findings-heading">
        <h2 id="health-findings-heading">Items needing attention</h2>
        {model && findings.length === 0 ? (
          <EmptyState title="Nothing needs attention." />
        ) : null}
        {findings.length > 0 ? (
          <div class="table-wrap">
            <table class="data-table">
              <caption>Every controller item whose health is not ok.</caption>
              <thead>
                <tr>
                  <th scope="col">Item</th>
                  <th scope="col">Kind</th>
                  <th scope="col">Owner</th>
                  <th scope="col">Health</th>
                  <th scope="col">ETA</th>
                  <th scope="col">Next step</th>
                </tr>
              </thead>
              <tbody>
                {findings.map((item) => (
                  <tr key={item.item_id}>
                    <th scope="row" class="mono">
                      {item.item_id}
                    </th>
                    <td data-label="Kind">{item.kind}</td>
                    <td data-label="Owner">{item.owner || "—"}</td>
                    <td data-label="Health">
                      <StatusPill tone={itemHealthTone(item.health)}>{item.health}</StatusPill>
                    </td>
                    <td data-label="ETA">{item.eta_at ? formatTime(item.eta_at) : "—"}</td>
                    <td data-label="Next step">
                      {item.next_step || "—"}
                      {item.details ? <p class="muted">{item.details}</p> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>

      <section aria-labelledby="health-alerts-heading">
        <h2 id="health-alerts-heading">Open alerts</h2>
        <p class="muted">E1 returns open alerts only. Cleared alerts stay in the database and are not listed.</p>
        {model && alerts.length === 0 ? <EmptyState title="No open alerts." /> : null}
        {alerts.length > 0 ? <AlertList alerts={alerts} /> : null}
      </section>
      {tokenUse?.(notListed)}
    </div>
  );
}

function AlertList({ alerts }: { alerts: HealthAlert[] }) {
  return (
    <div class="table-wrap">
      <table class="data-table">
        <caption>Open alerts</caption>
        <thead>
          <tr>
            <th scope="col">Id</th>
            <th scope="col">Agent</th>
            <th scope="col">Rule</th>
            <th scope="col">Detail</th>
            <th scope="col">Opened</th>
          </tr>
        </thead>
        <tbody>
          {alerts.map((alert) => (
            <tr key={alert.id}>
              <th scope="row" class="mono">
                {alert.id}
              </th>
              <td data-label="Agent" class="mono">
                {alert.agent_id}
              </td>
              <td data-label="Rule">
                <StatusPill tone="warn">{alert.rule}</StatusPill>
              </td>
              <td data-label="Detail">{alert.detail}</td>
              <td data-label="Opened">{formatTime(alert.opened_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function HealthPage() {
  const { id, name } = useProject();
  const read = useRead(
    `project-health:${id}`,
    () => loadProjectHealth(id, name),
    (model) => model.generated_at || model.as_of,
  );
  return (
    <div class="stack">
      <HealthView
        projectName={name}
        phase={read.phase}
        model={read.data}
        error={read.error}
        asOf={read.asOf ? formatTime(read.asOf) : null}
        onRetry={read.retry}
        tokenUse={(hide) => <AgentUsage hide={hide} />}
      />
    </div>
  );
}

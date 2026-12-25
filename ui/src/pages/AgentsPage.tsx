import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";
import { controllerAction, loadController, loadTasks, removeAgents } from "../api/client";
import type { ControllerModel, ControllerRow, LoadPhase, TaskCard } from "../api/types";
import { useRead } from "../api/useRead";
import { AddAgent } from "../components/AddAgent";
import { AgentUsage } from "../components/AgentUsage";
import { Dialog } from "../components/Dialog";
import { PageHeader } from "../components/PageHeader";
import { ProtectedFiles } from "../components/ProtectedFiles";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { ageBetween, formatTime, requestId } from "../format";
import { agentsSentence, groupAgents, waitsOnlyForYou, type AgentEntry, type AgentGroup } from "../model/agents";
import { useProject } from "../project-context";
import "../styles/agents.css";

export type AgentAction = "nudge" | "alert" | "escalate" | "quarantine" | "release" | "remove" | "remove-old";

const PILLS: Record<string, { tone: "info" | "warn" | "neutral"; word: string }> = {
  waiting: { tone: "info", word: "Waiting" },
  "not reachable": { tone: "warn", word: "Not reachable" },
  gone: { tone: "neutral", word: "Gone" },
};

/** The actions that ask first, with the words of the question. */
const ASKS: Partial<Record<AgentAction, { title: (who: string) => string; about: string; note: "required" | "none" }>> = {
  escalate: { title: (who) => `Escalate ${who}`, about: "Send it to the next actor.", note: "required" },
  quarantine: { title: (who) => `Quarantine ${who}`, about: "It receives no new task until released.", note: "required" },
  release: { title: (who) => `Release ${who}`, about: "It can receive tasks again.", note: "required" },
  remove: { title: (who) => `Remove ${who}`, about: "Tasks, threads and events stay readable. This cannot be undone.", note: "none" },
  "remove-old": {
    title: () => "Remove all old agents",
    about: "Tasks, threads and events stay readable. This cannot be undone.",
    note: "none",
  },
};

/** A busy row says when the agent last did something; its group already says it is working. */
function lastActive(iso: string | null): string {
  return iso ? `active ${ageBetween(iso)} ago` : "";
}

function AgentRow({
  found,
  onAsk,
  onNow,
}: {
  found: AgentEntry;
  onAsk: (action: AgentAction, agentId: string) => void;
  onNow: (action: AgentAction, agentId: string) => void;
}) {
  const row = found.row;
  const id = row.agent_id;
  const status = row.agent_status ?? "unknown";
  const waitsForYou = waitsOnlyForYou(found);
  const warnings = waitsForYou
    ? row.violations.filter((item) => item.rule !== "deaf" && item.rule !== "stale")
    : row.violations;
  const nudged = row.nudge?.next_allowed_at != null && Date.parse(row.nudge.next_allowed_at) > Date.now();
  const button = (label: string, action: AgentAction, ask: boolean, disabled = false) => (
    <button type="button" class="btn" disabled={disabled} onClick={() => (ask ? onAsk : onNow)(action, id)}>
      {label}
    </button>
  );
  return (
    <li class="agents-row">
      <details>
        <summary>
          <span class="agents-name">{id}</span>
          <span class="agents-about">
            {row.tier === "master" ? "the master · " : ""}
            {found.line}
          </span>
          {row.quarantined ? <StatusPill tone="danger">quarantined</StatusPill> : null}
          {warnings.length > 0 ? (
            <StatusPill tone="warn">
              {warnings.length === 1 ? "1 warning" : `${warnings.length} warnings`}
            </StatusPill>
          ) : null}
          {status === "working" ? (
            <span class="agents-about agents-seen">{lastActive(row.last_activity_at)}</span>
          ) : waitsForYou ? null : (
            <StatusPill tone={PILLS[status]?.tone ?? "neutral"}>{PILLS[status]?.word ?? status}</StatusPill>
          )}
        </summary>
        <div class="agents-detail">
          <p class="muted">
            {[row.role, row.tier].filter(Boolean).join(" · ")} · listener {row.listener.state}
            {row.current_tool ? ` · ${row.current_tool.name}` : ""} · {row.inbox.count} waiting for it
          </p>
          {warnings.map((item) => (
            <p key={item.rule}>▲ {item.text || item.rule}</p>
          ))}
          {row.mismatch_text ? <p class="muted">{row.mismatch_text}</p> : null}
          {row.listener.state === "up" ? null : (
            <p class="muted">
              To bring it back, run in its chat: <code class="mono">agentplane --as {id} listen</code>
            </p>
          )}
          <div class="cluster">
            {button(
              nudged && row.nudge?.last_sent_at ? `nudged ${formatTime(row.nudge.last_sent_at)}` : "Nudge",
              "nudge",
              false,
              nudged,
            )}
            {button("Alert", "alert", false)}
            {button("Escalate", "escalate", true)}
            {row.quarantined ? button("Release", "release", true) : button("Quarantine", "quarantine", true)}
            {row.hidden ? button("Remove", "remove", true) : null}
          </div>
        </div>
      </details>
    </li>
  );
}

function Group({
  group,
  children,
}: {
  group: AgentGroup;
  children: ComponentChildren;
}) {
  const title = `${group.title} (${group.agents.length})`;
  if (group.folded) {
    return (
      <details class="agents-card">
        <summary>{title}</summary>
        <p class="muted">{group.about}</p>
        {children}
      </details>
    );
  }
  return (
    <section class="agents-card">
      <h2>{title}</h2>
      <p class="muted">{group.about}</p>
      {children}
    </section>
  );
}

export function AgentsView({
  phase,
  model,
  tasks,
  error,
  onRetry,
  onAction,
  tasksPhase = "ready",
  tasksError = null,
  onRetryTasks,
}: {
  phase: LoadPhase;
  model: ControllerModel | null;
  tasks: TaskCard[] | null;
  error: string | null;
  onRetry: () => void;
  onAction: (action: AgentAction, agentId: string, note: string, to?: "master" | "human") => Promise<void>;
  tasksPhase?: LoadPhase;
  tasksError?: string | null;
  onRetryTasks?: () => void;
}) {
  const [asked, setAsked] = useState<{ action: AgentAction; agentId: string } | null>(null);
  const [to, setTo] = useState<"master" | "human">("master");
  const [failed, setFailed] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const rows: ControllerRow[] = model?.rows ?? [];
  const taskList = tasks ?? [];
  const tasksKnown = tasks !== null;
  const groups = groupAgents(rows, taskList, Date.now(), tasksKnown);
  const alerts = groups
    .flatMap((group) => group.agents)
    .reduce((sum, found) => {
      if (found.row.hidden) return sum;
      const warnings = waitsOnlyForYou(found)
        ? found.row.violations.filter((item) => item.rule !== "deaf" && item.rule !== "stale")
        : found.row.violations;
      return sum + warnings.length;
    }, 0);
  const top = tasksKnown
    ? agentsSentence(groups, alerts)
    : { sentence: "This is who works on this project.", action: "" };
  const clashes = rows.filter((row) => row.name_clash_at);
  const question = asked ? ASKS[asked.action] : undefined;
  const waiting =
    (phase === "loading" && !model) || (tasks === null && tasksPhase === "loading" && model !== null);

  async function run(action: AgentAction, agentId: string, note: string) {
    setFailed(null);
    setNotice(null);
    try {
      await onAction(action, agentId, note, action === "escalate" ? to : undefined);
      setNotice(action === "remove-old" ? "Removed the old agents." : `Done: ${action} ${agentId}.`);
      setAsked(null);
    } catch (err) {
      setFailed(err instanceof Error ? err.message : "The action failed.");
    }
  }

  return (
    <>
      <PageHeader
        title="Agents"
        sentence={model && rows.length > 0 && !waiting ? top.sentence : "This is who works on this project."}
        {...(model && rows.length > 0 && !waiting && top.action ? { hint: top.action } : {})}
      />
      {waiting ? <LoadingState label="Loading agents…" /> : null}
      {phase === "error" ? (
        <ErrorState title="Could not load the agents." message={error} onRetry={onRetry} />
      ) : null}
      {tasksPhase === "error" ? (
        <ErrorState
          title="Could not load the tasks."
          message={tasksError}
          {...(onRetryTasks ? { onRetry: onRetryTasks } : {})}
        />
      ) : null}
      {model && rows.length === 0 && !waiting ? (
        <EmptyState title="No agent has joined this project yet. Add the first one below." />
      ) : null}
      {notice ? <p role="status">{notice}</p> : null}
      {failed && !question ? (
        <p class="banner banner--danger" role="alert">
          ▲ {failed}
        </p>
      ) : null}
      {clashes.map((row) => (
        <div class="banner banner--warn" role="status" key={row.agent_id}>
          <p>▲ Two chats use the name {row.agent_id}. Only one gets its messages.</p>
          <p>Keep one. Tell the other chat to join again with a free name.</p>
        </div>
      ))}
      {waiting || !model ? null : groups.map((group) => (
        <Group group={group} key={group.key}>
          <ul class="agents-list">
            {group.agents.map((found) => (
              <AgentRow
                key={found.row.agent_id}
                found={found}
                onAsk={(action, agentId) => {
                  setFailed(null);
                  setAsked({ action, agentId });
                }}
                onNow={(action, agentId) => void run(action, agentId, "")}
              />
            ))}
          </ul>
          {group.key === "old" ? (
            <button
              type="button"
              class="btn btn--danger"
              onClick={() => {
                setFailed(null);
                setAsked({ action: "remove-old", agentId: "" });
              }}
            >
              Remove all old agents ({group.agents.length})
            </button>
          ) : null}
        </Group>
      ))}
      {asked && question ? (
        <Dialog
          title={question.title(asked.agentId)}
          description={question.about}
          confirmLabel={question.title(asked.agentId)}
          tone={asked.action === "escalate" ? "primary" : "danger"}
          note={question.note}
          error={failed}
          pending={false}
          onCancel={() => setAsked(null)}
          onConfirm={(note) => void run(asked.action, asked.agentId, note)}
        >
          {asked.action === "escalate" ? (
            <label class="field">
              <span>Next actor</span>
              <select value={to} onChange={(event) => setTo(event.currentTarget.value === "human" ? "human" : "master")}>
                <option value="master">master</option>
                <option value="human">you</option>
              </select>
            </label>
          ) : null}
        </Dialog>
      ) : null}
    </>
  );
}

export function AgentsPage() {
  const { id } = useProject();
  const read = useRead(`controller:${id}`, () => loadController(id));
  const tasks = useRead(`tasks:${id}`, () => loadTasks(id));

  async function act(action: AgentAction, agentId: string, note: string, to?: "master" | "human") {
    if (action === "remove" || action === "remove-old") {
      await removeAgents(id, action === "remove" ? agentId : undefined);
    } else {
      await controllerAction(id, action, { agent_id: agentId, note, request_id: requestId(), ...(to ? { to } : {}) });
    }
    read.retry();
  }

  return (
    <>
      <AgentsView
        phase={read.phase}
        model={read.data}
        tasks={tasks.data?.tasks ?? null}
        error={read.error}
        onRetry={read.retry}
        onAction={act}
        tasksPhase={tasks.phase}
        tasksError={tasks.error}
        onRetryTasks={tasks.retry}
      />
      <AddAgent />
      <details class="agents-card">
        <summary>Token use</summary>
        <AgentUsage hide={new Set((read.data?.rows ?? []).filter((row) => row.hidden).map((row) => row.agent_id))} />
      </details>
      <ProtectedFiles />
    </>
  );
}

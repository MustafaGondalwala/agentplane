import { Fragment } from "preact";
import { useState } from "preact/hooks";
import { controllerAction, loadController, removeAgents } from "../api/client";
import type { ControllerModel, ControllerRow, LoadPhase } from "../api/types";
import { useRead } from "../api/useRead";
import { Dialog } from "../components/Dialog";
import { EmptyState, ErrorState, LoadingState, StatusPill } from "../components/states";
import { ageBetween, formatDuration, formatTime, requestId } from "../format";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

function listenerLabel(row: ControllerRow): { text: string; tone: "ok" | "danger" | "neutral" } {
  if (row.listener.state === "up") return { text: "up", tone: "ok" };
  if (row.listener.state === "down") return { text: "down", tone: "danger" };
  return { text: "none", tone: "neutral" };
}

function observedTone(value: string): "ok" | "warn" | "danger" | "neutral" {
  if (value === "active") return "ok";
  if (value === "quiet") return "warn";
  if (value === "offline") return "danger";
  return "neutral";
}

function etaText(row: ControllerRow): string {
  if (!row.eta) return "—";
  if (row.eta.late_by_s > 0) return `ETA passed ${formatDuration(row.eta.late_by_s)}`;
  return formatTime(row.eta.eta_at);
}

export function ListenersView({
  projectName,
  phase,
  model,
  error,
  asOf,
  onRetry,
  actionsDisabledReason,
  onNudge,
  onAlert,
  onEscalate,
  onQuarantine,
  onRelease,
  onRemove,
  onRemoveOld,
}: {
  projectName: string;
  phase: LoadPhase;
  model: ControllerModel | null;
  error: string | null;
  asOf: string | null;
  onRetry: () => void;
  actionsDisabledReason: string | null;
  onNudge: (agentId: string) => Promise<void>;
  onAlert: (agentId: string) => Promise<void>;
  onEscalate: (agentId: string, to: "master" | "human", note: string) => Promise<void>;
  onQuarantine: (agentId: string, note: string) => Promise<void>;
  onRelease: (agentId: string, note: string) => Promise<void>;
  onRemove?: (agentId: string) => Promise<void>;
  onRemoveOld?: () => Promise<void>;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [dialog, setDialog] = useState<
    | { kind: "escalate" | "quarantine" | "release"; agentId: string }
    | null
  >(null);
  const [escalateTo, setEscalateTo] = useState<"master" | "human">("master");
  const [actionError, setActionError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const all = model?.rows ?? [];
  const [showAll, setShowAll] = useState(false);
  const [removal, setRemoval] = useState<{ agentId: string | null } | null>(null);
  const hidden = all.filter((row) => row.hidden).length;
  const rows = showAll ? all : all.filter((row) => !row.hidden);
  const now = Date.now();

  async function run(label: string, work: () => Promise<void>) {
    setActionError(null);
    try {
      await work();
      setNotice(label);
      setDialog(null);
      setRemoval(null);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "The action failed.");
    }
  }

  return (
    <>
      <PageHeader
        title="Listeners"
        sentence="This shows which agents are listening for messages."
        hint="You can nudge or release one that is quiet."
      />
      {model?.summary.stale ? (
        <p class="banner banner--warn" role="status">
          ▲ stale: last reconcile {formatTime(model.summary.last_reconcile_at)}. Actions stay available, and this state may be out of date.
        </p>
      ) : model ? (
        <p class="muted">
          Violations ({model.summary.violations}).{" "}
          {model.summary.violations === 0 ? "No agent breaks its rules; notes may still show." : "Rule violations are listed in the table."}{" "}
          Reload the page to refresh.
        </p>
      ) : null}
      {actionsDisabledReason ? <p class="banner banner--danger">{actionsDisabledReason}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}
      {phase === "loading" && !model ? <LoadingState label="Loading controller state…" /> : null}
      {phase === "error" ? (
        <ErrorState
          title={error ? `Controller state unavailable (${error}).` : "Controller state unavailable."}
          message={model ? "No row was cleared." : null}
          asOf={asOf}
          onRetry={onRetry}
        />
      ) : null}
      {model && all.length === 0 ? (
        <EmptyState title="No agents are registered in this project yet. Approve the team blueprint (Settings › Onboarding), then paste join prompts." />
      ) : null}
      {hidden > 0 ? (
        <div class="cluster">
          <button type="button" class="btn btn--ghost" aria-pressed={showAll} onClick={() => setShowAll(!showAll)}>
            {showAll ? `Hide old agents (${hidden})` : `Show all (${hidden} hidden)`}
          </button>
          {onRemoveOld ? (
            <button
              type="button"
              class="btn btn--danger"
              disabled={Boolean(actionsDisabledReason)}
              onClick={() => {
                setActionError(null);
                setRemoval({ agentId: null });
              }}
            >
              Remove all old agents ({hidden})
            </button>
          ) : null}
        </div>
      ) : null}
      {rows.length > 0 ? (
        <div class="table-wrap">
          <table class="data-table">
            <caption>Listener health. Declared status, observed state, and whether the listener is up or down.</caption>
            <thead>
              <tr>
                <th scope="col">Agent</th>
                <th scope="col">Listener</th>
                <th scope="col">Last activity</th>
                <th scope="col">Current tool</th>
                <th scope="col">Declared</th>
                <th scope="col">Observed</th>
                <th scope="col">Heavy</th>
                <th scope="col">Inbox</th>
                <th scope="col">Rules violated</th>
                <th scope="col">ETA</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const listener = listenerLabel(row);
                const open = openId === row.agent_id;
                const nudgeBlocked =
                  row.nudge?.next_allowed_at != null && Date.parse(row.nudge.next_allowed_at) > now;
                return (
                  <Fragment key={row.agent_id}>
                    <tr>
                      <th scope="row">
                        <button
                          type="button"
                          class="btn btn--ghost"
                          aria-expanded={open}
                          onClick={() => setOpenId(open ? null : row.agent_id)}
                        >
                          {open ? "▾" : "▸"} {row.agent_id}
                        </button>
                        {row.quarantined ? <StatusPill tone="danger">quarantined</StatusPill> : null}
                        {row.mismatch_text ? <p class="muted">{row.mismatch_text}</p> : null}
                      </th>
                      <td data-label="Listener">
                        <StatusPill tone={listener.tone}>
                          {listener.text}
                          {row.listener.state === "down" && row.listener.since
                            ? ` since ${formatTime(row.listener.since)}`
                            : ""}
                        </StatusPill>
                      </td>
                      <td data-label="Last activity">{ageBetween(row.last_activity_at, now)}</td>
                      <td data-label="Current tool">
                        {row.current_tool ? `${row.current_tool.name} · ${ageBetween(row.current_tool.started_at, now)}` : "—"}
                      </td>
                      <td data-label="Declared">{row.declared_status}</td>
                      <td data-label="Observed">
                        <StatusPill tone={observedTone(row.observed_state)}>{row.observed_state}</StatusPill>
                      </td>
                      <td data-label="Heavy">{row.heavy_job ? "heavy" : "—"}</td>
                      <td data-label="Inbox">
                        {row.inbox.oldest_at === null
                          ? row.inbox.count
                          : `${row.inbox.count} · ${ageBetween(row.inbox.oldest_at, now)}`}
                      </td>
                      <td data-label="Rules violated">
                        {row.violations.length === 0 ? "—" : row.violations.map((item) => item.rule).join(", ")}
                      </td>
                      <td data-label="ETA">{etaText(row)}</td>
                      <td data-label="Actions">
                        <div class="cluster">
                          <button
                            type="button"
                            class="btn"
                            disabled={Boolean(actionsDisabledReason) || nudgeBlocked}
                            onClick={() =>
                              void run(`Nudged ${row.agent_id}.`, () => onNudge(row.agent_id))
                            }
                          >
                            {nudgeBlocked && row.nudge?.last_sent_at
                              ? `nudged ${formatTime(row.nudge.last_sent_at)}`
                              : "Nudge"}
                          </button>
                          <button
                            type="button"
                            class="btn"
                            disabled={Boolean(actionsDisabledReason)}
                            onClick={() => void run(`Alerted ${row.agent_id}.`, () => onAlert(row.agent_id))}
                          >
                            Alert
                          </button>
                          <button
                            type="button"
                            class="btn"
                            disabled={Boolean(actionsDisabledReason)}
                            onClick={() => {
                              setActionError(null);
                              setDialog({ kind: "escalate", agentId: row.agent_id });
                            }}
                          >
                            Escalate
                          </button>
                          {row.quarantined ? (
                            <button
                              type="button"
                              class="btn"
                              disabled={Boolean(actionsDisabledReason)}
                              onClick={() => {
                                setActionError(null);
                                setDialog({ kind: "release", agentId: row.agent_id });
                              }}
                            >
                              Release {row.agent_id}
                            </button>
                          ) : (
                            <button
                              type="button"
                              class="btn btn--danger"
                              disabled={Boolean(actionsDisabledReason)}
                              onClick={() => {
                                setActionError(null);
                                setDialog({ kind: "quarantine", agentId: row.agent_id });
                              }}
                            >
                              Quarantine {row.agent_id}
                            </button>
                          )}
                          {row.hidden && onRemove ? (
                            <button
                              type="button"
                              class="btn btn--danger"
                              disabled={Boolean(actionsDisabledReason)}
                              onClick={() => {
                                setActionError(null);
                                setRemoval({ agentId: row.agent_id });
                              }}
                            >
                              Remove {row.agent_id}
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                    {open ? (
                      <tr>
                        <td colSpan={11}>
                          <p>
                            {row.agent_id}
                            {row.role ? ` · ${row.role}` : ""}
                            {row.tier ? ` · ${row.tier}` : ""} · listener {listener.text}
                            {row.listener.since ? ` since ${formatTime(row.listener.since)}` : ""} · declared{" "}
                            {row.declared_status} · observed {row.observed_state}
                          </p>
                          <h3>Violations</h3>
                          {row.violations.length === 0 ? <p>No rule is violated.</p> : null}
                          <ul>
                            {row.violations.map((item) => (
                              <li key={item.rule}>
                                ▲ {item.rule}. {item.text}
                                {item.threshold
                                  ? ` Threshold ${item.threshold}, from ${item.threshold_source === "settings" ? "settings" : "the origin default"}.`
                                  : ""}
                              </li>
                            ))}
                          </ul>
                          <p>Restart hint: run agentplane --as {row.agent_id} listen</p>
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
      {removal ? (
        <Dialog
          title={removal.agentId ? `Remove ${removal.agentId}` : "Remove all old agents"}
          description={`Removes ${removal.agentId ?? `${hidden} old agent(s)`} from ${projectName}. Tasks, threads and events stay readable. This cannot be undone.`}
          confirmLabel={removal.agentId ? `Remove ${removal.agentId}` : `Remove ${hidden} agent(s)`}
          tone="danger"
          note="none"
          error={actionError}
          pending={false}
          onCancel={() => setRemoval(null)}
          onConfirm={() => {
            const agentId = removal.agentId;
            if (agentId) {
              void run(`Removed ${agentId}.`, async () => onRemove?.(agentId));
              return;
            }
            void run("Removed the old agents.", async () => onRemoveOld?.());
          }}
        />
      ) : null}
      {dialog ? (
        <Dialog
          title={
            dialog.kind === "escalate"
              ? `Escalate ${dialog.agentId}`
              : dialog.kind === "quarantine"
                ? `Quarantine ${dialog.agentId}`
                : `Release ${dialog.agentId}`
          }
          description={
            dialog.kind === "escalate"
              ? `Send ${dialog.agentId} to the next actor. Cancel leaves the row unchanged.`
              : dialog.kind === "quarantine"
                ? `Quarantine stops ${dialog.agentId} receiving new tasks in ${projectName}.`
                : `Release restores ${dialog.agentId} in ${projectName}.`
          }
          confirmLabel={
            dialog.kind === "escalate"
              ? `Escalate ${dialog.agentId}`
              : dialog.kind === "quarantine"
                ? `Quarantine ${dialog.agentId}`
                : `Release ${dialog.agentId}`
          }
          tone={dialog.kind === "escalate" ? "primary" : "danger"}
          note="required"
          error={actionError}
          pending={false}
          onCancel={() => setDialog(null)}
          onConfirm={(note) => {
            if (dialog.kind === "escalate") {
              void run(`Escalated ${dialog.agentId}.`, () => onEscalate(dialog.agentId, escalateTo, note));
              return;
            }
            if (dialog.kind === "quarantine") {
              void run(`Quarantined ${dialog.agentId}.`, () => onQuarantine(dialog.agentId, note));
              return;
            }
            void run(`Released ${dialog.agentId}.`, () => onRelease(dialog.agentId, note));
          }}
        >
          {dialog.kind === "escalate" ? (
            <label class="field">
              <span>Next actor</span>
              <select
                value={escalateTo}
                onChange={(event) => setEscalateTo(event.currentTarget.value === "human" ? "human" : "master")}
              >
                <option value="master">master</option>
                <option value="human">human</option>
              </select>
            </label>
          ) : null}
        </Dialog>
      ) : null}
    </>
  );
}

export function ListenersPage({ actionsDisabledReason = null }: { actionsDisabledReason?: string | null }) {
  const { id, name } = useProject();
  const read = useRead(`controller:${id}`, () => loadController(id), (model) => model.as_of || model.summary.last_reconcile_at);
  const [rows, setRows] = useState<ControllerRow[] | null>(null);
  const model = read.data
    ? { ...read.data, rows: rows ?? read.data.rows }
    : null;

  async function apply(agentId: string, action: "nudge" | "alert" | "escalate" | "quarantine" | "release", note: string, to?: "master" | "human") {
    const idStamp = requestId();
    const next = await controllerAction(id, action, {
      agent_id: agentId,
      note,
      request_id: idStamp,
      ...(to ? { to } : {}),
    });
    if (next && read.data) {
      const base = rows ?? read.data.rows;
      setRows(base.map((row) => (row.agent_id === agentId ? next : row)));
    } else {
      read.retry();
    }
  }

  async function remove(agentId?: string) {
    await removeAgents(id, agentId);
    setRows(null);
    read.retry();
  }

  return (
    <ListenersView
      projectName={name}
      phase={read.phase}
      model={model}
      error={read.error}
      asOf={read.asOf ? formatTime(read.asOf) : null}
      onRetry={() => {
        setRows(null);
        read.retry();
      }}
      actionsDisabledReason={actionsDisabledReason}
      onNudge={(agentId) => apply(agentId, "nudge", "")}
      onAlert={(agentId) => apply(agentId, "alert", "")}
      onEscalate={(agentId, to, note) => apply(agentId, "escalate", note, to)}
      onQuarantine={(agentId, note) => apply(agentId, "quarantine", note)}
      onRelease={(agentId, note) => apply(agentId, "release", note)}
      onRemove={remove}
      onRemoveOld={() => remove()}
    />
  );
}

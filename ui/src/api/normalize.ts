import { ageBetween } from "../format";
import type {
  MasterDidItem,
  AgentListItem,
  JoinView,
  AttentionItem,
  InProgressItem,
  StuckItem,
  AttentionKind,
  CiStatus,
  Concern,
  ControllerModel,
  ControllerRow,
  CoordinationSummary,
  DaemonStatus,
  DeclaredStatus,
  GateDecisionRecord,
  GateItem,
  HealthAgent,
  HealthAlert,
  HealthItem,
  HealthItemKind,
  HealthLease,
  HomeModel,
  KnowledgeCandidate,
  KnowledgeEntry,
  KnowledgeEvidence,
  KnowledgeKind,
  KnowledgeModel,
  ProtectedList,
  KnowledgeStatus,
  LessonsModel,
  ListenerState,
  ObservedState,
  PlanValidation,
  PrState,
  ProjectHealthModel,
  ProjectSummary,
  PullRequestRecord,
  PullRequestRecords,
  QaVerdict,
  RuleViolation,
  Severity,
  TaskCard,
  TaskDetail,
  TaskUsage,
  UsageReport,
  AgentUsageRow,
  TaskPlan,
  TaskState,
  ThreadDetail,
  ThreadKind,
  ThreadMessage,
  ThreadStatus,
  ThreadSummary,
  ThresholdSource,
  TicketDetail,
  TicketState,
  TicketSummary,
  TimelineEntry,
  EarlierWork,
  PlanParts,
  ReviewRecord,
  WorkSize,
  Delivered,
  WorkCheck,
  TaskFile,
  TaskFilePreview,
  TaskFiles,
} from "./types";

const HEALTH_ITEM_KINDS: readonly HealthItemKind[] = ["agent", "thread", "ticket", "task", "gate"];
const KNOWLEDGE_STATUSES: readonly KnowledgeStatus[] = [
  "proposed",
  "active",
  "needs_review",
  "superseded",
];
const KNOWLEDGE_KINDS: readonly KnowledgeKind[] = [
  "gotcha",
  "invariant",
  "decision",
  "contract",
  "benchmark",
];

const THREAD_STATUSES: readonly ThreadStatus[] = ["open", "answered", "escalated", "closed"];
const TICKET_STATES: readonly TicketState[] = [
  "reported",
  "triaged",
  "deferred",
  "assigned",
  "fixing",
  "fixed",
  "verified",
  "closed",
  "rejected",
  "duplicate",
];
const TASK_STATES: readonly TaskState[] = [
  "intake",
  "assigned",
  "planning",
  "plan_review",
  "in_progress",
  "in_review",
  "final_gate",
  "done",
  "blocked",
  "cancelled",
];

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function str(value: unknown, fallback = ""): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return fallback;
}

function strOrNull(value: unknown): string | null {
  const text = str(value);
  return text.length > 0 ? text : null;
}

function numOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function arr(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function asRows(value: unknown): Record<string, unknown>[] {
  return arr(value).filter(isRecord);
}

export function projectIdOf(body: Record<string, unknown>): string | null {
  const project = body.project;
  if (typeof project === "string" && project.length > 0 && project !== "null") return project;
  if (isRecord(project)) return strOrNull(project.id);
  return null;
}

export function projectNameOf(body: Record<string, unknown>): string | null {
  const project = body.project;
  if (isRecord(project)) return strOrNull(project.name);
  return null;
}

function meta(body: Record<string, unknown>): {
  as_of: string;
  seq: number;
  project_id: string | null;
  project_name: string | null;
} {
  return {
    as_of: str(body.as_of, str(body.generated_at)),
    seq: numOrNull(body.seq) ?? 0,
    project_id: projectIdOf(body),
    project_name: projectNameOf(body),
  };
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return typeof value === "string" && (allowed as readonly string[]).includes(value)
    ? (value as T)
    : fallback;
}

export function gateNumber(value: unknown): 1 | 2 | null {
  if (value === 1 || value === "1" || value === "gate1" || value === "plan_approval" || value === "plan_review") {
    return 1;
  }
  if (
    value === 2 ||
    value === "2" ||
    value === "gate2" ||
    value === "final_go_ahead" ||
    value === "final_gate"
  ) {
    return 2;
  }
  return null;
}

function listenerState(value: unknown): ListenerState {
  if (value === "up" || value === "down" || value === "none") return value;
  if (value === "healthy" || value === "running") return "up";
  if (value === "offline" || value === "stopped") return "down";
  return "none";
}

function declaredStatus(value: unknown): string {
  const text = str(value);
  const known: readonly DeclaredStatus[] = ["idle", "busy", "blocked"];
  if ((known as readonly string[]).includes(text)) return text;
  return text || "idle";
}

function observedState(value: unknown): string {
  const text = str(value);
  const known: readonly ObservedState[] = ["active", "quiet", "listening", "offline"];
  if ((known as readonly string[]).includes(text)) return text;
  if (text === "busy" || text === "in_tool") return "active";
  if (text === "idle" || text === "stale") return "quiet";
  if (text === "unknown") return "offline";
  return text || "offline";
}

export function mapProject(row: Record<string, unknown>): ProjectSummary {
  return {
    id: str(row.id),
    name: str(row.name, str(row.id)),
    repo_label: str(row.repo_label, str(row.repo_path)),
    ...(typeof row.has_master === "boolean" ? { has_master: row.has_master } : {}),
    ...(typeof row.indexed === "boolean" ? { indexed: row.indexed } : {}),
    tickets_open: numOrNull(row.tickets_open),
    threads_open: numOrNull(row.threads_open),
    open_tasks: numOrNull(row.open_tasks),
    pending_gates: numOrNull(row.pending_gates),
    agents_active: numOrNull(row.agents_active),
    agents_total: numOrNull(row.agents_total),
    listeners_up: numOrNull(row.listeners_up),
    listeners_total: numOrNull(row.listeners_total),
    agents_hidden: numOrNull(row.agents_hidden) ?? 0,
    last_activity_at: strOrNull(row.last_activity_at),
    readable: row.readable !== false,
    unreadable_step: str(row.unreadable_step),
    master_permission:
      row.master_permission === "off" ||
      row.master_permission === "approve" ||
      row.master_permission === "approve_and_merge"
        ? row.master_permission
        : null,
    master_did: asRows(row.master_did).map(
      (item): MasterDidItem => ({
        gate_id: str(item.gate_id),
        task_id: str(item.task_id),
        project: str(item.project),
        title: str(item.title, str(item.task_id)),
        what: item.what === "plan" ? "plan" : item.what === "merge" ? "merge" : "result",
        by: str(item.by),
        at: str(item.at),
        sent_back: item.sent_back === true,
        can_send_back: item.can_send_back === true,
        ...(typeof item.revert_note === "string" && item.revert_note
          ? { revert_note: item.revert_note }
          : {}),
        ...(typeof item.files === "number" ? { files: item.files } : {}),
        ...(item.reviewed_by ? { reviewed_by: str(item.reviewed_by) } : {}),
        ...(item.tested_by ? { tested_by: str(item.tested_by) } : {}),
      }),
    ),
  };
}

export function normalizeProjectList(body: unknown): ProjectSummary[] {
  const row = isRecord(body) ? body : {};
  return asRows(row.projects)
    .map(mapProject)
    .filter((project) => project.id.length > 0);
}

export function normalizeProject(body: unknown, fallbackId: string): ProjectSummary {
  const row = isRecord(body) ? body : {};
  const record = isRecord(row.record) ? row.record : row;
  const metaName = projectNameOf(row);
  const metaId = projectIdOf(row);
  return mapProject({
    ...record,
    id: str(record.id, metaId ?? fallbackId),
    name: str(record.name, metaName ?? str(record.id, fallbackId)),
  });
}

function mapAttention(row: Record<string, unknown>): AttentionItem | null {
  const id = str(row.id);
  if (!id) return null;
  const kind = oneOf<AttentionKind>(row.kind, ["gate", "alert", "ticket", "thread", "mismatch", "permission"], "alert");
  const severity = oneOf<Severity>(row.severity, ["blocker", "warn", "info"], "info");
  return {
    id,
    project: str(row.project),
    kind,
    severity,
    title: str(row.title, id),
    since: str(row.since),
    link: str(row.link),
    ...(row.agent_id ? { agent_id: str(row.agent_id) } : {}),
    ...(row.master_refusal ? { master_refusal: str(row.master_refusal) } : {}),
    ...(row.task_title ? { task_title: str(row.task_title) } : {}),
    ...(row.what === "plan" || row.what === "result" ? { what: row.what } : {}),
    ...(row.from ? { from: str(row.from) } : {}),
    ...(row.size === "Small" || row.size === "Big" ? { size: row.size } : {}),
    ...(row.held === true ? { held: true } : {}),
    ...(row.group === "stopped_chat" ||
    row.group === "blocked_task" ||
    row.group === "not_ready" ||
    row.group === "agent_question"
      ? { group: row.group }
      : {}),
    ...(row.note ? { note: str(row.note) } : {}),
  };
}

function mapStuck(row: Record<string, unknown>): StuckItem | null {
  const item = mapInProgress(row);
  return item === null ? null : { ...item, why: str(row.why), since: str(row.since) };
}

export function normalizeJoin(body: unknown): JoinView {
  const row = isRecord(body) ? body : {};
  const context = isRecord(row.context) ? row.context : {};
  return {
    role: str(row.role),
    agent_id: str(row.agent_id),
    module: strOrNull(row.module),
    prompt: str(row.prompt),
    warning: strOrNull(row.warning),
    context: {
      text: str(context.text),
      tokens: numOrNull(context.tokens) ?? 0,
      omitted: Array.isArray(context.omitted)
        ? context.omitted.filter((item): item is string => typeof item === "string")
        : [],
    },
  };
}

function mapInProgress(row: Record<string, unknown>): InProgressItem | null {
  const id = str(row.id);
  if (!id) return null;
  return {
    id,
    project: str(row.project),
    title: str(row.title, id),
    link: str(row.link),
  };
}

export function normalizeHealth(body: unknown): DaemonStatus {
  const row = isRecord(body) ? body : {};
  const doctorRows = asRows(row.doctor);
  const doctor =
    doctorRows.length > 0
      ? doctorRows.map((check) => ({
          check: str(check.check, "check"),
          ok: check.ok === true,
          detail: str(check.detail),
        }))
      : asRows(row.projects).map((project) => ({
          check: `database of ${str(project.id, "project")}`,
          ok: project.db_exists !== false,
          detail: str(project.name, str(project.id)),
        }));
  return {
    state: str(row.state, str(row.status, "unknown")),
    version: str(row.version, "unknown"),
    port: numOrNull(row.port),
    schema_version: numOrNull(row.schema_version),
    doctor,
  };
}

export function normalizeHome(projectsBody: unknown, healthBody: unknown | null): HomeModel {
  const projectsRow = isRecord(projectsBody) ? projectsBody : {};
  const attention = Array.isArray(projectsRow.attention)
    ? asRows(projectsRow.attention).map(mapAttention).filter((item): item is AttentionItem => item !== null)
    : isRecord(projectsRow.attention)
      ? asRows(projectsRow.attention.items).map(mapAttention).filter((item): item is AttentionItem => item !== null)
      : null;
  const coordination = isRecord(projectsRow.coordination)
    ? ({
        agents_active: numOrNull(projectsRow.coordination.agents_active),
        tickets_open: numOrNull(projectsRow.coordination.tickets_open),
        threads_open: numOrNull(projectsRow.coordination.threads_open),
      } satisfies CoordinationSummary)
    : null;
  const inProgress = asRows(projectsRow.in_progress)
    .map(mapInProgress)
    .filter((item): item is InProgressItem => item !== null);
  return {
    attention,
    not_for_you: asRows(projectsRow.not_for_you)
      .map(mapAttention)
      .filter((item): item is AttentionItem => item !== null),
    in_progress: inProgress,
    stuck: asRows(projectsRow.stuck)
      .map(mapStuck)
      .filter((item): item is StuckItem => item !== null),
    not_started: asRows(projectsRow.not_started)
      .map(mapInProgress)
      .filter((item): item is InProgressItem => item !== null),
    projects: normalizeProjectList(projectsBody),
    coordination,
    daemon: healthBody === null ? null : normalizeHealth(healthBody),
    as_of: str(projectsRow.as_of),
  };
}

function mapViolation(value: unknown): RuleViolation | null {
  if (typeof value === "string" && value.length > 0) {
    return { rule: value, text: value, threshold: "", threshold_source: "origin_default" };
  }
  if (!isRecord(value)) return null;
  const rule = str(value.rule, str(value.text));
  if (!rule) return null;
  const source: ThresholdSource = value.threshold_source === "settings" ? "settings" : "origin_default";
  return {
    rule,
    text: str(value.text, rule),
    threshold: str(value.threshold),
    threshold_source: source,
  };
}

function mapControllerRow(row: Record<string, unknown>): ControllerRow | null {
  const agentId = str(row.agent_id);
  if (!agentId) return null;
  const listenerRaw = isRecord(row.listener) ? row.listener.state : row.listener;
  const listenerSince = isRecord(row.listener) ? strOrNull(row.listener.since) : strOrNull(row.state_since);
  const tool = isRecord(row.current_tool)
    ? { name: str(row.current_tool.name), started_at: str(row.current_tool.started_at) }
    : strOrNull(row.last_tool)
      ? { name: str(row.last_tool), started_at: str(row.tool_started_at) }
      : null;
  const inbox = isRecord(row.inbox)
    ? { count: numOrNull(row.inbox.count) ?? 0, oldest_at: strOrNull(row.inbox.oldest_at) }
    : { count: numOrNull(row.inbox) ?? 0, oldest_at: null };
  const eta = isRecord(row.eta)
    ? {
        owed_item_id: str(row.eta.owed_item_id),
        eta_at: str(row.eta.eta_at),
        late_by_s: numOrNull(row.eta.late_by_s) ?? 0,
      }
    : null;
  const nudge = isRecord(row.nudge)
    ? { last_sent_at: strOrNull(row.nudge.last_sent_at), next_allowed_at: strOrNull(row.nudge.next_allowed_at) }
    : null;
  return {
    agent_id: agentId,
    hidden: row.hidden === true,
    role: str(row.role),
    tier: str(row.tier),
    listener: { state: listenerState(listenerRaw), since: listenerSince },
    last_activity_at: strOrNull(row.last_activity_at) ?? strOrNull(row.last_event_at),
    current_tool: tool && tool.name ? tool : null,
    declared_status: declaredStatus(row.declared_status ?? row.status),
    observed_state: observedState(row.observed_state ?? row.observed_activity),
    mismatch_text: strOrNull(row.mismatch_text),
    heavy_job: row.heavy_job === true,
    inbox,
    eta,
    nudge,
    quarantined: row.quarantined === true,
    violations: mergeViolations(row),
    agent_status: str(row.agent_status, "unknown"),
    name_clash_at: strOrNull(row.name_clash_at),
  };
}

function mergeViolations(row: Record<string, unknown>): RuleViolation[] {
  const direct = arr(row.violations).map(mapViolation).filter((item): item is RuleViolation => item !== null);
  const seen = new Set(direct.map((item) => item.rule));
  for (const extra of arr(row.alerts).map(mapViolation)) {
    if (extra && !seen.has(extra.rule)) {
      seen.add(extra.rule);
      direct.push(extra);
    }
  }
  return direct;
}

export function normalizeController(body: unknown, now = Date.now()): ControllerModel {
  const row = isRecord(body) ? body : {};
  const nested = isRecord(row.controller) ? row.controller : row;
  const source = Array.isArray(nested.rows)
    ? nested.rows
    : Array.isArray(nested.agents)
      ? nested.agents
      : row.agents;
  let rows = asRows(source).map(mapControllerRow).filter((item): item is ControllerRow => item !== null);
  const sharedAlerts = asRows(nested.alerts ?? row.alerts);
  if (sharedAlerts.length > 0) {
    rows = rows.map((agent) => {
      const extra = sharedAlerts
        .filter((alert) => str(alert.agent_id) === agent.agent_id)
        .map(mapViolation)
        .filter((item): item is RuleViolation => item !== null)
        .filter((item) => !agent.violations.some((have) => have.rule === item.rule));
      return extra.length > 0 ? { ...agent, violations: [...agent.violations, ...extra] } : agent;
    });
  }
  const summaryRow = isRecord(nested.summary) ? nested.summary : isRecord(row.summary) ? row.summary : null;
  const last = summaryRow ? strOrNull(summaryRow.last_reconcile_at) : strOrNull(nested.generated_at);
  const staleFromClock = last ? now - Date.parse(last) > 30_000 : false;
  return {
    ...meta(row),
    as_of: str(row.as_of, str(nested.generated_at, str(row.generated_at))),
    rows,
    summary: {
      violations: summaryRow ? (numOrNull(summaryRow.violations) ?? 0) : rows.reduce((sum, item) => sum + item.violations.length, 0),
      quarantined: summaryRow
        ? (numOrNull(summaryRow.quarantined) ?? 0)
        : rows.filter((item) => item.quarantined).length,
      last_reconcile_at: last,
      stale: summaryRow ? summaryRow.stale === true || staleFromClock : staleFromClock,
    },
  };
}

/** The controller sends item details as an object such as `{paths, rule}`; show it as text. */
function detailsText(value: unknown): string | null {
  if (!isRecord(value)) return strOrNull(value);
  const parts = Object.entries(value)
    .filter(([key]) => key !== "rule")
    .map(([key, entry]) => {
      const text = Array.isArray(entry) ? entry.map((item) => str(item)).filter(Boolean).join(", ") : str(entry);
      return text ? `${key.replaceAll("_", " ")}: ${text}` : "";
    })
    .filter(Boolean);
  return parts.length > 0 ? parts.join("; ") : null;
}

function mapHealthItem(row: Record<string, unknown>): HealthItem | null {
  const itemId = str(row.item_id);
  if (!itemId) return null;
  return {
    item_id: itemId,
    kind: oneOf<HealthItemKind>(row.kind, HEALTH_ITEM_KINDS, "task"),
    owner: str(row.owner),
    status: str(row.status),
    health: str(row.health, "ok"),
    eta_at: strOrNull(row.eta_at),
    priority: numOrNull(row.priority),
    blocked_by: strOrNull(row.blocked_by),
    next_step: strOrNull(row.next_step),
    next_actor: strOrNull(row.next_actor),
    auto_action: strOrNull(row.auto_action),
    details: detailsText(row.details),
    updated_at: strOrNull(row.updated_at),
  };
}

function mapHealthAgent(row: Record<string, unknown>): HealthAgent | null {
  const agentId = str(row.agent_id);
  if (!agentId) return null;
  const listenerRaw = isRecord(row.listener) ? row.listener.state : row.listener;
  const alerts = Array.isArray(row.alerts)
    ? row.alerts.map((value) => str(value)).filter((value) => value.length > 0)
    : [];
  return {
    agent_id: agentId,
    hidden: row.hidden === true,
    role: str(row.role),
    tier: str(row.tier),
    parent: strOrNull(row.parent),
    runtime: strOrNull(row.runtime),
    declared_status: str(row.declared_status, "idle"),
    observed_activity: str(row.observed_activity, str(row.observed_state, "quiet")),
    agent_status: str(row.agent_status, "unknown"),
    state: strOrNull(row.state),
    listener: str(listenerRaw, "none"),
    last_tool: strOrNull(row.last_tool),
    tool_started_at: strOrNull(row.tool_started_at),
    inbox:
      typeof row.inbox === "number"
        ? row.inbox
        : isRecord(row.inbox)
          ? (numOrNull(row.inbox.count) ?? 0)
          : (numOrNull(row.inbox) ?? 0),
    heavy_job: row.heavy_job === true,
    last_event: strOrNull(row.last_event),
    last_event_at: strOrNull(row.last_event_at),
    state_since: strOrNull(row.state_since),
    last_mcp_at: strOrNull(row.last_mcp_at),
    tools_1h: numOrNull(row.tools_1h),
    tools_24h: numOrNull(row.tools_24h),
    failures_24h: numOrNull(row.failures_24h),
    prompts_24h: numOrNull(row.prompts_24h),
    tokens_1h: numOrNull(row.tokens_1h),
    tokens_24h: numOrNull(row.tokens_24h),
    alerts,
  };
}

function mapHealthAlert(row: Record<string, unknown>): HealthAlert | null {
  const id = str(row.id, str(row.alert_id));
  if (!id) return null;
  return {
    id,
    agent_id: str(row.agent_id),
    rule: str(row.rule),
    detail: str(row.detail, str(row.text)),
    opened_at: str(row.opened_at, str(row.created_at)),
  };
}

function mapHealthLease(value: unknown): HealthLease | null {
  if (!isRecord(value)) return null;
  const owner = str(value.owner);
  if (!owner) return null;
  return {
    owner,
    acquired_at: str(value.acquired_at),
    expires_at: str(value.expires_at),
  };
}

/** E1 project health: accepts `{project, health:{…}}` or a bare `health` / top-level object. */
export function normalizeProjectHealth(body: unknown): ProjectHealthModel {
  const row = isRecord(body) ? body : {};
  const nested = isRecord(row.health) ? row.health : row;
  const projectRow = isRecord(row.project)
    ? row.project
    : isRecord(nested.project)
      ? nested.project
      : {};
  const projectId = str(projectRow.id, projectIdOf(row) ?? "");
  const projectName = str(projectRow.name, projectNameOf(row) ?? projectId);
  const generatedAt = str(nested.generated_at, str(row.generated_at, str(row.as_of)));
  return {
    ...meta(row),
    as_of: str(row.as_of, generatedAt),
    project_id: projectId || null,
    project_name: projectName || null,
    project: {
      id: projectId,
      name: projectName,
      source: strOrNull(projectRow.source),
    },
    generated_at: generatedAt,
    lease: mapHealthLease(nested.lease ?? row.lease),
    items: asRows(nested.items ?? row.items)
      .map(mapHealthItem)
      .filter((item): item is HealthItem => item !== null),
    agents: asRows(nested.agents ?? row.agents)
      .map(mapHealthAgent)
      .filter((item): item is HealthAgent => item !== null),
    alerts: asRows(nested.alerts ?? row.alerts)
      .map(mapHealthAlert)
      .filter((item): item is HealthAlert => item !== null),
  };
}

export function normalizeAgents(body: unknown): AgentListItem[] {
  const row = isRecord(body) ? body : {};
  const source = Array.isArray(row.items) ? row.items : row.agents;
  return asRows(source)
    .map((agent) => {
      const agentId = str(agent.agent_id);
      if (!agentId) return null;
      const listenerRaw = isRecord(agent.listener) ? agent.listener.state : (agent.listener_state ?? agent.listener);
      const item: AgentListItem = {
        agent_id: agentId,
        role: str(agent.role, str(agent.tier)),
        declared_status: declaredStatus(agent.declared_status ?? agent.status),
        observed_state: observedState(agent.observed_state ?? agent.observed_activity),
        listener_state: listenerState(listenerRaw),
      };
      return item;
    })
    .filter((item): item is AgentListItem => item !== null);
}

function mapThread(row: Record<string, unknown>): ThreadSummary | null {
  const threadId = str(row.thread_id);
  if (!threadId) return null;
  const kind: ThreadKind = row.kind === "order" ? "order" : "ask";
  const etaAt = strOrNull(row.eta_at);
  const etaLate =
    typeof row.eta_late === "boolean"
      ? row.eta_late
      : etaAt !== null && !Number.isNaN(Date.parse(etaAt)) && Date.parse(etaAt) < Date.now();
  return {
    thread_id: threadId,
    kind,
    from_agent: str(row.from_agent),
    to_agent: str(row.to_agent),
    subject: str(row.subject),
    status: oneOf<ThreadStatus>(row.status, THREAD_STATUSES, "open"),
    eta_at: etaAt,
    eta_late: etaLate,
    round: numOrNull(row.round) ?? numOrNull(row.rounds) ?? 0,
    max_rounds: numOrNull(row.max_rounds) ?? 0,
    updated_at: str(row.updated_at),
    created_at: str(row.created_at, str(row.updated_at)),
    deadline_at: strOrNull(row.deadline_at),
    last_author: strOrNull(row.last_author),
    last_status: strOrNull(row.last_status),
  };
}

export function normalizeThreads(body: unknown): ThreadSummary[] {
  const row = isRecord(body) ? body : {};
  const source = Array.isArray(row.items) ? row.items : row.threads;
  return asRows(source).map(mapThread).filter((item): item is ThreadSummary => item !== null);
}

function mapMessage(row: Record<string, unknown>): ThreadMessage | null {
  const msgId = numOrNull(row.msg_id);
  if (msgId === null) return null;
  return {
    msg_id: msgId,
    author: str(row.author),
    role: row.role === "reply" ? "reply" : "question",
    status_line: str(row.status_line),
    body: str(row.body),
    created_at: str(row.created_at),
    eta_at: strOrNull(row.eta_at),
    choice: strOrNull(row.choice),
  };
}

export function normalizeThreadDetail(body: unknown): ThreadDetail {
  const row = isRecord(body) ? body : {};
  const threadRow = isRecord(row.thread) ? row.thread : row;
  const thread = mapThread(threadRow);
  if (!thread) {
    throw new Error("Thread response has no thread_id.");
  }
  const messages = asRows(threadRow.messages ?? row.messages)
    .map(mapMessage)
    .filter((item): item is ThreadMessage => item !== null);
  const options = arr(threadRow.options ?? row.options).map((item) => str(item)).filter(Boolean);
  return { ...meta(row), thread, options, messages };
}

function mapTicket(row: Record<string, unknown>): TicketSummary | null {
  const ticketId = str(row.ticket_id);
  if (!ticketId) return null;
  const shortId = str(row.short_id);
  const moduleName = str(row.module);
  const prSource = Array.isArray(row.pr_numbers)
    ? row.pr_numbers
    : Array.isArray(row.prs)
      ? row.prs
      : [];
  const knowledgeSource = Array.isArray(row.knowledge_ids)
    ? row.knowledge_ids
    : Array.isArray(row.knowledge)
      ? row.knowledge
      : [];
  return {
    ticket_id: ticketId,
    severity: str(row.severity, "minor"),
    title: str(row.title, ticketId),
    owner: str(row.owner),
    state: oneOf<TicketState>(row.state, TICKET_STATES, "reported"),
    qa_agent: str(row.qa_agent),
    updated_at: str(row.updated_at),
    created_at: str(row.created_at),
    module: moduleName.length > 0 ? moduleName : null,
    short_id: shortId.length > 0 ? shortId : null,
    eta_at: str(row.eta_at) || null,
    stale: row.stale === true,
    task_id: str(row.task_id) || null,
    task_state: str(row.task_state) || null,
    pr_numbers: prSource
      .map((value) => (typeof value === "number" ? value : Number(value)))
      .filter((value) => Number.isFinite(value)),
    knowledge_ids: knowledgeSource
      .map((value) => (typeof value === "string" ? value : str(value)))
      .filter((value) => value.length > 0),
  };
}

export function normalizeTickets(body: unknown): TicketSummary[] {
  const row = isRecord(body) ? body : {};
  const source = Array.isArray(row.items) ? row.items : row.tickets;
  return asRows(source).map(mapTicket).filter((item): item is TicketSummary => item !== null);
}

function mapTimeline(value: unknown): TimelineEntry[] {
  return asRows(value).map((entry) => ({
    at: str(entry.at, str(entry.created_at)),
    summary: str(entry.summary, str(entry.note, str(entry.to_state))),
  }));
}

export function normalizeTicketDetail(body: unknown): TicketDetail {
  const row = isRecord(body) ? body : {};
  const ticketRow = isRecord(row.ticket) ? row.ticket : row;
  const ticket = mapTicket(ticketRow);
  if (!ticket) throw new Error("Ticket response has no ticket_id.");
  return {
    ...meta(row),
    ticket,
    root_cause: strOrNull(ticketRow.root_cause ?? row.root_cause),
    acceptance: arr(ticketRow.acceptance ?? row.acceptance).map((item) => str(item)).filter(Boolean),
    evidence: arr(ticketRow.evidence ?? row.evidence).map((item) => str(item)).filter(Boolean),
    changed_files: arr(ticketRow.changed_files ?? row.changed_files).map((item) => str(item)).filter(Boolean),
    timeline: mapTimeline(ticketRow.timeline ?? ticketRow.history ?? row.timeline ?? row.history),
  };
}

export function normalizeConcerns(body: unknown): Concern[] {
  const row = isRecord(body) ? body : {};
  const source = Array.isArray(row.items) ? row.items : row.concerns;
  return asRows(source)
    .map((item) => {
      const id = str(item.concern_id);
      if (!id) return null;
      const status = item.status === "accepted" || item.status === "declined" ? item.status : "open";
      const concern: Concern = {
        concern_id: id,
        raised_by: str(item.raised_by, str(item.reporter)),
        status,
        created_at: str(item.created_at),
      };
      return concern;
    })
    .filter((item): item is Concern => item !== null);
}

function taskState(value: unknown): TaskState {
  return oneOf<TaskState>(value, TASK_STATES, "intake");
}

export function mapTaskCard(row: Record<string, unknown>): TaskCard | null {
  const taskId = str(row.task_id);
  if (!taskId) return null;
  const prev = strOrNull(row.prev_state);
  return {
    task_id: taskId,
    title: str(row.title, taskId),
    module: str(row.module),
    assignee: str(row.assignee),
    reviewer: str(row.reviewer),
    qa_agent: str(row.qa_agent),
    state: taskState(row.state),
    next_action: str(row.next_action),
    updated_at: str(row.updated_at),
    prev_state: prev ? taskState(prev) : null,
    blocked_reason: strOrNull(row.blocked_reason),
    for_you: str(row.for_you),
    role: str(row.role),
    size: cardSize(row.size),
    pr: isRecord(row.pr) && typeof row.pr.number === "number" ? { number: row.pr.number, state: str(row.pr.state) } : null,
    files: typeof row.files === "number" ? row.files : 0,
  };
}

function cardSize(value: unknown): "small" | "big" | null {
  const size = isRecord(value) ? value.size : null;
  return size === "small" || size === "big" ? size : null;
}

export function normalizeTaskCards(body: unknown): TaskCard[] {
  const row = isRecord(body) ? body : {};
  if (Array.isArray(row.columns)) {
    return asRows(row.columns).flatMap((column) => asRows(column.cards).map(mapTaskCard).filter((card): card is TaskCard => card !== null));
  }
  const source = Array.isArray(row.tasks) ? row.tasks : row.items;
  return asRows(source).map(mapTaskCard).filter((card): card is TaskCard => card !== null);
}

function mapValidation(value: unknown): PlanValidation {
  const row = isRecord(value) ? value : {};
  return {
    passed: numOrNull(row.passed) ?? numOrNull(row.checks_passed) ?? 0,
    total: numOrNull(row.total) ?? numOrNull(row.checks_total) ?? 0,
    scope_violations: arr(row.scope_violations).map((item) => str(item)).filter(Boolean),
    lock_conflicts: arr(row.lock_conflicts).map((item) => str(item)).filter(Boolean),
    warnings: arr(row.warnings).map((item) => str(item)).filter(Boolean),
  };
}

/** A plan step is plain text, `{text|summary}`, or a lane G `{file, what}` object. */
function stepText(step: unknown): string {
  if (typeof step === "string") return step;
  if (!isRecord(step)) return "";
  const text = str(step.text, str(step.summary));
  if (text) return text;
  return [str(step.file), str(step.what, str(step.action))].filter(Boolean).join(": ");
}

function mapPlan(row: Record<string, unknown>): TaskPlan | null {
  const id = str(row.id, str(row.plan_id));
  if (!id) return null;
  const checks = (Array.isArray(row.test_plan) ? row.test_plan : [row.test_plan]).map((item) => str(item)).filter(Boolean);
  return {
    id,
    version: str(row.version),
    summary: str(row.summary),
    steps: arr(row.steps).map(stepText).filter(Boolean),
    test_plan: checks.join("; "),
    checks,
    files: arr(row.files_to_touch).map((item) => str(item)).filter(Boolean),
    validation: mapValidation(row.validation),
    status: str(row.status),
    created_at: str(row.created_at),
    parts: mapParts(row.parts),
    lessons: arr(isRecord(row.validation) ? row.validation.lessons : null).map((item) => str(item)).filter(Boolean),
  };
}

function mapParts(value: unknown): PlanParts {
  const row = isRecord(value) ? value : {};
  return {
    for_you: str(row.for_you),
    notice: str(row.notice),
    risk_and_undo: str(row.risk_and_undo),
    proof: str(row.proof),
    not_included: str(row.not_included),
  };
}

function mapSize(value: unknown): WorkSize | null {
  if (!isRecord(value) || (value.size !== "small" && value.size !== "big")) return null;
  return { size: value.size, reason: str(value.reason) };
}

function mapReview(row: Record<string, unknown>): ReviewRecord {
  return {
    reviewer: str(row.reviewer),
    kind: str(row.kind),
    verdict: str(row.verdict),
    summary: str(row.summary),
    at: str(row.created_at),
  };
}

function mapEarlierWork(row: Record<string, unknown>): EarlierWork {
  return {
    agent: str(row.agent),
    folder: str(row.folder),
    branch: str(row.branch),
    commit: str(row.commit),
    uncommitted: arr(row.uncommitted).map((item) => str(item)).filter(Boolean),
  };
}

const USAGE_COUNTS = ["input", "cache_write", "cache_read", "output"] as const;

/** Sums the report's per-day, per-model rows into one row for each agent and app. */
export function normalizeUsage(body: unknown): UsageReport {
  const usage = isRecord(body) && isRecord(body.usage) ? body.usage : null;
  if (!usage) throw new Error("Usage response has no usage.");
  const sums = new Map<string, AgentUsageRow>();
  for (const row of asRows(usage.rows)) {
    const agent_id = str(row.agent_id);
    const client = str(row.client, "unknown");
    const key = `${agent_id}\n${client}`;
    let sum = sums.get(key);
    if (!sum) {
      sum = { agent_id, client, input: 0, cache_write: 0, cache_read: 0, output: 0 };
      sums.set(key, sum);
    }
    for (const name of USAGE_COUNTS) {
      const count = numOrNull(row[name]);
      const total = sum[name];
      sum[name] = count === null || total === null ? null : total + count;
    }
  }
  const reasons = isRecord(usage.not_measured_reasons) ? usage.not_measured_reasons : {};
  return {
    claude_on: usage.enabled === true,
    antigravity_on: usage.enabled_antigravity === true,
    days: numOrNull(usage.days) ?? 7,
    agents: [...sums.values()].sort((a, b) => a.agent_id.localeCompare(b.agent_id)),
    not_measured: arr(usage.not_measured)
      .map((item) => str(item))
      .filter(Boolean)
      .map((agent_id) => ({ agent_id, reason: str(reasons[agent_id], "no reason given") })),
  };
}

function mapUsage(value: unknown): TaskUsage | null {
  if (!isRecord(value)) return null;
  return {
    known: value.known === true,
    partial: value.partial === true,
    agents: arr(value.agents).map((item) => str(item)).filter(Boolean),
    answers: numOrNull(value.answers) ?? 0,
    input: numOrNull(value.input),
    cache_write: numOrNull(value.cache_write),
    cache_read: numOrNull(value.cache_read),
    output: numOrNull(value.output),
  };
}

function mapCheck(value: unknown): WorkCheck {
  const row = isRecord(value) ? value : {};
  return {
    verdict: str(row.verdict),
    by: str(row.by),
    at: strOrNull(row.at),
    note: str(row.note),
    older: row.older === true,
    who: str(row.who),
  };
}

function mapDelivered(value: unknown): Delivered | null {
  if (!isRecord(value)) return null;
  const hand = isRecord(value.hand_in) ? value.hand_in : null;
  return {
    hand_in: hand && {
      summary: str(hand.summary),
      by: str(hand.by),
      at: strOrNull(hand.at),
      changed_files: arr(hand.changed_files).map((item) => str(item)).filter(Boolean),
      test_summary: str(hand.test_summary),
      commit: str(hand.commit),
    },
    review: mapCheck(value.review),
    test: mapCheck(value.test),
  };
}

export function normalizeTaskDetail(body: unknown): TaskDetail {
  const row = isRecord(body) ? body : {};
  const taskRow = isRecord(row.task) ? row.task : row;
  const task = mapTaskCard(taskRow);
  if (!task) throw new Error("Task response has no task_id.");
  const plans = asRows(taskRow.plans ?? row.plans).map(mapPlan).filter((item): item is TaskPlan => item !== null);
  const decisionRows = asRows(row.decisions ?? taskRow.decisions ?? taskRow.gates);
  const decisions: GateDecisionRecord[] = [];
  const pendingGates: TaskDetail["pending_gates"] = [];
  for (const gate of decisionRows) {
    const gateNum = gateNumber(gate.gate ?? gate.gate_type);
    if (!gateNum) continue;
    const gateId = str(gate.gate_id);
    const decided = strOrNull(gate.decided_at) ?? strOrNull(gate.at);
    const decision = str(gate.decision, str(gate.status));
    const pending = decision === "pending" || decision === "" || !decided;
    if (pending && gateId) {
      pendingGates.push({
        gate: gateNum,
        gate_id: gateId,
        requested_at: strOrNull(gate.requested_at) ?? strOrNull(gate.created_at),
      });
      continue;
    }
    if (!decided || decision === "pending") continue;
    decisions.push({
      gate: gateNum,
      decided_by: str(gate.decided_by, "human"),
      decision,
      note: str(gate.note, str(gate.decision_note)),
      at: decided,
    });
  }
  return {
    ...meta(row),
    usage: mapUsage(taskRow.usage),
    task,
    for_you: str(taskRow.for_you),
    description: str(taskRow.description),
    plans,
    decisions,
    pending_gates: pendingGates,
    artifacts: arr(row.artifacts ?? taskRow.artifacts).map((item) => (typeof item === "string" ? item : isRecord(item) ? str(item.name) : "")).filter(Boolean),
    history: mapTimeline(row.history ?? taskRow.history ?? taskRow.reviews),
    size: mapSize(taskRow.size),
    reviews: asRows(taskRow.reviews).map(mapReview),
    earlier_work: asRows(taskRow.earlier_work).map(mapEarlierWork),
    delivered: mapDelivered(taskRow.delivered),
  };
}

function prState(value: unknown): PrState {
  return oneOf<PrState>(value, ["draft", "ready", "merged", "closed"], "ready");
}

function ciStatus(value: unknown): CiStatus {
  if (value === "pass" || value === "success" || value === "passed") return "pass";
  if (value === "fail" || value === "failure" || value === "failed") return "fail";
  return "pending";
}

function mapPull(row: Record<string, unknown>): PullRequestRecord | null {
  const number = numOrNull(row.number) ?? numOrNull(row.pr_number);
  if (number === null) return null;
  const ci = isRecord(row.ci) ? row.ci : {};
  const qa = isRecord(row.qa) ? row.qa : null;
  const verdict = qa ? oneOf<QaVerdict>(qa.verdict, ["PASS", "FAIL", "none"], "none") : null;
  const url = str(row.url);
  return {
    // Only an address of GitHub becomes a link.
    ...(url.startsWith("https://github.com/") ? { url } : {}),
    number,
    title: str(row.title, `PR #${number}`),
    state: prState(row.state),
    head_sha: str(row.head_sha),
    ci: {
      status: ciStatus(ci.status ?? row.ci_status),
      checks: arr(ci.checks).map((item) => str(item)).filter(Boolean),
    },
    reviews: asRows(row.reviews).map((review) => ({
      reviewer: str(review.reviewer),
      verdict: review.verdict === "changes_requested" ? ("changes_requested" as const) : ("approved" as const),
      head_sha: str(review.head_sha),
      at: str(review.at, str(review.created_at)),
    })),
    qa:
      qa && verdict
        ? { verdict, head_sha: str(qa.head_sha), at: str(qa.at, str(qa.created_at)) }
        : null,
    stale: row.stale === true,
  };
}

export function normalizePulls(body: unknown): PullRequestRecords {
  const row = isRecord(body) ? body : {};
  const nested = isRecord(row.task) ? row.task : row;
  const source = nested.prs ?? nested.pull_requests ?? row.prs ?? row.pull_requests;
  return {
    prs: asRows(source).map(mapPull).filter((item): item is PullRequestRecord => item !== null),
    gate2_ready: (nested.gate2_ready ?? row.gate2_ready) === true,
    gate2_blockers: arr(nested.gate2_blockers ?? row.gate2_blockers).map((item) => str(item)).filter(Boolean),
  };
}

export function normalizeGates(body: unknown, now = Date.now()): GateItem[] {
  const row = isRecord(body) ? body : {};
  const source = Array.isArray(row.items) ? row.items : row.gates;
  const items: GateItem[] = [];
  for (const gate of asRows(source)) {
    const gateNum = gateNumber(gate.gate ?? gate.gate_type);
    const gateId = str(gate.gate_id);
    const taskId = str(gate.task_id);
    if (!gateNum || !gateId || !taskId) continue;
    const payload = isRecord(gate.payload) ? gate.payload : {};
    const requested = str(gate.requested_at, str(gate.created_at));
    items.push({
      gate_id: gateId,
      gate: gateNum,
      task_id: taskId,
      title: str(gate.title, str(payload.title, taskId)),
      requested_at: requested,
      age: str(gate.age, ageBetween(requested, now)),
      blockers: arr(gate.blockers ?? payload.blockers).map((item) => str(item)).filter(Boolean),
    });
  }
  return items;
}

function mapKnowledgeEvidence(row: Record<string, unknown>): KnowledgeEvidence {
  return {
    path: str(row.path),
    start_line: numOrNull(row.start_line),
    end_line: numOrNull(row.end_line),
    line_hash: strOrNull(row.line_hash),
  };
}

function mapKnowledgeEntry(row: Record<string, unknown>): KnowledgeEntry | null {
  const title = str(row.title);
  if (!title) return null;
  const scopes = Array.isArray(row.scopes)
    ? row.scopes.map((value) => str(value)).filter((value) => value.length > 0)
    : [];
  return {
    id: str(row.id, title),
    kind: oneOf<KnowledgeKind>(row.kind, KNOWLEDGE_KINDS, "gotcha"),
    scopes,
    title,
    summary: str(row.summary),
    evidence: asRows(row.evidence).map(mapKnowledgeEvidence),
    author: str(row.author),
    status: oneOf<KnowledgeStatus>(row.status, KNOWLEDGE_STATUSES, "proposed"),
    verified_at: strOrNull(row.verified_at),
    subject: strOrNull(row.subject),
    supersedes: strOrNull(row.supersedes),
  };
}

function mapKnowledgeCandidate(row: Record<string, unknown>): KnowledgeCandidate | null {
  const title = str(row.title);
  if (!title) return null;
  const scopes = Array.isArray(row.scopes)
    ? row.scopes.map((value) => str(value)).filter((value) => value.length > 0)
    : [];
  return {
    kind: oneOf<KnowledgeKind>(row.kind, KNOWLEDGE_KINDS, "gotcha"),
    scopes,
    title,
    summary: str(row.summary),
    evidence: asRows(row.evidence).map(mapKnowledgeEvidence),
  };
}

/** Accepts `{entries, candidates}` or nested `{knowledge:{…}}` (future route). */
export function normalizeKnowledge(body: unknown): KnowledgeModel {
  const row = isRecord(body) ? body : {};
  const nested = isRecord(row.knowledge) ? row.knowledge : row;
  return {
    ...meta(row),
    as_of: str(row.as_of, str(nested.as_of, str(nested.generated_at))),
    entries: asRows(nested.entries ?? row.entries)
      .map(mapKnowledgeEntry)
      .filter((item): item is KnowledgeEntry => item !== null),
    candidates: asRows(nested.candidates ?? row.candidates)
      .map(mapKnowledgeCandidate)
      .filter((item): item is KnowledgeCandidate => item !== null),
    total_entries: numOrNull(row.total_entries) ?? undefined,
    total_candidates: numOrNull(row.total_candidates) ?? undefined,
    warnings: Array.isArray(row.warnings) ? row.warnings.map((value) => str(value)) : [],
  };
}

export function normalizeLessons(body: unknown): LessonsModel {
  const row = isRecord(body) ? body : {};
  const texts = (value: unknown) => arr(value).map((item) => str(item)).filter(Boolean);
  return {
    master: row.master === "on" ? "on" : "off",
    waiting: asRows(row.waiting).map((item) => ({
      id: str(item.id),
      title: str(item.title),
      summary: str(item.summary),
      status: str(item.status),
      author: str(item.author),
      evidence: texts(item.evidence),
      yours: item.yours === true,
    })),
    done: asRows(row.done).map((item) => ({
      id: str(item.id),
      action: str(item.action),
      rule: str(item.rule),
      reason: str(item.reason),
      by: str(item.by),
      at: str(item.at),
      title: str(item.title),
      undone: item.undone === true,
    })),
    kept: asRows(row.kept).map((item) => ({
      id: str(item.id),
      title: str(item.title),
      summary: str(item.summary),
      modules: texts(item.modules),
    })),
    drop_rules: texts(row.drop_rules),
  };
}

export function normalizeProtected(body: unknown): ProtectedList {
  const row = isRecord(body) ? body : {};
  const settings = isRecord(row.settings) ? row.settings : {};
  const builtIn = Array.isArray(row.protected_built_in) ? row.protected_built_in : [];
  return {
    built_in: builtIn.filter((item): item is string => typeof item === "string"),
    paths: str(settings["protected.paths"])
      .split(",")
      .map((path) => path.trim())
      .filter(Boolean),
  };
}

function fileKind(value: unknown): TaskFile["kind"] {
  return oneOf<TaskFile["kind"]>(value, ["text", "image", "other"], "other");
}

export function normalizeTaskFiles(body: unknown): TaskFiles {
  const row = isRecord(body) ? body : {};
  return {
    files: asRows(row.files).map((file) => ({
      name: str(file.name),
      size: numOrNull(file.size) ?? 0,
      modified: str(file.modified),
      kind: fileKind(file.kind),
    })),
    links: asRows(row.links)
      .map((link) => ({
        url: str(link.url),
        title: str(link.title),
        by: str(link.by),
        at: str(link.at),
        snapshot: str(link.snapshot),
      }))
      // The server checks this too; a link is never anything but a web address.
      .filter((link) => /^https?:\/\//.test(link.url)),
  };
}

export function normalizeTaskFile(body: unknown): TaskFilePreview {
  const row = isRecord(body) && isRecord(body.file) ? body.file : {};
  return {
    name: str(row.name),
    kind: fileKind(row.kind),
    text: typeof row.text === "string" ? row.text : null,
    truncated: row.truncated === true,
    base64: typeof row.base64 === "string" ? row.base64 : null,
  };
}

/** Read models from docs/ux/data-contract.md §3.1–§3.8. */

export interface ReadMeta {
  as_of: string;
  seq: number;
  project_id: string | null;
  project_name: string | null;
}

export type AttentionKind = "gate" | "alert" | "ticket" | "thread" | "mismatch";
export type Severity = "blocker" | "warn" | "info";

export interface AttentionItem {
  id: string;
  project: string;
  kind: AttentionKind;
  severity: Severity;
  title: string;
  since: string;
  link: string;
}

export interface ProjectSummary {
  id: string;
  name: string;
  repo_label: string;
  open_tasks: number | null;
  pending_gates: number | null;
  agents_active: number | null;
  agents_total: number | null;
  listeners_up: number | null;
  listeners_total: number | null;
  last_activity_at: string | null;
}

export interface CoordinationSummary {
  agents_active: number | null;
  tickets_open: number | null;
  threads_open: number | null;
}

export interface DoctorCheck {
  check: string;
  ok: boolean;
  detail: string;
}

export interface DaemonStatus {
  state: string;
  version: string;
  port: number | null;
  schema_version: number | null;
  doctor: DoctorCheck[];
}

export interface HomeModel {
  attention: AttentionItem[] | null;
  projects: ProjectSummary[];
  coordination: CoordinationSummary | null;
  daemon: DaemonStatus | null;
  as_of: string;
}

export type ListenerState = "up" | "down" | "none";
export type DeclaredStatus = "idle" | "busy" | "blocked";
export type ObservedState = "active" | "quiet" | "offline";
export type ThresholdSource = "settings" | "origin_default";

export interface RuleViolation {
  rule: string;
  text: string;
  threshold: string;
  threshold_source: ThresholdSource;
}

export interface ControllerRow {
  agent_id: string;
  role: string;
  tier: string;
  listener: { state: ListenerState; since: string | null };
  last_activity_at: string | null;
  current_tool: { name: string; started_at: string } | null;
  declared_status: string;
  observed_state: string;
  mismatch_text: string | null;
  heavy_job: boolean;
  inbox: { count: number; oldest_at: string | null };
  violations: RuleViolation[];
  eta: { owed_item_id: string; eta_at: string; late_by_s: number } | null;
  nudge: { last_sent_at: string | null; next_allowed_at: string | null } | null;
  quarantined: boolean;
}

export interface ControllerSummary {
  violations: number;
  quarantined: number;
  last_reconcile_at: string | null;
  stale: boolean;
}

export interface ControllerModel extends ReadMeta {
  rows: ControllerRow[];
  summary: ControllerSummary;
}

export interface AgentListItem {
  agent_id: string;
  role: string;
  declared_status: string;
  observed_state: string;
  listener_state: ListenerState;
}

export type ThreadKind = "ask" | "order";
export type ThreadStatus = "open" | "answered" | "escalated" | "closed";
export type ReplyStatus = "working" | "blocked" | "done" | "answered" | "declined";

export interface ThreadSummary {
  thread_id: string;
  kind: ThreadKind;
  from_agent: string;
  to_agent: string;
  subject: string;
  status: ThreadStatus;
  eta_at: string | null;
  eta_late: boolean;
  round: number;
  max_rounds: number;
  updated_at: string;
}

export interface ThreadMessage {
  msg_id: number;
  author: string;
  role: "question" | "reply";
  status_line: string;
  body: string;
  created_at: string;
  eta_at: string | null;
}

export interface ThreadDetail extends ReadMeta {
  thread: ThreadSummary;
  messages: ThreadMessage[];
}

export type TicketState =
  | "reported"
  | "triaged"
  | "assigned"
  | "fixing"
  | "fixed"
  | "verified"
  | "closed"
  | "rejected"
  | "duplicate";

export type TicketFilter = "open" | "awaiting_verify" | "closed";

export interface TicketSummary {
  ticket_id: string;
  severity: string;
  title: string;
  owner: string;
  state: TicketState;
  qa_agent: string;
  updated_at: string;
}

export interface TimelineEntry {
  at: string;
  summary: string;
}

export interface TicketDetail extends ReadMeta {
  ticket: TicketSummary;
  root_cause: string | null;
  acceptance: string[];
  evidence: string[];
  changed_files: string[];
  timeline: TimelineEntry[];
}

export interface Concern {
  concern_id: string;
  raised_by: string;
  status: "open" | "accepted" | "declined";
  created_at: string;
}

export type TaskState =
  | "intake"
  | "assigned"
  | "planning"
  | "plan_review"
  | "in_progress"
  | "in_review"
  | "final_gate"
  | "done"
  | "blocked"
  | "cancelled";

export interface TaskCard {
  task_id: string;
  title: string;
  module: string;
  assignee: string;
  reviewer: string;
  qa_agent: string;
  state: TaskState;
  next_action: string;
  updated_at: string;
  prev_state: TaskState | null;
  blocked_reason: string | null;
}

export interface PlanValidation {
  passed: number;
  total: number;
  scope_violations: string[];
  lock_conflicts: string[];
}

export interface TaskPlan {
  id: string;
  version: string;
  summary: string;
  steps: string[];
  test_plan: string;
  validation: PlanValidation;
}

export interface GateDecisionRecord {
  gate: 1 | 2;
  decided_by: string;
  decision: string;
  note: string;
  at: string;
}

export interface PendingGate {
  gate: 1 | 2;
  gate_id: string;
}

export interface TaskDetail extends ReadMeta {
  task: TaskCard;
  plans: TaskPlan[];
  decisions: GateDecisionRecord[];
  pending_gates: PendingGate[];
  artifacts: string[];
  history: TimelineEntry[];
}

export type PrState = "draft" | "ready" | "merged" | "closed";
export type CiStatus = "pending" | "pass" | "fail";
export type QaVerdict = "PASS" | "FAIL" | "none";

export interface PullRequestRecord {
  number: number;
  title: string;
  state: PrState;
  head_sha: string;
  ci: { status: CiStatus; checks: string[] };
  reviews: Array<{
    reviewer: string;
    verdict: "approved" | "changes_requested";
    head_sha: string;
    at: string;
  }>;
  qa: { verdict: QaVerdict; head_sha: string; at: string } | null;
  stale: boolean;
}

export interface PullRequestRecords {
  prs: PullRequestRecord[];
  gate2_ready: boolean;
  gate2_blockers: string[];
}

export interface GateItem {
  gate_id: string;
  gate: 1 | 2;
  task_id: string;
  title: string;
  requested_at: string;
  age: string;
  blockers: string[];
}

export type GateDecisionName = "approved" | "changes_requested" | "rejected";

export type LoadPhase = "loading" | "error" | "ready";

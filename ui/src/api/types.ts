/** Read models from docs/ux/data-contract.md §3.1–§3.8. */

export interface ReadMeta {
  as_of: string;
  seq: number;
  project_id: string | null;
  project_name: string | null;
}

export type AttentionKind = "gate" | "alert" | "ticket" | "thread" | "mismatch" | "permission";
export type Severity = "blocker" | "warn" | "info";

/** Why a row is not yours: what kind of thing somebody else sees to. */
export type AsideGroup = "stopped_chat" | "blocked_task" | "not_ready" | "agent_question";

export interface AttentionItem {
  id: string;
  project: string;
  kind: AttentionKind;
  severity: Severity;
  title: string;
  since: string;
  link: string;
  /** The agent the item is about, on a permission item. */
  agent_id?: string;
  /** With the master permission on: why this gate is still yours. */
  master_refusal?: string;
  /** On a waiting gate: the task's own title, what is decided, who it is with, how big. */
  task_title?: string;
  what?: "plan" | "result";
  from?: string;
  size?: "Small" | "Big";
  /** A final approval that cannot be given yet. */
  held?: boolean;
  /** On a closed row, and on a stopped chat that came back to you. */
  group?: AsideGroup;
  /** On a closed row: who sees to it, or why there is nothing to press. */
  note?: string;
}

/** Open work that does not wait for the human and has not changed for days. */
export interface StuckItem extends InProgressItem {
  why: string;
  since: string;
}

/** What the human lets the master do with small work. */
export type MasterPermissionLevel = "off" | "approve" | "approve_and_merge";

export interface ProjectSummary {
  has_master?: boolean;
  indexed?: boolean;
  tickets_open?: number | null;
  threads_open?: number | null;
  id: string;
  name: string;
  repo_label: string;
  open_tasks: number | null;
  pending_gates: number | null;
  agents_active: number | null;
  agents_total: number | null;
  listeners_up: number | null;
  listeners_total: number | null;
  // Old agents left out of the four counts above.
  agents_hidden?: number;
  last_activity_at: string | null;
  // false when the project's database could not be read (not when it has none yet).
  readable?: boolean;
  // What makes an unreadable project readable again; empty when the daemon knows no step.
  unreadable_step?: string;
  // null when the daemon did not say, such as for a project it could not read.
  master_permission?: MasterPermissionLevel | null;
  master_did?: MasterDidItem[];
}

/** One approval or merge the master gave in the last week. */
export interface MasterDidItem {
  gate_id: string;
  task_id: string;
  project: string;
  title: string;
  what: "plan" | "result" | "merge";
  by: string;
  at: string;
  sent_back: boolean;
  can_send_back: boolean;
  revert_note?: string;
  files?: number;
  reviewed_by?: string;
  tested_by?: string;
}

/** What Send back returns after it takes a master approval back. */
export interface SendBackResult {
  revert?: { url?: string };
  revert_note?: string;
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

export interface JoinView {
  role: string;
  agent_id: string;
  module: string | null;
  prompt: string;
  /** Set when the id given is already registered; the join still goes on. */
  warning: string | null;
  context: { text: string; tokens: number; omitted: string[] };
}

export interface InProgressItem {
  id: string;
  project: string;
  title: string;
  link: string;
}

export interface HomeModel {
  attention: AttentionItem[] | null;
  /** Rows that are listed but not counted: nothing there for you to do. */
  not_for_you?: AttentionItem[];
  in_progress: InProgressItem[];
  stuck?: StuckItem[];
  not_started?: InProgressItem[];
  projects: ProjectSummary[];
  coordination: CoordinationSummary | null;
  daemon: DaemonStatus | null;
  as_of: string;
}

export type ListenerState = "up" | "down" | "none";
export type DeclaredStatus = "idle" | "busy" | "blocked";
export type ObservedState = "active" | "quiet" | "listening" | "offline";
export type ThresholdSource = "settings" | "origin_default";

export interface RuleViolation {
  rule: string;
  text: string;
  threshold: string;
  threshold_source: ThresholdSource;
}

export interface ControllerRow {
  agent_id: string;
  hidden?: boolean;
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
  /** working, waiting, not reachable or gone: the one status, from activity. */
  agent_status?: string;
  /** When a second chat last took this name, within the last day. */
  name_clash_at?: string | null;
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
  created_at?: string;
  deadline_at?: string | null;
  last_author?: string | null;
  last_status?: string | null;
}

export interface ThreadMessage {
  msg_id: number;
  author: string;
  role: "question" | "reply";
  status_line: string;
  body: string;
  created_at: string;
  eta_at: string | null;
  choice: string | null;
}

export interface ThreadDetail extends ReadMeta {
  thread: ThreadSummary;
  /** Answers the asker offered; empty for a free-text ask. */
  options: string[];
  messages: ThreadMessage[];
}

export type TicketState =
  | "reported"
  | "triaged"
  | "deferred"
  | "assigned"
  | "fixing"
  | "fixed"
  | "verified"
  | "closed"
  | "rejected"
  | "duplicate";

export type TicketFilter = "open" | "awaiting_verify" | "deferred" | "closed";

export interface TicketSummary {
  ticket_id: string;
  severity: string;
  title: string;
  owner: string;
  state: TicketState;
  qa_agent: string;
  updated_at: string;
  /** When it was filed. Absent on older responses. */
  created_at?: string;
  /** Module ownership (lane E). Absent on older responses → "unassigned". */
  module: string | null;
  /** Short display id such as T-12. */
  short_id: string | null;
  eta_at: string | null;
  /** Server-derived stale flag (severity age limit). */
  stale: boolean;
  task_id: string | null;
  /** State of the linked task, when the ticket follows one (T-66 shows "planning" etc.). */
  task_state?: string | null;
  pr_numbers: number[];
  knowledge_ids: string[];
}

export type TicketExtraFilter = "mine" | "stale";

/** E1 project health: GET /v1/projects/{project}/health (ap-core ask_eeb12d107e). */
export type HealthItemKind = "agent" | "thread" | "ticket" | "task" | "gate";
export type HealthItemHealth =
  | "ok"
  | "overdue_eta"
  | "unowned_paths"
  | "wrong_worktree"
  | "wrong_project"
  | "pr_not_draft"
  | string;

export interface HealthProjectRef {
  id: string;
  name: string;
  source: string | null;
}

export interface HealthLease {
  owner: string;
  acquired_at: string;
  expires_at: string;
}

export interface HealthItem {
  item_id: string;
  kind: HealthItemKind;
  owner: string;
  status: string;
  health: HealthItemHealth;
  eta_at: string | null;
  priority: number | null;
  blocked_by: string | null;
  next_step: string | null;
  next_actor: string | null;
  auto_action: string | null;
  details: string | null;
  updated_at: string | null;
}

export interface HealthAgent {
  agent_id: string;
  hidden?: boolean;
  role: string;
  tier: string;
  parent: string | null;
  runtime: string | null;
  declared_status: string;
  observed_activity: ObservedState | string;
  /** working, waiting, not reachable or gone: the one status, from activity. */
  agent_status: string;
  state: string | null;
  listener: "up" | "down" | string;
  last_tool: string | null;
  tool_started_at: string | null;
  inbox: number;
  heavy_job: boolean;
  last_event: string | null;
  last_event_at: string | null;
  state_since: string | null;
  last_mcp_at: string | null;
  tools_1h: number | null;
  tools_24h: number | null;
  failures_24h: number | null;
  prompts_24h: number | null;
  tokens_1h: number | null;
  tokens_24h: number | null;
  alerts: string[];
}

export interface HealthAlert {
  id: string;
  agent_id: string;
  rule: string;
  detail: string;
  opened_at: string;
}

export interface ProjectHealthModel extends ReadMeta {
  project: HealthProjectRef;
  generated_at: string;
  lease: HealthLease | null;
  items: HealthItem[];
  agents: HealthAgent[];
  alerts: HealthAlert[];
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
  for_you?: string;
  role?: string;
  size?: "small" | "big" | null;
  pr?: { number: number; state: string } | null;
  files?: number;
}

/** Tasks page list: every open task, and whether finished tasks were cut. */
export interface TaskList {
  tasks: TaskCard[];
  truncated: boolean;
}

export interface PlanValidation {
  passed: number;
  total: number;
  scope_violations: string[];
  lock_conflicts: string[];
  warnings: string[];
}

export interface PlanParts {
  for_you: string;
  notice: string;
  risk_and_undo: string;
  proof: string;
  not_included: string;
}

export interface WorkSize {
  size: "small" | "big";
  reason: string;
}

export interface ReviewRecord {
  reviewer: string;
  kind: string;
  verdict: string;
  summary: string;
  at: string;
}

export interface EarlierWork {
  agent: string;
  folder: string;
  branch: string;
  commit: string;
  uncommitted: string[];
}

export interface TaskPlan {
  id: string;
  version: string;
  summary: string;
  steps: string[];
  test_plan: string;
  /** The test plan, one check each. */
  checks: string[];
  files: string[];
  validation: PlanValidation;
  status: string;
  created_at: string;
  /** The five parts for the human; empty strings for a plan written before them. */
  parts: PlanParts;
  /** Lessons the plan was shown, as the check printed them. */
  lessons: string[];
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
  /** When the decision was requested (the gate row's created_at); null when the server sent none. */
  requested_at: string | null;
}

/** One agent's counts in one app over the days asked for. null: the app gives no number. */
export interface AgentUsageRow {
  agent_id: string;
  client: string;
  input: number | null;
  cache_write: number | null;
  cache_read: number | null;
  output: number | null;
}

export interface UsageReport {
  claude_on: boolean;
  antigravity_on: boolean;
  days: number;
  agents: AgentUsageRow[];
  not_measured: Array<{ agent_id: string; reason: string }>;
}

/** The assignee's tokens on one task. `known` is false when no count can be tied to it. */
export interface TaskUsage {
  known: boolean;
  partial: boolean;
  agents: string[];
  answers: number;
  input: number | null;
  cache_write: number | null;
  cache_read: number | null;
  output: number | null;
}

export interface HandIn {
  summary: string;
  by: string;
  at: string | null;
  changed_files: string[];
  test_summary: string;
  commit: string;
}

/** The newest review or test of the handed-in work; an empty verdict means not yet. */
export interface WorkCheck {
  verdict: string;
  by: string;
  at: string | null;
  note: string;
  /** It passed work that changed afterwards. */
  older: boolean;
  /** The agent that has to give it; empty when nobody is named. */
  who: string;
}

export interface Delivered {
  hand_in: HandIn | null;
  review: WorkCheck;
  test: WorkCheck;
}

export interface TaskDetail extends ReadMeta {
  usage: TaskUsage | null;
  task: TaskCard;
  for_you: string;
  description: string;
  plans: TaskPlan[];
  decisions: GateDecisionRecord[];
  pending_gates: PendingGate[];
  artifacts: string[];
  history: TimelineEntry[];
  size: WorkSize | null;
  reviews: ReviewRecord[];
  earlier_work: EarlierWork[];
  delivered: Delivered | null;
}

export type PrState = "draft" | "ready" | "merged" | "closed";
export type CiStatus = "pending" | "pass" | "fail";
export type QaVerdict = "PASS" | "FAIL" | "none";

export interface PullRequestRecord {
  /** Its page on GitHub; absent when the project's code is not there. */
  url?: string;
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

/** domain/knowledge.py STATUSES / KINDS (ap-context ask_b6d266d62e). */
export type KnowledgeStatus = "proposed" | "active" | "needs_review" | "superseded";
export type KnowledgeKind = "gotcha" | "invariant" | "decision" | "contract" | "benchmark";

export interface KnowledgeEvidence {
  path: string;
  start_line: number | null;
  end_line: number | null;
  line_hash: string | null;
}

export interface KnowledgeEntry {
  id: string;
  kind: KnowledgeKind | string;
  scopes: string[];
  title: string;
  summary: string;
  evidence: KnowledgeEvidence[];
  author: string;
  status: KnowledgeStatus | string;
  verified_at: string | null;
  subject: string | null;
  supersedes: string | null;
}

export interface KnowledgeCandidate {
  kind: KnowledgeKind | string;
  scopes: string[];
  title: string;
  summary: string;
  evidence: KnowledgeEvidence[];
}

export interface KnowledgeModel extends ReadMeta {
  entries: KnowledgeEntry[];
  candidates: KnowledgeCandidate[];
  total_entries?: number | undefined;
  total_candidates?: number | undefined;
  warnings?: string[] | undefined;
}

export type LoadPhase = "loading" | "error" | "ready";

export interface LessonWaiting {
  id: string;
  title: string;
  summary: string;
  status: string;
  author: string;
  evidence: string[];
  /** Only the human may decide it: it touches the rules, or the human wrote or kept it. */
  yours: boolean;
}

export interface LessonDecision {
  id: string;
  action: string;
  rule: string;
  reason: string;
  by: string;
  at: string;
  title: string;
  undone: boolean;
}

export interface KeptLesson {
  id: string;
  title: string;
  summary: string;
  modules: string[];
}

export interface LessonsModel {
  master: "on" | "off";
  waiting: LessonWaiting[];
  done: LessonDecision[];
  kept: KeptLesson[];
  drop_rules: string[];
}

/** The files a project protects: the built-in kinds and the list only the human sets. */
export interface ProtectedList {
  built_in: string[];
  paths: string[];
}

export interface TaskFile {
  name: string;
  size: number;
  modified: string;
  kind: "text" | "image" | "other";
}

export interface TaskLink {
  url: string;
  title: string;
  by: string;
  at: string;
  snapshot: string;
}

export interface TaskFiles {
  files: TaskFile[];
  links: TaskLink[];
}

export interface TaskFilePreview {
  name: string;
  kind: TaskFile["kind"];
  text: string | null;
  truncated: boolean;
  base64: string | null;
}

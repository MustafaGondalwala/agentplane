import { requestId } from "../format";
import {
  isRecord,
  normalizeAgents,
  normalizeConcerns,
  normalizeController,
  normalizeGates,
  normalizeHealth,
  normalizeHome,
  normalizeJoin,
  normalizeProject,
  normalizeProtected,
  normalizeKnowledge,
  normalizeLessons,
  normalizeProjectHealth,
  normalizeProjectList,
  normalizePulls,
  normalizeTaskCards,
  normalizeTaskDetail,
  normalizeTaskFile,
  normalizeTaskFiles,
  normalizeUsage,
  normalizeThreadDetail,
  normalizeThreads,
  normalizeTicketDetail,
  normalizeTickets,
  projectIdOf,
} from "./normalize";
import { USE_HEALTH_MOCKS, USE_TICKET_MOCK_OVERLAY } from "./mocks/mode";
import { mockProjectHealth } from "./mocks/health";
import { enrichTicketsWithMockFields } from "./mocks/tickets";
import type {
  JoinView,
  AgentListItem,
  Concern,
  ControllerModel,
  ControllerRow,
  DaemonStatus,
  GateDecisionName,
  GateItem,
  HomeModel,
  MasterPermissionLevel,
  SendBackResult,
  KnowledgeModel,
  LessonsModel,
  ProjectHealthModel,
  ProjectSummary,
  PullRequestRecords,
  ReplyStatus,
  TaskCard,
  TaskDetail,
  TaskFilePreview,
  TaskFiles,
  TaskList,
  UsageReport,
  ThreadDetail,
  ThreadStatus,
  ThreadSummary,
  TicketDetail,
  TicketSummary,
  ProtectedList,
} from "./types";

export class ApiClientError extends Error {
  readonly code: string;
  readonly status: number;
  readonly retryable: boolean;

  constructor(message: string, code: string, status: number, retryable: boolean) {
    super(message);
    this.name = "ApiClientError";
    this.code = code;
    this.status = status;
    this.retryable = retryable;
  }
}

/** The daemon returns 50 rows unless asked, and caps a page at 200 (docs/design/api.md §5). */
const LIST_LIMIT = 200;
/** The daemon caps a task page at 1000 rows. */
const TASK_PAGE_LIMIT = 1000;
const OPEN_TASK_STATES = [
  "intake",
  "assigned",
  "planning",
  "plan_review",
  "in_progress",
  "in_review",
  "final_gate",
  "blocked",
] as const;
const FINISHED_TASK_STATES = ["done", "cancelled"] as const;

export function projectPath(project: string, ...parts: string[]): string {
  const encoded = [encodeURIComponent(project), ...parts.map(encodeURIComponent)];
  return `/v1/projects/${encoded.join("/")}`;
}

/**
 * The session CSRF token the pair page stored (api/server.py, ADR-0002).
 *
 * localStorage is shared by the tabs of this origin only, port included. The cookie is not,
 * so the daemon never hands the token out again for a cookie.
 */
function csrfToken(): string | null {
  if (typeof localStorage === "undefined") return null;
  return localStorage.getItem("ap_csrf") || null;
}

/** Bidi embeddings, overrides and isolates: they reverse what a person reads. */
const BIDI = /[\u202a-\u202e\u2066-\u2069]/g;

const withoutBidi = (_key: string, value: unknown): unknown =>
  typeof value === "string" ? value.replace(BIDI, "") : value;

async function parseBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return {};
  try {
    return JSON.parse(text, withoutBidi) as unknown;
  } catch {
    return { message: text.replace(BIDI, "") };
  }
}

export const LOAD_NOT_ANSWERED = "The daemon is not answering. Start it again, then press Retry.";
/** A write whose answer never came may still have reached the daemon. */
export const SAVE_NOT_ANSWERED = "The daemon is not answering. Your decision may not have been saved. Reload to check.";
/** One line for a person who is signed out: the one command that gives a new link. */
export const SIGNED_OUT =
  "You are signed out. In a terminal, run agentplane dashboard.";

function errorFrom(body: unknown, response: Response): ApiClientError {
  const record = isRecord(body) ? body : {};
  const nested = isRecord(record.error) ? record.error : record;
  const code = typeof nested.code === "string" ? nested.code : "daemon_unavailable";
  const message =
    response.status === 401
      ? SIGNED_OUT
      : typeof nested.message === "string" && nested.message.length > 0
        ? nested.message
        : response.statusText || "Request failed";
  const retryable = typeof nested.retryable === "boolean" ? nested.retryable : response.status >= 500;
  return new ApiClientError(message, code, response.status, retryable);
}

export async function requestJson(
  path: string,
  init: { method?: string; body?: Record<string, unknown>; projectId?: string } = {},
): Promise<unknown> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (init.body) headers["Content-Type"] = "application/json";
  const writes = Boolean(init.method) && init.method !== "GET";
  const csrf = writes ? csrfToken() : null;
  if (csrf) headers["X-AgentPlane-CSRF"] = csrf;
  let response: Response;
  try {
    response = await fetch(path, {
      method: init.method ?? "GET",
      credentials: "same-origin",
      headers,
      body: init.body ? JSON.stringify(init.body) : null,
    });
  } catch (err) {
    throw new ApiClientError(writes ? SAVE_NOT_ANSWERED : LOAD_NOT_ANSWERED, "daemon_unavailable", 0, true);
  }
  const body = await parseBody(response);
  if (!response.ok) throw errorFrom(body, response);
  if (init.projectId && isRecord(body)) {
    const got = projectIdOf(body);
    if (got && got !== init.projectId) {
      throw new ApiClientError(
        `Refused data for project ${got} while this page is ${init.projectId}.`,
        "project_mismatch",
        409,
        false,
      );
    }
  }
  return body;
}

function withRequest(body: Record<string, unknown>, id?: string): Record<string, unknown> {
  return { request_id: id ?? requestId(), ...body };
}

export async function loadHome(): Promise<HomeModel> {
  const projectsBody = await requestJson("/v1/projects");
  let health: unknown = null;
  try {
    health = await requestJson("/v1/health");
  } catch (err) {
    if (!(err instanceof ApiClientError)) throw err;
  }
  return normalizeHome(projectsBody, health);
}

export async function loadProjects(): Promise<ProjectSummary[]> {
  return normalizeProjectList(await requestJson("/v1/projects"));
}

export async function loadProject(projectId: string): Promise<ProjectSummary> {
  const body = await requestJson(projectPath(projectId), { projectId });
  return normalizeProject(body, projectId);
}

export async function loadHealth(): Promise<DaemonStatus> {
  return normalizeHealth(await requestJson("/v1/health"));
}

export async function loadGates(projectId: string): Promise<GateItem[]> {
  const gates = normalizeGates(await requestJson(projectPath(projectId, "gates"), { projectId }));
  if (gates.every((gate) => gate.title !== gate.task_id)) return gates;
  // GET /gates returns no task title, so take it from the task list. A failed lookup keeps the id.
  const titles = await requestJson(`${projectPath(projectId, "tasks")}?limit=200`, { projectId })
    .then((body) => new Map(normalizeTaskCards(body).map((task) => [task.task_id, task.title])))
    .catch(() => new Map<string, string>());
  return gates.map((gate) =>
    gate.title === gate.task_id ? { ...gate, title: titles.get(gate.task_id) ?? gate.title } : gate,
  );
}

function pageTruncated(body: unknown): boolean {
  return isRecord(body) && body.truncated === true;
}

function newerCard(left: TaskCard, right: TaskCard): TaskCard {
  return left.updated_at >= right.updated_at ? left : right;
}

export async function loadTasks(projectId: string): Promise<TaskList> {
  const states = [...OPEN_TASK_STATES, ...FINISHED_TASK_STATES];
  const pages = await Promise.all(
    states.map((state) =>
      requestJson(
        `${projectPath(projectId, "tasks")}?state=${encodeURIComponent(state)}&limit=${TASK_PAGE_LIMIT}`,
        { projectId },
      ),
    ),
  );
  const byId = new Map<string, TaskCard>();
  let truncated = false;
  for (const [index, body] of pages.entries()) {
    const state = states[index];
    if ((state === "done" || state === "cancelled") && pageTruncated(body)) truncated = true;
    for (const card of normalizeTaskCards(body)) {
      const previous = byId.get(card.task_id);
      byId.set(card.task_id, previous ? newerCard(previous, card) : card);
    }
  }
  return { tasks: [...byId.values()], truncated };
}

export async function loadTask(projectId: string, taskId: string): Promise<TaskDetail> {
  return normalizeTaskDetail(
    await requestJson(projectPath(projectId, "tasks", taskId), { projectId }),
  );
}

export async function loadTaskFiles(projectId: string, taskId: string): Promise<TaskFiles> {
  return normalizeTaskFiles(await requestJson(projectPath(projectId, "tasks", taskId, "files"), { projectId }));
}

export async function loadTaskFile(projectId: string, taskId: string, name: string): Promise<TaskFilePreview> {
  return normalizeTaskFile(await requestJson(projectPath(projectId, "tasks", taskId, "files", name), { projectId }));
}

/** A file, a link, or a link with a snapshot file; the daemon names the human as author. */
export async function attachToTask(
  projectId: string,
  taskId: string,
  body: { name?: string; content_base64?: string; url?: string; title?: string },
): Promise<void> {
  await requestJson(projectPath(projectId, "tasks", taskId, "files"), { projectId, method: "POST", body });
}

export async function loadUsage(projectId: string): Promise<UsageReport> {
  return normalizeUsage(await requestJson(projectPath(projectId, "usage"), { projectId }));
}

export async function loadPulls(projectId: string, taskId: string): Promise<PullRequestRecords> {
  try {
    const body = await requestJson(projectPath(projectId, "tasks", taskId, "pulls"), { projectId });
    return normalizePulls(body);
  } catch (err) {
    if (err instanceof ApiClientError && (err.status === 404 || err.code === "not_found")) {
      const detailBody = await requestJson(projectPath(projectId, "tasks", taskId), { projectId });
      return normalizePulls(detailBody);
    }
    throw err;
  }
}

export async function loadThreads(
  projectId: string,
  status: ThreadStatus | "all",
  agent?: string,
): Promise<ThreadSummary[]> {
  const filter = status === "all" ? "" : `&status=${encodeURIComponent(status)}`;
  const who = agent ? `&agent=${encodeURIComponent(agent)}` : "";
  return normalizeThreads(
    await requestJson(`${projectPath(projectId, "threads")}?limit=${LIST_LIMIT}${filter}${who}`, { projectId }),
  );
}

export async function loadThread(projectId: string, threadId: string): Promise<ThreadDetail> {
  return normalizeThreadDetail(
    await requestJson(projectPath(projectId, "threads", threadId), { projectId }),
  );
}

export async function loadTickets(projectId: string): Promise<TicketSummary[]> {
  const tickets = normalizeTickets(
    await requestJson(`${projectPath(projectId, "tickets")}?include_closed=true&limit=${LIST_LIMIT}`, { projectId }),
  );
  // Live list always (including module). Overlay fills short_id/stale/links only.
  return USE_TICKET_MOCK_OVERLAY ? enrichTicketsWithMockFields(tickets) : tickets;
}

export async function loadProjectHealth(projectId: string, projectName?: string): Promise<ProjectHealthModel> {
  if (USE_HEALTH_MOCKS) {
    return mockProjectHealth(projectId, projectName ?? projectId);
  }
  return normalizeProjectHealth(
    await requestJson(projectPath(projectId, "health"), { projectId }),
  );
}

export async function loadKnowledge(projectId: string): Promise<KnowledgeModel> {
  try {
    return normalizeKnowledge(
      await requestJson(projectPath(projectId, "knowledge"), { projectId }),
    );
  } catch (err) {
    // A daemon older than this page. Say so; never fill the page with sample entries.
    if (err instanceof ApiClientError && err.status === 404) {
      throw new ApiClientError(
        "The running daemon cannot list knowledge. Restart it to get the current version.",
        err.code,
        err.status,
        false,
      );
    }
    throw err;
  }
}

export async function loadTicket(projectId: string, ticketId: string): Promise<TicketDetail> {
  return normalizeTicketDetail(
    await requestJson(projectPath(projectId, "tickets", ticketId), { projectId }),
  );
}

export async function loadConcerns(projectId: string): Promise<Concern[]> {
  try {
    return normalizeConcerns(
      await requestJson(projectPath(projectId, "tickets", "concerns"), { projectId }),
    );
  } catch (err) {
    // A missing route is not an empty list: saying "No concerns" would hide open ones.
    if (err instanceof ApiClientError && err.status === 404) {
      throw new ApiClientError("This daemon cannot list concerns yet.", err.code, err.status, false);
    }
    throw err;
  }
}

export async function loadController(projectId: string): Promise<ControllerModel> {
  return normalizeController(await requestJson(projectPath(projectId, "controller"), { projectId }));
}

export async function loadAgents(projectId: string): Promise<AgentListItem[]> {
  return normalizeAgents(await requestJson(projectPath(projectId, "agents"), { projectId }));
}

/** Give an agent the master rights. The daemon accepts this from the human only. */
export async function grantMaster(projectId: string, agentId: string): Promise<void> {
  await requestJson(projectPath(projectId, "agents", agentId, "actions", "grant"), {
    method: "POST",
    projectId,
    body: { tier: "master" },
  });
}

/** Set what the master may do in a project. Only a dashboard session can raise it. */
export async function setMasterPermission(projectId: string, value: MasterPermissionLevel): Promise<void> {
  await requestJson(projectPath(projectId, "settings"), {
    method: "POST",
    projectId,
    body: { key: "master.permission", value },
  });
}

export async function sendAsk(
  projectId: string,
  input: { to: string; text: string; order: boolean; options: string[]; request_id: string },
): Promise<ThreadDetail> {
  const body = await requestJson(projectPath(projectId, "threads"), {
    method: "POST",
    projectId,
    body: withRequest(
      {
        from_agent: "human",
        to_agent: input.to,
        to: input.to,
        question: input.text,
        text: input.text,
        order: input.order,
        options: input.options,
      },
      input.request_id,
    ),
  });
  return normalizeThreadDetail(body);
}

export async function replyToThread(
  projectId: string,
  threadId: string,
  input: { status: ReplyStatus; body: string; eta_minutes: number | null; choice?: string; request_id: string },
): Promise<ThreadDetail> {
  const payload: Record<string, unknown> = {
    author: "human",
    status: input.status,
    body: input.body,
  };
  if (input.eta_minutes !== null) payload.eta_minutes = input.eta_minutes;
  if (input.choice) payload.choice = input.choice;
  const body = await requestJson(projectPath(projectId, "threads", threadId, "replies"), {
    method: "POST",
    projectId,
    body: withRequest(payload, input.request_id),
  });
  return normalizeThreadDetail(body);
}

export async function closeThread(
  projectId: string,
  threadId: string,
  note: string,
  id: string,
): Promise<ThreadDetail> {
  const body = await requestJson(projectPath(projectId, "threads", threadId, "actions", "close"), {
    method: "POST",
    projectId,
    body: withRequest({ actor: "human", note }, id),
  });
  return normalizeThreadDetail(body);
}

export async function extendThread(projectId: string, threadId: string, note: string, id: string): Promise<ThreadDetail> {
  const body = await requestJson(projectPath(projectId, "threads", threadId, "actions", "extend"), {
    method: "POST",
    projectId,
    body: withRequest({ actor: "human", note, extra_minutes: 30 }, id),
  });
  return normalizeThreadDetail(body);
}

export async function decideGate(
  projectId: string,
  gateId: string,
  input: { decision: GateDecisionName; note: string; expected_head_sha: string | null; request_id: string },
): Promise<unknown> {
  const payload: Record<string, unknown> = {
    decision: input.decision,
    decided_by: "human",
    note: input.note,
  };
  if (input.expected_head_sha) payload.expected_head_sha = input.expected_head_sha;
  return requestJson(projectPath(projectId, "gates", gateId, "actions", "decide"), {
    method: "POST",
    projectId,
    body: withRequest(payload, input.request_id),
  });
}

export async function linkPullRequest(
  projectId: string,
  taskId: string,
  number: number,
  id: string,
): Promise<PullRequestRecords> {
  const body = await requestJson(projectPath(projectId, "tasks", taskId, "pulls"), {
    method: "POST",
    projectId,
    body: withRequest({ number, task_id: taskId }, id),
  });
  return normalizePulls(body);
}

export async function ticketAction(
  projectId: string,
  ticketId: string,
  action: "close" | "reject" | "verify",
  input: { note: string; passed?: boolean; request_id: string },
): Promise<TicketDetail> {
  const payload: Record<string, unknown> = {
    actor: "human",
    note: input.note,
    reason: input.note,
  };
  if (action === "verify") payload.passed = input.passed === true;
  const body = await requestJson(projectPath(projectId, "tickets", ticketId, "actions", action), {
    method: "POST",
    projectId,
    body: withRequest(payload, input.request_id),
  });
  return normalizeTicketDetail(body);
}

/** Remove one old agent, or every old agent when no id is given. Returns the ids removed. */
export async function removeAgents(projectId: string, agentId?: string): Promise<string[]> {
  const path = agentId
    ? projectPath(projectId, "agents", agentId, "actions", "remove")
    : projectPath(projectId, "agents", "actions", "remove-old");
  const body = await requestJson(path, { method: "POST", projectId, body: withRequest({}) });
  const removal = (body as { removal?: { removed?: unknown } } | null)?.removal;
  return Array.isArray(removal?.removed) ? removal.removed.map(String) : [];
}

export async function controllerAction(
  projectId: string,
  action: "nudge" | "alert" | "escalate" | "quarantine" | "release",
  input: { agent_id: string; note: string; to?: "master" | "human"; item?: string; request_id: string },
): Promise<ControllerRow | null> {
  const body = await requestJson(projectPath(projectId, "controller", "actions", action), {
    method: "POST",
    projectId,
    body: withRequest(
      {
        agent_id: input.agent_id,
        note: input.note,
        reason: input.note,
        to: input.to ?? null,
        item: input.item ?? input.agent_id,
      },
      input.request_id,
    ),
  });
  const record = isRecord(body) ? body : {};
  const row = isRecord(record.row) ? record.row : null;
  if (!row) return null;
  const model = normalizeController({ rows: [row], project: record.project, as_of: record.as_of, seq: record.seq });
  return model.rows[0] ?? null;
}

/** The text agentplane join prints for a role, and that role's context pack. */
export async function loadJoin(projectId: string, role: string): Promise<JoinView> {
  const path = `${projectPath(projectId, "join")}?role=${encodeURIComponent(role)}`;
  return normalizeJoin(await requestJson(path, { projectId }));
}

/** Take back an approval the master gave. The daemon accepts this from the human only. */
export async function sendBackApproval(
  projectId: string,
  gateId: string,
  note: string,
): Promise<SendBackResult> {
  const body = await requestJson(projectPath(projectId, "gates", gateId, "actions", "send-back"), {
    method: "POST",
    projectId,
    body: withRequest({ note }),
  });
  const record = isRecord(body) ? body : {};
  const revert = isRecord(record.revert) ? record.revert : null;
  return {
    ...(typeof record.revert_note === "string" ? { revert_note: record.revert_note } : {}),
    ...(revert && typeof revert.url === "string" ? { revert: { url: revert.url } } : {}),
  };
}

export async function loadLessons(projectId: string): Promise<LessonsModel> {
  return normalizeLessons(await requestJson(projectPath(projectId, "lessons"), { projectId }));
}

/** The daemon takes these from a dashboard session only: a session is the human. */
export async function decideLesson(
  projectId: string,
  action: "keep" | "drop" | "undo",
  body: { id?: string; action_id?: string; rule?: string; reason: string },
): Promise<void> {
  await requestJson(projectPath(projectId, "lessons", "actions", action), { method: "POST", projectId, body });
}

/** Let the master keep, merge and drop lessons, or stop it. */
export async function setMasterLessons(projectId: string, value: "on" | "off"): Promise<void> {
  await requestJson(projectPath(projectId, "settings"), {
    method: "POST",
    projectId,
    body: { key: "knowledge.master_lessons", value },
  });
}

export async function loadProtected(projectId: string): Promise<ProtectedList> {
  return normalizeProtected(await requestJson(projectPath(projectId, "settings"), { projectId }));
}

/** Replace the project's protected list. The daemon accepts this from the human only. */
export async function setProtectedPaths(projectId: string, paths: string[]): Promise<void> {
  await requestJson(projectPath(projectId, "settings"), {
    method: "POST",
    projectId,
    body: { key: "protected.paths", value: paths.join(",") },
  });
}

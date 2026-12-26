# Data contract: what each UI page needs from the daemon

Status: draft · Owner: ap-ux · For: ap-architect (folds into `docs/design/api.md`), ap-core (event kinds), ap-qa (test fixtures)
Companion: `information-architecture.md` (routes), `wireframes.md`, `wireframes-m13-m14.md`, `design-system.md` §6 (realtime rules)

This file says **what the UI reads and writes**. It does not fix endpoint names or the wire format; those are ap-architect's call. Names below are proposals so the UI and API can be discussed concretely.

---

## 1. Conventions (proposed)

- **Project scoped.** Every project page reads `/v1/projects/{project}/…`. The project id comes from the route. A response always echoes `project` so the UI can refuse a mismatch (PRD M6, K14).
- **Freshness.** Every read returns `as_of` (server time) and `seq` (last event sequence applied to the response). The UI uses `seq` to resume the stream.
- **Pagination.** Lists take `limit` (default 50, max 200) and `cursor` (opaque). Responses return `next_cursor` or null.
- **Errors.** Typed: `{code, message, project, retryable}`. Codes the UI branches on: `project_mismatch`, `not_found`, `forbidden_human_only`, `stale_head` (M13), `rate_limited` (nudge), `daemon_unavailable`, `session_expired`.
- **Auth (per ADR-0002 proposal).** Browser sends the session cookie (HttpOnly, SameSite=Strict). Write requests also need an `Origin` check and the per-session CSRF token in `X-AgentPlane-CSRF`. The pair page stores it in `localStorage` under `ap_csrf`, where every tab of the same origin (port included) reads it. No route returns it for a cookie.
- **Idempotency.** Every write carries a client `request_id`; repeating it returns the first result. Needed so a double-click or a retry after a lost response does not send two nudges or two decisions.
- **Times.** UTC ISO 8601 with offset. The UI formats them.

---

## 2. Event stream

`GET /v1/projects/{project}/events?since_seq=N` (proposed: server-sent events; resume from `since_seq`; heartbeat every 15 s).

Envelope (fields the UI uses):

| Field | Type | Use |
|---|---|---|
| `seq` | int, monotonic per project | ordering, resume, gap detection |
| `ts` | time | timestamps |
| `channel` | enum (the code's `VALID_CHANNELS`, `bus.py`): `chat`, `task`, `plan`, `review`, `qa`, `gate`, `alert`, `goal`, `system`, `ask`, `order`, `ticket`, `knowledge` | filter chips |

Channels whose direct events wake a listening agent (`WAKE_CHANNELS`): `ask`, `order`, `ticket`. The UI shows these three as "wakes an agent" in the activity feed.
| `kind` | string, e.g. `task.assigned` | which row to refresh |
| `from_agent`, `to_agent` | agent id or `all` or `human` | routing text in feeds |
| `task_id`, `thread_id`, `ticket_id` | optional id | row to refresh |
| `summary` | short text | feed line |
| `payload` | object, kind-specific | details only |

Event kinds already seen on the board (examples the UI must handle): `goal.created`, `goal.progress`, `task.assigned`, `task.done`, `gate.approved`, `ask.new`, `ask.reply`, `ask.closed`, `order.new`, `order.closed`, `alert.stuck.deaf`, `agent.stuck.summary` (one line for the quiet agents that block nobody), `knowledge.candidate`.

Kinds the new pages need that are **not** seen yet (to confirm with ap-core):

| Kind | Needed by |
|---|---|
| `gate.created`, `gate.decided` | Home attention, gates list, Gate 2 |
| `review.recorded` (with head SHA) | M13 review records |
| `qa.verdict` (with head SHA) | M13, Tasks & gates |
| `pr.linked`, `pr.head_moved`, `pr.ready`, `pr.merged` | M13 (stale verdict detection) |
| `listener.up`, `listener.down` | Agents, M14 controller |
| `agent.status_changed` (declared status) | M14 declared status |
| `agent.observed_state_changed` (monitor: `active`, `quiet`, `offline`) | M14 observed state (proposed name) |
| `lease.heavy_job.started`, `lease.heavy_job.ended` | M14 heavy badge (proposed names, from the local-ml lease) |
| `tool.started`, `tool.finished` (name only) | M14 current tool |
| `controller.reconciled` | M14 "last reconcile" and stale header |
| `ticket.created`, `ticket.moved`, `ticket.verified`, `ticket.closed` | Tickets |
| `thread.escalated`, `thread.closed` | Talk |
| `nudge.sent`, `escalation.sent`, `quarantine.set`, `quarantine.released` | M14 actions, audit |
| `project.registered`, `blueprint.approved` | Home, Settings › Onboarding |

---

## 3. Read models by page

Each model lists fields, the refresh events, and paging. "Refresh" means the UI updates the row or card whose id matches; it does not reload the page (`design-system.md` §6).

### 3.1 Home

**`HomeAttention`** (ranked across projects)
- `items[]`: `{id, project, kind (gate | alert | ticket | thread | mismatch | permission), severity (blocker | warn | info), title, since, link}`
- `items[]` holds only rows where the human acts. A master can be reached when an agent of tier `master` is working or waiting; while none can, the rows a master would see to are here and say what the human can do: a blocked task, a task without an owner, an expired question between agents (`thread`) and an agent the `deaf` rule names (`alert`, with `group` `stopped_chat`). An expired question the human asked, or was asked, is always here.
- `not_for_you[]`: rows that are listed and not counted, each with `group` and `note`: `stopped_chat`, `blocked_task` and `agent_question` while a master can be reached, and `not_ready`, a result that cannot be approved yet (with `from`), always. A blocked task already under `stuck[]` is not repeated here.
- A stopped chat's `since` is the later of the end of its listener and its last command.
- `deaf` rule: something for that agent alone waiting for `stuck_deaf_minutes`, its listener ended and its last command or hook event both older than that and than 10 minutes. An agent whose hooks say it is busy or running a tool is not deaf until it counts as stale. An agent counts as listening for 10 minutes after its listener ends.
- A `permission` item also has `agent_id`: an agent that registered with role `master` and has tier `worker`. Home offers an Allow button that posts `{tier: "master"}` to `POST /v1/projects/{project}/agents/{agent}/actions/grant`, which takes the human only.
- Refresh: `gate.*`, `alert.*`, `ticket.*`, `thread.escalated`, `listener.*`.

**`ProjectList`**
- `projects[]`: `{id, name, repo_label, open_tasks, pending_gates, agents_active, agents_total, listeners_up, listeners_total, last_activity_at}`; a project with no database has nulls; a project whose database cannot be read has readable false and nulls, and Home says it could not be read.
- Served by `GET /v1/projects`, which also returns `attention[]` and `not_for_you[]` (as `HomeAttention` items), `in_progress[]` (`{id, project, title, link}` for each task in progress, linking to its task page), `coordination` and `as_of`.
- A gate item in `attention[]` also carries `task_title`, `what` (`plan` or `result`), `from` (who the task is with) and `size` (`Small`, `Big`, or null without a plan).
- `stuck[]` (`{id, project, title, why, since, link}`): open tasks that do not wait for the human and have not changed for 3 days, oldest first. `not_started[]` (`{id, project, title, link}`): new tasks with no owner. While no master can be reached, blocked tasks leave `stuck[]` and `not_started[]` is empty: those rows are in `attention[]`. Each project says `has_master`, and `indexed` (whether it has a search index).
- Refresh: any event in that project (coalesced per project).

**`CoordinationSummary`**: `agents_active, tickets_open, threads_open` across projects.

**`DaemonStatus`**: `{state, version, port, schema_version, doctor: [{check, ok, detail}]}`. Refresh: every 30 s (no event).

### 3.2 Project overview

**`ProjectOverview`**
- `attention[]`: same shape as `HomeAttention` items, filtered to this project.
- `board_counts`: `{intake, plan, gate1, dev, rev_qa, gate2, done}` (integer per stage).
- `controller_summary`: `{violations, quarantined, last_reconcile_at}`.
- `checks`: `{blueprint_approved (bool), last_test_gate: {status, duration_s, at} | null}`.
- `resources`: `{memory_free_gb, load_1m, cpus, disk_free_gb}` (system, not project). Optional adapters later.
- `recent[]`: last 10 events, `{ts, kind, summary}`.
- Refresh: `task.*`, `gate.*`, `controller.reconciled`, `listener.*`, `system` events for resources (every 10 s, no event).

### 3.3 Controller (M14)

**`ControllerTable`** (one row per agent) — used by the Agents page via `GET /v1/projects/{project}/controller`.
- `rows[]`: `{agent_id, role, tier, listener: {state: up|down|none, since}, last_activity_at, current_tool: {name, started_at} | null, declared_status (idle | busy | blocked; set by the agent, proposed), observed_state (active | quiet | offline; derived by the monitor, proposed), mismatch_text (text or null), heavy_job: bool (local-ml lease; a badge, not a status), inbox: {count, oldest_at}, violations[]: {rule, text, threshold, threshold_source (settings | origin_default)}, eta: {owed_item_id, eta_at, late_by_s} | null, nudge: {last_sent_at, next_allowed_at} | null, quarantined: bool}`
- Monitor-to-`observed_state` mapping (proposed): monitor `busy`, `in_tool` -> `active`; `idle`, `stale` -> `quiet` (`stale` also triggers the `stale` rule violation); `offline`, `unknown` -> `offline`.
- `summary`: `{violations, quarantined, last_reconcile_at, stale: bool}`
- `name_clash_at`: on a row whose listener is up, when a second chat took the same name within the last day. `GET …/settings` also returns `protected_built_in`, the built-in kinds of protected file, for the Agents page.
- `agent_status` (`working` | `waiting` | `not reachable` | `gone`): on each agent row of the status and health answers. It is the one status a screen shows (ADR 0004); `observed_state` stays as data.
- Refresh: `listener.*`, `tool.*`, `agent.status_changed`, `ask.*`, `ticket.*`, `controller.reconciled` (every 10 s).
- Sort fixed by the server (violations, then agent id). The UI does not reorder rows while one is expanded.

**Actions (writes)**: `nudge(agent)`, `alert(agent)`, `escalate(item, to: master | human, note)`, `quarantine(agent, note)`, `release(agent, note)`. Each returns the new row state.

### 3.3b Project Health (v0.2 U1 / lane E)

**Read:** `GET /v1/projects/{project}/health` (E1; confirmed by ap-core). Daemon `GET /v1/health` stays liveness-only and is not this page.

**Envelope:** `{project: {id, name, source}, health: {generated_at, lease | null, items[], agents[], alerts[]}}`. `normalizeProjectHealth` accepts that envelope or a bare top-level / inner `health` object. Since U1b the page reads this route (`USE_HEALTH_MOCKS = false`); the fixtures in `mocks/health.ts` are for tests only.

**`health.agents[]`** (controller table rows):
- `agent_id`, `role`, `tier`, `parent`, `runtime`
- `declared_status` (agent-set)
- `observed_activity` (`active` | `quiet` | `offline`)
- `state` (presence detail)
- `listener` (`up` | `down`)
- `last_tool`, `tool_started_at`
- `inbox` (count only; not an age)
- `heavy_job`, `last_event`, `last_event_at`, `state_since`, `last_mcp_at`
- hourly counters: `tools_1h`, `tools_24h`, `failures_24h`, `prompts_24h`, `tokens_1h`, `tokens_24h`
- `alerts` (rule name strings for that agent)

**`health.items[]`** (work items feeding overdue ETA and policy findings):
- `item_id`, `kind` (`agent` | `thread` | `ticket` | `task` | `gate`), `owner`, `status`, `health`, `eta_at`, `priority`, `blocked_by`, `next_step`, `next_actor`, `auto_action`, `details`, `updated_at`
- The page lists every item whose `health` is not `ok`, with `next_step` and `details`
- Other values: `deaf`, `quiet`, `mismatch`, `escalated`, `waiting_qa`, `waiting_human`, `waiting_review` (a task in review waits for the agent that may record the verdict), `reviewer_deaf` (that agent has no listener)
- Overdue ETAs: `health === "overdue_eta"` with `eta_at` set
- Policy findings: `health` in `unowned_paths` | `wrong_worktree` | `wrong_project` | `pr_not_draft` (`details` is an object such as `{paths, rule}`; the UI prints every key except `rule`)
- Sources: `pr_not_draft` comes from the task's linked pull requests (ready without a QA PASS on the current head); `unowned_paths` from the files named at submit-work. `wrong_worktree` and `wrong_project` fire only when a client reports `worktree` or `bound_project` metadata at register, and no agentplane client does in 1.0.0. A wrong project is refused at the MCP and CLI boundary

**`health.alerts[]`:** open alerts only — `{id, agent_id, rule, detail, opened_at}`. Cleared alerts are not returned. **No alert-history field in E1.**

**`health.lease`:** `{owner, acquired_at, expires_at}` or `null`.

**Out of scope for E1 (do not require in the UI):** knowledge health (work closed without a report, curator queue age, stale entries per module) lands in a later controller increment after lane C.

Refresh: same as controller (`listener.*`, `tool.*`, `agent.*`, `ask.*`, `ticket.*`, `controller.reconciled`) plus `alert.*`.

### 3.4 Agents

**`AgentList`**: `items[]`: `{agent_id, role, tier, parent, declared_status (idle | busy | blocked), observed_state (active | quiet | offline), heavy_job, listener_state, last_activity_at, inbox_count, open_tasks_count, bound_project}`. Filters: `active | needs_attention | inactive | all` (server-side). `observed_state` uses the same monitor mapping as `ControllerTable` (§3.3).

**`AgentDetail`**: `{agent (as above), files_touched[] (recent, path + time), open_tasks[], mail_or_inbox[], knowledge_brief (optional, later), context_modules[]}`.

Refresh: `agent.*`, `listener.*`, `task.*` for that agent, `ask.*` addressed to it.

### 3.5 Talk

**`ThreadList`**: `items[]`: `{thread_id, kind (ask | order), from_agent, to_agent, subject, status (open | answered | escalated | closed), eta_at, eta_late, round, max_rounds, updated_at}`. Filters: `open | answered | escalated | closed`, one per thread status.

Thread statuses are the code's `THREAD_STATUSES` (`talk.py`): `open`, `answered`, `escalated`, `closed`. Reply statuses are a different set and appear only on messages: `working`, `blocked`, `done`, `answered`, `declined` (`REPLY_STATUSES`). `working` and `done` are never a thread status.

**`ThreadDetail`**: `{thread (as above), options[], messages[]: {msg_id, author, role (question | reply), status_line, body, created_at, eta_at, choice}}`. When `options` is not empty the reply form offers them, and the picked one is sent as `choice`.

Writes: `send_ask(to, text, options?, order: bool, request_id)` (order only for human, or master); `reply(thread, status, body, eta_minutes?, choice?)`; `close_thread(thread, note)`; `extend_thread(thread)` (human/master).

### 3.6 Tickets

**`TicketList`**: `items[]`: `{ticket_id, severity, title, owner, state, qa_agent, updated_at, module, short_id, eta_at, stale, task_id, pr_numbers[], knowledge_ids[]}`, where `state` is one of the code's `TICKET_STATES` (`tickets.py`): `reported`, `triaged`, `assigned`, `fixing`, `fixed`, `verified`, `closed`, `rejected`, `duplicate`. `closed`, `rejected` and `duplicate` are terminal (`TERMINAL_STATES`).

Lane E additions (U2 / U2b / E1):
- `module` — **live from the API** (string or null → UI group **unassigned**). The UI must not invent or overlay `module`.
- `short_id` (display id such as `T-12`; fall back to `ticket_id` when absent) — **live from the API** after E1 (`short_n` → `T-{n}`). Do not overlay.
- `eta_at` (ISO time or null) — live when present
- `stale` (bool; severity age limit crossed) — may be UI-overlay until the server field exists
- `task_id`, `pr_numbers[]`, `knowledge_ids[]` (links shown on the list) — may be UI-overlay until the server fields exist

Filter groups (UI only, derived from the states above):
- **Open:** `reported`, `triaged`, `assigned`, `fixing`
- **Awaiting verify:** `fixed` (QA verifies it to `verified`)
- **Closed:** `verified` (ready to close), `closed`, `rejected`, `duplicate`

Extra chips (client-side until query params exist): **Mine** (`owner` equals the viewer), **Stale** (`stale === true`). List layout: group by `module`, then by `state`.

`filed`, `started`, `verify` and `verified` as a verb are not ticket states; the UI must not show them as state names.

**`TicketDetail`**: `{ticket (as above), root_cause, acceptance[], evidence[], changed_files[], timeline[]}`.

**`Concerns`**: `items[]`: `{concern_id, raised_by, status (open | accepted | declined), created_at}`.

Writes: `close(ticket, note)`, `reject(ticket, reason)`, `triage/assign` (master/human), `verify(ticket, passed, note)` (QA only).

### 3.6b Knowledge (v0.2 U3 / lane C)

**Read:** `GET /v1/projects/{project}/knowledge` (`?limit=`). Read only; newest first. It also returns `total_entries`, `total_candidates` and `warnings[]`. Every candidate has status `proposed`; candidate text is shown as plain text only.

**`KnowledgeModel`:** `{entries[], candidates[], as_of, seq, project_id, project_name}`

**`entries[]` (`KnowledgeEntry`):**
- `id`, `kind` (`gotcha` | `invariant` | `decision` | `contract` | `benchmark`)
- `scopes[]` (UI module group = first scope, or **unscoped**)
- `title`, `summary` (max 600 chars)
- `evidence[]`: `{path, start_line, end_line, line_hash}` (range/hash optional)
- `author`, `status` (`proposed` | `active` | `needs_review` | `superseded`)
- optional: `verified_at`, `subject`, `supersedes`

**`candidates[]`:** `{kind, scopes, title, summary, evidence[]}` — at most three per report; append-only queue with no pagination yet.

UI layout: group entries by module (first scope) then status; separate Candidates section with evidence links. Refresh (when live): `knowledge.*`.

Packs show only `active` entries; the Knowledge page shows all statuses.

**#74 note:** B2/C1 landed packs, checkpoints, and `KnowledgeSink.accept_report` — still **no** `GET /v1/projects/{p}/knowledge` list route. UI stays on `USE_KNOWLEDGE_MOCKS`.

### 3.6c Search (stub)

**Read (proposed):** `GET /v1/projects/{project}/search?q=…` (hybrid / keyword fallback, lane D) — **not on main yet**.

UI: `/p/{project}/search` is a stub page (header Search link + empty state) until that route ships. No query UI and no mock hit list until the contract is confirmed.

### 3.7 Tasks and gates (SDLC board)

**`TaskBoard`**: `columns[]: {stage, cards[]}`; card = `{task_id, title, module, assignee, reviewer, qa_agent, state, next_action, blocked_reason, updated_at}`, where `next_action` is one sentence that names who acts next (`services/task_next.py`, the same rule the `next:` lines use), and `blocked_reason` is the reason of a `blocked` task (null otherwise). Task payloads (`GET /tasks/{id}`) carry the same two fields. Where `state` is one of the code's `TASK_STATES` (`workflow.py`): `intake`, `assigned`, `planning`, `plan_review`, `in_progress`, `in_review`, `final_gate`, `done`, `blocked`, `cancelled`.

Board columns are a UI grouping of `TASK_STATES`, not states of their own:

| Board column | `TASK_STATES` shown in it |
|---|---|
| Intake | `intake`, `assigned` |
| Plan | `planning` |
| Gate 1 | `plan_review` (waiting for the human's plan approval) |
| Dev | `in_progress` |
| Rev/QA | `in_review` |
| Gate 2 | `final_gate` (waiting for the human's final decision) |
| Done | `done` |

- `blocked` and `cancelled` are **not columns**. A task in `blocked` keeps its column (the one it was in before blocking, from `prev_state`) and shows a "Blocked" badge with the reason. A task in `cancelled` is hidden from the board by default and shown under the filter "Cancelled".
- Gate 1 and Gate 2 are the two human gates (`plan_review` and `final_gate`); the column names are the UI's wording, the server states are the code's.

**`TaskDetail`**: `{task, plans[] (id, version, summary, steps, test_plan, validation: {passed, total, scope_violations[], lock_conflicts[]}), decisions[] (gate, decided_by (human | agent), decision, note, at), artifacts[], history[]}`.

**`PullRequestRecords`** (M13; shown on Gate 2 and in task detail):
- `prs[]`: `{number, title, state (draft | ready | merged | closed), head_sha, ci: {status (pending | pass | fail), checks[]}, reviews[]: {reviewer, verdict (approved | changes_requested), head_sha, at}, qa: {verdict (PASS | FAIL | none), head_sha, at} | null, stale: bool}`
- `gate2_ready: bool`, `gate2_blockers[]` (text reasons: draft, no current PASS, CI failing, stale verdict). The UI shows the reasons, it does not compute them. A task with no linked PR has `gate2_ready: true` and no blockers; when PRs are linked, at least one must not be closed.
- Refresh: `review.recorded`, `qa.verdict`, `pr.*`.

Writes: `link_pr(task, number)`, `decide_gate(gate, decision, note, expected_head_sha?)`. The server refuses a Gate 2 approval when `gate2_blockers` is non-empty, and the UI shows the refusal text.

### 3.8 Gates (filtered list)

**`GateList`**: `items[]`: `{gate_id, gate (1 | 2), task_id, title, requested_at, age, blockers[]}`. Refresh: `gate.*`.

### 3.9 Activity (EventBus)

**`ActivityFeed`**: cursor-paged events, newest first, filter by `channel`, `from_agent`, `task_id`. Shows the envelope fields in §2. Load-more, not infinite scroll.

### 3.10 Audit

**`AuditList`**: cursor-paged `{ts, agent_id, kind (change | decision | lock | test | note | agent_* | bg_*), summary, files[]}`. Filters: agent, kind, text, time range; all filters in the query string.

### 3.11 Settings

**`ProjectSettings`**: `{id, name (read-only in v0.1), repo_label, alert_thresholds: {deaf_min, stale_min, silent_min, tool_min, waiting_min, source: settings | origin_default}}`. Write: `update_thresholds` (applies to new alerts only).

**`Blueprint`**: `{size (lean | recommended | full), roles[], approved: bool, approved_by: human | null, join_prompts[]: {agent_id, text}}`.
Write: `approve_blueprint(size, approver)`. **Human only.** The server rejects agent sessions with `forbidden_human_only` (PRD M7).

---

## 4. Writes: request checks the server must enforce

| Write | Checks (server) | Result the UI shows |
|---|---|---|
| Send ask / order | Recipient registered in this project; order only for human or master | Thread row appears; refusal text on error |
| Reply | Thread open; status enum valid; `eta_minutes` required for `working` | Updated thread |
| Decide gate | Human-only (per ADR-0002 session); Gate 2 blocked when `gate2_blockers` non-empty; `expected_head_sha` must match the current head if sent | Gate state; refusal reasons |
| Link PR | PR exists in the project's repo | PR row added |
| Nudge | Rate limit 1 per agent per 10 min | Row shows "nudged HH:MM" or the wait time |
| Quarantine / release | Human or master; note required | Row state |
| Approve blueprint | Human only | Banner clears |
| Project switch / add | Path exists; id unique | Home row |

All writes return the affected object's new state, so the UI updates without a refetch.

---

## 5. Open questions for ap-architect and ap-core

1. Event kinds in §2 (the "not yet seen" table): confirm names and payload fields, especially `review.recorded` and `qa.verdict` carrying `head_sha`.
2. `expected_head_sha` on gate decisions: wanted for M13 so an approval cannot apply to a head that moved after the view was loaded. Proposal: yes.
3. Session and CSRF details (ADR-0002): is a CSRF token needed beyond SameSite=Strict plus `Origin`?
4. Controller rules (M14): are the rule names and thresholds in §3.3 the full set for v0.1 (`deaf`, `silent`, `stale`, `declared busy but observed quiet or offline`, `ETA passed`, `start without ETA`)? The status vocabulary is proposed (with ap-architect): declared `idle | busy | blocked`; observed `active | quiet | offline` (mapped from monitor states per §3.3); heavy work is `heavy_job`, not a status; registry values `done` and `running_heavy` are removed (a finished agent deregisters). Deterministic, no LLM (K4).
5. Pagination: cursor on `seq` for the activity feed, or on `created_at`? Proposal: `seq`, since it is already ordered.
6. Whether `ControllerTable` is one endpoint or per-agent detail; proposal: one endpoint, plus `AgentDetail` for depth.

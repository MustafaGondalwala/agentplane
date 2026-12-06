# Dashboard inventory: what exists today and what to keep

Status: draft for Gate 1 · Owner: ap-ux · Reviewers: ap-architect (structure), ap-qa (test surface)

## 1. Scope and method

The source is the legacy hub dashboard in the `demon` repo (`scripts/hub_dashboard.py`, about 2,600 lines). It is a single Python file with inline HTML, CSS and JavaScript, served by a stdlib `ThreadingHTTPServer` on `127.0.0.1:8765`. No code was changed in that repo (migration rule K9).

Layout of that file, by line range:

| Lines | Content |
|---|---|
| 1–433 | Python: state readers, snapshot builders, plane/controller glue |
| 434–812 | HTML shell and CSS (dark theme, cards, pills, KPI tiles) |
| 815–2145 | Inline JavaScript: renderers, actions, SSE and 3-second polling |
| 2146–2550 | `HubDashboardHandler`: GET and POST routes under `/api/*` |

Runtime behaviour today:

- The page polls `GET /api/snapshot` every 3 s (`setInterval(refresh, 3000)`) and also opens `EventSource('/api/events')`. A "Pause (3s)" button stops the polling only.
- Every poll re-renders most regions with `innerHTML`. Nothing is diffed.
- There is no authentication. POST routes (release lock, quarantine, run tests, live tick, gate decisions, bus publish) accept any request that reaches the server. The default bind is loopback, but `--host` changes it without any warning.

## 2. Panels and actions

Legend for the decision column: **Keep** (moves to the new UI as is), **Move** (kept, but to another page or level), **Merge** (combined with another panel), **Drop** (not carried over; see the reason).

Page targets refer to the proposed IA in `information-architecture.md`: Home (cross-project), and per project: Overview, Agents & activity, Talk, Tickets, Tasks & gates, Knowledge, Settings.

### 2.1 Header and global status

| # | Element (today) | Data | Actions | Decision | Target / note |
|---|---|---|---|---|---|
| H1 | Title "demon Agent Hub" | static | — | Move | App shell title, project name taken from the registry |
| H2 | Git meta line: branch@head, dirty files, RustFS UP/OFF | git, storage probe | — | Move | Project Overview. RustFS is a demon-only adapter, so it becomes an optional project widget |
| H3 | SSE status pill | client state | — | Keep | Global connection indicator (connected / reconnecting / polling) |
| H4 | "Run Fast Test Gate" | `POST /api/run-tests` | runs fast tier | Move | Project Overview "Checks" card; needs a confirm-free but logged run |
| H5 | "Pause (3s)" | client state | toggles polling | Keep | Becomes "Live updates on/off" in the global bar |
| H6 | "Refresh now" | client | re-fetch | Keep | Global; mostly redundant once live updates work |
| H7 | "updated hh:mm:ss" | snapshot time | — | Keep | Per-panel freshness ("updated 4 s ago") instead of one global clock |

### 2.2 Local-ML guard banner and KPI tiles

| # | Element | Data | Decision | Target / note |
|---|---|---|---|---|
| G1 | Banner: "LOCAL-ML GUARD: SAFE/BLOCKED", blockers, warnings, RAM avail, swap, load | `system_health` | Move | Home "resource health" strip plus project Overview. The guard is a shared machine resource, so it is not owned by one project |
| K1 | KPI "Unified RAM available" with bar | system health | Keep | Home resource strip |
| K2 | KPI "CPU load & disk" | load, disk free | Keep | Home resource strip |
| K3 | KPI "LLM spend today" with daily cap | LLM ledger | Move | Settings > Budgets, or a widget. Only shown when an LLM adapter is configured |
| K4 | KPI "Kaggle GPU quota (ledger)" | GPU ledger | Drop from core | Project-specific adapter. Becomes an optional widget, not a core tile |
| K5 | KPI "Coordination state": active agents, locks, bg running | snapshot | Keep | Home. This is the cross-project summary |

### 2.3 Attention and human gates

| # | Element | Data | Actions | Decision | Target / note |
|---|---|---|---|---|---|
| A1 | HITL Action Center: pending gates, plan/QA preview, Approve / Changes / Reject with optional note | `plane_task.pending_gates` | `decide_gate` | Keep, top priority | Home "Attention" list, and Tasks & gates. Hidden today when empty; the new UI shows an explicit "no pending gates" state |
| A2 | Master Controller health table: priority, item, health, next actor, next step | controller plan (15 s) | Refresh plan (observe), Reconcile now (assist), Copy bootstrap prompt, Quarantine | Keep, Move | Home "Attention" (cross-project) and project Overview. "Reconcile now" and "Quarantine" get a preview and a confirm step (today: no confirm on either) |
| A3 | Controller meta: QA chip, lease holder | controller | — | Keep | Project Overview |
| A4 | Activity alerts block | activity monitor | — | Keep | Home attention feed |

### 2.4 Goals, tasks and the SDLC board

| # | Element | Data | Actions | Decision | Target / note |
|---|---|---|---|---|---|
| T1 | Add goal (title input) | plane | `POST /api/plane/goal` | Keep | Tasks & gates, "New goal" in the page header |
| T2 | Preview tick / Run live tick | master tick | `POST /api/plane/tick` (dry run or live) | Move, change | Settings > Automation. Today the mode is chosen with a `confirm()` whose OK means "live" and Cancel means "dry run". That is ambiguous; replace it with an explicit mode toggle and a preview diff |
| T3 | Auto-watcher start/stop, status pill | watcher thread | `POST /api/plane/watcher` | Move | Settings > Automation, with the live/dry-run choice shown next to it |
| T4 | Run improver | improver | `POST /api/plane/improve` | Move | Settings > Automation |
| T5 | Goal cards with stepper (9 stages) and goal filter | goals + tasks | click to filter | Keep | Tasks & gates. The stepper needs a text equivalent for screen readers |
| T6 | New task form: title, goal, module, role, assignee (datalist) | plane | `POST /api/plane/task` | Keep | Tasks & gates. Assignee from the registry, not a free-text datalist |
| T7 | Tasks table: title, state, owner, actions | plane | Copy brief, Wake (confirm), Scope check, Block (prompt), Unblock | Keep | Tasks & gates. Actions move into a row menu or the task detail view |
| T8 | Task detail / artifacts preview (`<pre>`) | task artifacts | — | Move | Task detail view (route per task) instead of a pre block under the table |
| T9 | Copy worker brief | plane | client clipboard | Keep | Task detail |
| T10 | Wake worker | `POST /api/plane/dispatch` | background run | Keep | Task detail, with confirm and progress from the event stream |

### 2.5 EventBus feed

| # | Element | Data | Actions | Decision | Target / note |
|---|---|---|---|---|---|
| E1 | Channel filter pills: all, gate, task, review, qa, chat, alert | bus events | filter | Keep | Activity feed with the same filters; pills become real buttons |
| E2 | Publish event: "Bus to" select (hardcoded agent names) and message | `POST /api/plane/bus` | publish | Keep, change | "To" picker from the live registry, with "all" as an option. Hardcoded names are stale |
| E3 | Events table (up to a fixed count) | bus | — | Keep | Activity page. Needs pagination or a cursor, not a fixed slice |

### 2.6 Activity, agents and resources

| # | Element | Data | Actions | Decision | Target / note |
|---|---|---|---|---|---|
| V1 | Activity table: agent, state, tool, listener, inbox | activity | — | Keep | Agents & activity |
| V2 | Registered agents table with filter pills (Active, Open tasks, Inactive, All) | registry | Inspect | Keep | Agents & activity. The filter pills need real buttons and URL state |
| V3 | Org tree in a `<pre>` block | registry hierarchy | — | Move | Indented tree component with keyboard navigation |
| V4 | Agent detail: tabs Files, Open tasks & mail, Knowledge, Context & modules; Copy context brief | `agent/detail` | tab switch, copy | Keep | Agent detail page (route per agent). Tabs as a proper tablist |
| V5 | Background jobs: filter pills, SVG bar graph (click to inspect), table | bg activity | Inspect, Copy command, Show completed | Later (F27) | Not v0.1 nav (PR #4 F27). When it returns, the graph needs an accessible table alternative |
| V6 | Background job detail | bg job | Inspect agent, Copy command, Close | Keep | Side drawer on the jobs table |
| V7 | Locks table: scope, owner, reason, TTL | locks | Release (confirm) | Later (F27) | Not v0.1 nav (PR #4 F27). When it returns: a "Resources & locks" section; the `local-ml` pill is hardcoded today and should become a tag on any heavy resource |

### 2.7 Talk and tickets

| # | Element | Data | Actions | Decision | Target / note |
|---|---|---|---|---|---|
| R1 | Agent chips with listener state | registry + listeners | — | Keep | Talk and Agents & activity |
| R2 | Tickets table: state, title, Close / Reject (prompt) | tickets | `humanTicket` | Keep | Tickets page. Reject and Close need a real note field, not `prompt()` |
| R3 | Concerns list | concerns | — | Keep | Tickets page, "Concerns" tab (QA intake) |
| R4 | Live threads table: status, Extend, Close (prompt) | threads | `humanThread` | Keep | Talk page |
| R5 | Human ask form: to, text, options, order checkbox | — | `POST /api/plane/ask` | Keep | Talk page composer. Recipient from the registry |
| R6 | Explanatory line about the QA-gated flow | static | — | Move | Empty state and onboarding help, not a permanent paragraph |

### 2.8 Mailbox, knowledge and audit

| # | Element | Data | Actions | Decision | Target / note |
|---|---|---|---|---|---|
| M1 | Mailbox table: time, route, kind, status, subject, Copy prompt, Resolve, read modal | mailbox | read, resolve, copy prompt | Merge | Talk page, "Legacy mail" (read and resolve only). Work items now use tickets and talk (see Q1) |
| M2 | Mailbox send form: to (hardcoded), kind, subject, body | — | `POST /api/mail/send` | Drop (pending Q1) | Replaced by Talk composer for new messages |
| M3 | Knowledge table with role filter and free-text filter | knowledge store | filter, copy context pack | Later (F27) | Not v0.1 nav (product decision, PR #4 F27). Later section, not core |
| M4 | "Copy context pack" request | `/api/knowledge/pack` | copy | Later (F27) | Not v0.1. When it returns, it must take the project from the route; the request hardcodes a project series and chapter today |
| M5 | Add knowledge entry form (id, kind, scopes, title, summary) | — | `POST /api/knowledge/add` | Move, change | Knowledge page, as "Propose entry". Writes go through the review flow, not straight into the store (see Q2) |
| M6 | Audit trail: agent, kind, search, table | audit log | filter | Keep | Project page "Audit", URL-addressable filters |

## 3. Cross-cutting problems to fix in the rewrite

1. **Whole-region re-render every 3 s.** Focus, selection and half-typed input are lost on each poll. The new UI should keep a client store, apply SSE deltas, and re-render only changed rows.
2. **Inline `onclick` with string interpolation.** The `esc()` helper escapes quotes, which makes the current code safe for ids, but it is brittle. Use `data-*` attributes and one delegated listener.
3. **Hardcoded single-project content.** Title, the series and chapter in the knowledge pack request, the master id, the agent option lists, the RustFS and Kaggle tiles, and the ML guard all assume one project. These must come from the project registry or from adapters.
4. **Inconsistent confirmation of actions.** Some actions use `confirm()`, some use `prompt()`, and some have no confirm at all (Quarantine, Reconcile now, Resolve mail, Add entry, Publish event to all). Define one rule for destructive, live and fan-out actions (section 4 of `design-system.md` will hold it).
5. **Ambiguous dry-run vs live mode.** The watcher and live tick choose the mode through `confirm()`. The new UI needs a visible mode indicator and a preview before a live run.
6. **Unauthenticated POST routes.** The server does not check any token. The new daemon design (K4) needs a bearer token on every write route, and ap-architect should confirm this in the API design (`docs/design/api.md`).
7. **Accessibility.** Filter "pills" are `<span>` elements with `onclick`. Action links are `<a href="#">`. Status is shown by colour alone in several places. The SVG graph has no text alternative. The org tree is ASCII. None of these work with a keyboard or a screen reader.
8. **Length and navigation.** About 15 cards sit on one scroll, with no navigation, no anchors and no URLs for views. Mailbox, knowledge and audit sit at the bottom and are hard to reach.
9. **Hidden empty states.** The HITL center is `display:none` when empty. The user cannot tell "no gates" from "not loaded yet".

## 4. Keep / merge / drop summary

- **Keep as is (or nearly):** HITL gates, controller health table, goals and task board, bus feed, activity and agents, tickets, threads, audit trail.
- **Later, not v0.1 nav (product decision, PR #4 F27):** background jobs, locks, knowledge table and knowledge pack.
- **Move:** header git and RustFS meta, guard banner, tick and watcher controls, improver, test gate, LLM spend, org tree, task artifacts preview.
- **Merge:** mailbox read and resolve into Talk; the three resource KPI tiles into one resource strip.
- **Drop from core:** Kaggle quota tile and RustFS status as core elements (kept only as optional project widgets); the mailbox send form, pending Q1.

## 5. Open questions (need an answer from the master or the human before Gate 1)

- **Q1. Mailbox.** The plane already says tickets and talk replace mail for work items. Should the markdown mailbox stay at all? Proposal: keep read and resolve for history, drop sending.
- **Q2. Knowledge writes.** Should "Add entry" stay a direct write, or should all entries go through proposal and review, as the knowledge-capture design says? Proposal: review only.
- **Q3. First projects.** Which projects are in the first multi-project release? This decides how many adapter widgets (resource, spend, storage) the UI must support on day one.

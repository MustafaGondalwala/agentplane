# Information architecture

Status: draft for review · Owner: ap-ux · Reviewers: ap-product (PRD M6, M7, M10, J6), ap-architect (URLs, API), ap-qa (test surface)
Inputs: `inventory.md` (this folder), PRD `docs/product/prd.md` and feature inventory F27 (PR #4)

## 1. Principles

1. **The project is always explicit (K14, PRD M6).** Every page shows the project name in the header and carries the project id in its URL. There is no silent default project. A page for an unknown project shows an error, never another project's data.
2. **Attention first.** The home page answers "what needs me now?" before it shows anything else: pending gates, alerts, tickets waiting for triage or verify, threads that escalated.
3. **The human's control surface (M10).** The dashboard is where a human approves gates, reads the board, talks to agents and reads tickets. It is not a monitoring wall.
4. **Fewer pages in v0.1.** Only what the PRD marks as a Must or Should is in navigation. Locks, background jobs and the knowledge pack are "later" (PR #4, F27) and are not in the v0.1 nav.
5. **One project per view.** A cross-project view exists only on Home, and it links into one project at a time.

## 2. Site map

```
/                                   Home (all projects)
/projects/new                       Add project (register a repo)
/p/{project}/                       → redirects to /p/{project}/overview
/p/{project}/overview               Project overview
/p/{project}/agents                 Agents & activity (list)
/p/{project}/agents/{agent}         Agent detail
/p/{project}/talk                   Talk: threads
/p/{project}/talk/{thread}          One thread (ask / order)
/p/{project}/tickets                Tickets and concerns
/p/{project}/tickets/{ticket}       One ticket
/p/{project}/tasks                  Tasks & gates (SDLC board)
/p/{project}/tasks/{task}           One task: plan, gate decision, QA verdict
/p/{project}/gates                  Pending gates (filtered view of tasks)
/p/{project}/activity               EventBus feed (with channel filters)
/p/{project}/audit                  Audit log (tab under Agents & activity in the nav)
/p/{project}/settings/general       Project name, root path, identity (read-only in v0.1)
/p/{project}/settings/onboarding    Team blueprint approval (PRD step 5, M7)
/p/{project}/settings/alerts        Alert thresholds (read from settings, see §6)
/p/{project}/settings/automation    Master tick, watcher, improver (later, see §7)
/p/{project}/knowledge              Knowledge (later, hidden in v0.1)
/p/{project}/locks, /jobs           Later (F27), hidden in v0.1
/help/{topic}                       Short help pages (onboarding, gates, tickets)
```

Notes:
- `{project}` is the project id from the registry (K5), not the repo name. The repo name is shown in the header.
- Slugs are stable and lowercase. Ids are never reused.
- Query strings keep filters and sort state so a filtered view can be linked, for example `/p/{project}/tasks?stage=gate1&assignee=ap-ux`.

## 3. Navigation

### 3.1 Global shell (every page)

```
┌──────────────────────────────────────────────────────────────────────────┐
│ agentplane  [Project: <name> ▾]   Home   Live ● connected   [Search]  ⚙  │
├──────────────┬───────────────────────────────────────────────────────────┤
│ Overview     │  <page title>                                              │
│ Agents       │  <page content>                                            │
│ Talk         │                                                            │
│ Tickets      │                                                            │
│ Tasks & gates│                                                            │
│ Activity     │                                                            │
│ Audit        │                                                            │
│ Settings     │                                                            │
└──────────────┴───────────────────────────────────────────────────────────┘
```

- **Header:** project switcher (always shows the current project name), a Home link, a live-connection indicator (§5), search, and settings.
- **Sidebar:** the seven project pages from the PRD scope (Overview, Agents & activity, Talk, Tickets, Tasks & gates, Activity, Audit) plus Settings. Knowledge is not shown in v0.1.
- The sidebar collapses to icons below 768 px and to a top menu below 480 px. Nothing is hidden by hover.
- The page title is `<page> · <project name> · agentplane` so the tab title also shows the project (PRD M6, WCAG 2.4.2).

### 3.2 Project switcher

- Lists projects by name, with the project id in small text underneath. This avoids two projects with similar names being confused.
- Pinned projects go first. The list is searchable once there are more than seven projects.
- Switching keeps the current page when the target project has the same page, otherwise it goes to that project's Overview.
- Projects with an open gate or a deaf/stale alert show a dot. The dot has a text label for screen readers.

### 3.3 Wrong-project protection (PRD M6, J6)

- Every action button that changes state shows the project name in its confirm dialog.
- A write request whose project id does not match the page's project is refused with an error that names both projects. The UI never retries it against the other project.
- An agent or CLI session bound to one project shows that binding on its agent page. A mismatch is reported as an alert on Home.

## 4. Home (cross-project)

Purpose: decide what to do next across all projects. It is not a project page.

Regions, in order:
1. **Attention** (top, always visible). A single ranked list across projects:
   - pending gates (human approval needed),
   - tickets waiting for triage, verify or close by the human,
   - threads with status `escalated`,
   - alerts with severity `deaf` or `stale`, with the threshold used (§6),
   - session/project mismatch warnings.
   Each row names the project and links into it.
2. **Projects**: one row per project. Columns: name and id, open tasks, pending gates, active agents / total, listener health, last activity time. Empty state: "No projects yet. Add a repository to start" with the add-project button.
3. **Coordination summary**: agents active, tickets open, threads open, across all projects. Plain counts, no charts in v0.1.
4. **Daemon status**: service up/down, version, port, schema version from `doctor` (PRD M8). Shown as a single line that links to Settings.

Empty first run (no projects): one screen with the three-step path from PRD §4 (install, init, join prompt), and a link to `/help/onboarding`.

## 5. Realtime behaviour (IA level)

- Every page subscribes to the event stream (PRD M9) and updates rows in place. No page reloads.
- The header shows one of: `Live ● connected`, `Reconnecting…`, `Offline — showing data from 12:04`. The last two are plain text, not colour alone.
- Filters, sorts, the open drawer and unsent input survive updates.
- A "Pause live updates" control freezes the view and counts buffered events ("7 new since paused"). Resuming applies them in order.
- Details are in `design-system.md` §6.

## 6. Alerts and thresholds

- Alert kinds from the origin monitor: `deaf` (inbox waiting, listener down), `stale`, `silent`, `waiting`, `tool` (long tool call). v0.1 shows `deaf`, `stale` and `silent` (PRD S1; F21).
- Thresholds are read from project settings, never hard-coded (ap-product answer). The origin defaults are `silent 10 min`, `tool 15 min`, `deaf 2 min`, `waiting 10 min`, `stale 60 min`. The `deaf 2 min` default was noisy on 7 Dec and is expected to change; the UI must show the value in use.
- Each alert row shows the threshold it crossed, so a human can judge the noise.

## 7. Later sections (not in v0.1 navigation)

| Section | Source | Status |
|---|---|---|
| Locks | F27 | Later. Gets its own section when the lock model is in v0.2 |
| Background jobs and crash tracker | F27, F21 (`bg_crashed`) | Later, depends on origin tooling (T2) |
| Knowledge pack and knowledge store | F27, F22 | Later. The store is out of scope for v0.1; only events are kept (S2) |
| Master tick, watcher, improver controls | F27 | Later, and the automation settings page is hidden in v0.1 |
| Mirror to external list (ClickUp) | PRD T6 | Later, needs an explicit human decision |

The routes for these are reserved (§2) but not linked. The UI does not show empty placeholders for them.

## 8. Onboarding in the UI (PRD M7, step 5)

- `/p/{project}/settings/onboarding` shows the team blueprint: modules, roles and tiers for the three options (lean 3, recommended 5, full 7).
- The approve action records a **human** approver. An agent identity cannot approve (PRD M7, TB-6, TB-7). The UI shows "Approve as <human name>" and refuses the action for agent sessions.
- Until approval the project shows a banner: "Team blueprint not approved. Agents can register but tasks are not assigned."
- The join prompt for each role is copied from the blueprint page, one per role, with a copy button.

## 9. Mapping from the legacy dashboard

| Legacy panel (inventory ID) | New location |
|---|---|
| HITL Action Center (A1) | Home › Attention; `/p/{project}/gates` |
| Master controller table (A2) | Overview; Home › Attention for escalations |
| Goals and task board (T1–T10) | `/p/{project}/tasks` and `/tasks/{task}` |
| EventBus feed (E1–E3) | `/p/{project}/activity` |
| Activity and agents (V1, V2, V4) | `/p/{project}/agents`, `/agents/{agent}` |
| Org tree (V3) | Agents list, tree view toggle |
| Background jobs (V5, V6) | Later (§7) |
| Locks (V7) | Later (§7) |
| Tickets and concerns (R2, R3) | `/p/{project}/tickets` |
| Threads and ask form (R4, R5) | `/p/{project}/talk` |
| Mailbox read and resolve (M1) | Talk, "Legacy mail" tab (read and resolve only, pending Q1) |
| Knowledge (M3–M5) | Later (§7) |
| Audit trail (M6) | `/p/{project}/audit` |
| Guard banner and KPI tiles (G1, K1, K2, K5) | Overview (resource strip) and Home (daemon status) |
| LLM spend, Kaggle quota (K3, K4) | Later, optional adapter widgets (not core) |
| Test gate result (H4) | Overview, "Checks" card |

## 10. Open items

- **Token handoff: resolved in principle** (ap-architect, thread `ask_c814922fbb`, to be recorded in ADR-0002). The browser never gets the bearer token. `agentplane serve` prints a one-time 10-minute link on 127.0.0.1; it becomes an HttpOnly, SameSite=Strict session cookie valid 12 hours. Restart ends codes and sessions. Sign-in states are in `wireframes.md` §0. A change to K4 would need master and human approval; the proposal does not change K4.
- **Q1, Q2, Q3** from `inventory.md` are still open: mailbox, knowledge writes, first projects.
- **Blueprint approval**: confirm with ap-product that approval is per project and not per team member (PRD M7 wording).

# Wireframes (low fidelity)

Status: draft for review · Owner: ap-ux
Inputs: `information-architecture.md` (routes, navigation), `inventory.md` (what each panel must carry)

Conventions:
- `[ ]` a button, `( )` a radio, `[x]` a checked box, `▾` a select, `●` a live/ok dot, `▲` a warning, `✕` a failure.
- Every state that is shown by colour also has a text label in the wireframe.
- Each page is shown in its **loaded** state, then the **empty**, **loading** and **error** states. Only the parts that change are repeated.
- Width is 80 columns for desktop. At phone width (≤ 480 px) the sidebar becomes a top menu and tables become stacked cards. This is described per page where it changes.

---

## 0. Sign-in (one-time link, per ap-architect's proposal for ADR-0002)

The browser never receives the daemon bearer token. `agentplane serve` prints a one-time link on 127.0.0.1. The link carries a 256-bit code valid for 10 minutes that works once. Opening it exchanges the code for an HttpOnly, SameSite=Strict session cookie valid for 12 hours. Codes and sessions live in daemon memory, so a daemon restart invalidates them.

Sign-in page (opened from the link, shown only while the code is being exchanged):

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ agentplane                                                                   │
├──────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│   Signing you in…                                                            │
│                                                                              │
└──────────────────────────────────────────────────────────────────────────────┘
```

Link used, expired, or daemon restarted:

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ agentplane                                                                   │
├──────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│   ▲ This link has expired or was already used.                               │
│                                                                              │
│   Run `agentplane serve --detach` in a terminal to get a new link.           │
│   Links are valid for 10 minutes and work once. A daemon restart              │
│   also ends the session.                                                     │
│                                                                              │
│   Status: ● Daemon reachable at 127.0.0.1:8766                               │
│                                                                              │
└──────────────────────────────────────────────────────────────────────────────┘
```

Session expiry (12 h, or daemon restart while the page is open):

- The header changes to "Signed out" (text) and every write action is disabled with the reason "Sign in again: run `agentplane serve --detach` in a terminal." Read-only data stays on screen with its last-updated time, as in §10 "Error (page)".
- The page never shows the token or the link again after the code is used.

- **Error (daemon unreachable):** "Cannot reach the agentplane daemon on 127.0.0.1:8766. Run `agentplane doctor`." The red state also has the text "✕ unreachable".

---

## 1. Home (all projects)

### 1.1 Loaded

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ agentplane   Home   [All projects ▾]   Live ● connected       [Search]   ⚙   │
├──────────────────────────────────────────────────────────────────────────────┤
│ Home                                                                         │
│                                                                              │
│ ATTENTION (4)                                                                │
│  ▲ Gate pending   Tasks ▸ "Migrate control-plane core"     project: core  [Open]│
│  ▲ Deaf           ap-qa: 1 inbox item, listener down 6m   project: core  [Open]│
│  ▲ Ticket         T-0041 fixed, waiting for QA verify    project: core  [Open]│
│  ▲ Mismatch       session bound to "docs", page shows "core"  [Fix]          │
│                                                                              │
│ PROJECTS (3)                                    [+ Add project]              │
│ ┌────────────────────────────────────────────────────────────────────────┐   │
│ │ Name        Id        Open tasks  Gates  Agents   Listeners  Last activity│  │
│ │ core        core      6           1      4/5      ● 3 up     12 s ago   │   │
│ │ docs        docs      2           0      2/2      ● 2 up     4 min ago  │   │
│ │ site        site      0           0      0/0      —          2 days ago │   │
│ └────────────────────────────────────────────────────────────────────────┘   │
│                                                                              │
│ COORDINATION                                                                 │
│  Agents active 6 · Tickets open 3 · Threads open 2                           │
│                                                                              │
│ DAEMON   ● running · v0.1.0 · port 8766 · schema 3 · doctor: all checks ok   │
└──────────────────────────────────────────────────────────────────────────────┘
```

- Attention rows are sorted by severity: gates, then `deaf`/`stale`, then tickets, then threads. Each row names its project.
- A row for a project is a link. The whole row is focusable, not only the name.
- Phone width: attention and projects become stacked cards with the same fields.

### 1.2 Empty (no projects yet)

```
│ Welcome to agentplane.                                                       │
│                                                                              │
│ 1. Install      ✓ agentplane 0.1.0 installed                                 │
│ 2. Add a repo   [ Add project ]  or run `agentplane init` in a repository    │
│ 3. Join agents  Paste one join prompt per role into each chat (after step 2) │
│                                                                              │
│ Read the 5-minute guide: /help/onboarding                                    │
```

### 1.3 Loading

```
│ ATTENTION                                                                    │
│  ░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░                                       │
│  ░░░░░░░░░░░░░░░░░░░░░░░░░░                                                    │
│ PROJECTS                                                                     │
│  ░░░░░░░░░░░  ░░░░  ░░░░  ░░░░░  ░░░░░░░░  ░░░░░░░░░░                          │
│ Loading projects… (announced once to screen readers: "Loading")              │
```

Skeleton rows keep the same height as the loaded rows, so nothing jumps when data arrives.

### 1.4 Error

```
│ ▲ Could not load projects. The daemon returned 500. [Retry]                  │
│   Showing the last good data from 12:04. Live updates are paused.            │
```

- The last good data stays on screen with its timestamp. The error never replaces data with an empty table.

---

## 2. Project overview

### 2.1 Loaded

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ agentplane   Home   [core ▾]   Live ● connected        [Search]   ⚙         │
├─────────────────┬────────────────────────────────────────────────────────────┤
│ ▸ Overview      │ core · Overview                       repo: /…/agentplane  │
│   Agents        │                                                            │
│   Talk          │ ATTENTION                                                  │
│   Tickets       │  ▲ 1 gate pending  → Review plan for "Multi-project UI/UX" │
│   Tasks & gates │  ▲ 1 listener down (ap-qa, 6 min)           [Open agents] │
│   Activity      │                                                            │
│   Audit         │ BOARD  Intake 1 · Plan 0 · Gate 1 1 · Dev 2 · Rev/QA 1 · … │
│   Settings      │                                                            │
│                 │ CHECKS                                                     │
│                 │  Team blueprint   ▲ not approved    [Open onboarding]      │
│                 │  Last test gate   ✓ pass · 4 s · 3 h ago   [Run fast tier] │
│                 │                                                            │
│                 │ RESOURCES                                                  │
│                 │  Memory 14.2 GB free · Load 1.8 / 10 cores · Disk 12 GB    │
│                 │                                                            │
│                 │ RECENT                                                     │
│                 │  12:10  ap-architect  ticket T-0041 closed                 │
│                 │  12:08  ap-core       task moved to Rev/QA                 │
└─────────────────┴────────────────────────────────────────────────────────────┘
```

- "Run fast tier" is a project check, not a global button. It runs in the project and is logged in Audit.
- Resources is a plain text strip. Adapter widgets (LLM spend, GPU quota) are not in v0.1 core.

### 2.2 Empty (new project, no agents yet)

```
│ core · Overview                                                              │
│ No agents have registered for this project yet.                              │
│ Next: approve the team blueprint, then paste the join prompt into each chat. │
│ [Open onboarding]   [How joining works]                                      │
```

### 2.3 Loading / error

```
│ core · Overview   ░░░░░░░░░░                                                  │
│ ▲ Could not load this project's overview (503). [Retry]                      │
│   Showing data from 12:04.                                                   │
```

---

## 3. Agents & activity

### 3.1 Agents list (loaded)

```
│ core · Agents & activity                                                     │
│ [Active] [Needs attention] [Inactive] [All]          Filter agents…  Sort ▾ │
│                                                                              │
│ Tree view  ( ) list   (•) tree                                              │
│ dev-mcp-agent-1  master                                                      │
│ ├─ ap-architect  lead   ● busy     listener ● up    inbox 0   12 s ago       │
│ ├─ ap-product    lead   ● idle     listener ● up    inbox 0   1 min ago      │
│ ├─ ap-qa         lead   ▲ deaf     listener ✕ down  inbox 1   6 min ago      │
│ └─ ap-ux         lead   ● busy     listener ● up    inbox 0   now            │
│                                                                              │
│ Row actions: [Open] (link). Keyboard: ↑/↓ move, Enter opens, Space selects.  │
```

- Status uses text ("busy", "deaf") plus an icon. Colour is secondary.
- The tree is a real nested list with `aria-level`; the ASCII tree is only the visual.
- Phone width: each agent is a card with the same fields in two lines.

### 3.2 Agent detail

```
│ ← Agents   ap-qa · lead · parent dev-mcp-agent-1 · project core              │
│ Session bound to core ✓   Listener ✕ down since 12:04   [How to restart]    │
│ ( ) Overview  (•) Tasks & mail  ( ) Context  ( ) Files                       │
│                                                                              │
│ OPEN TASKS  (1)                                                              │
│  task_… "Test strategy and CI gates"   Rev/QA   [Open task]                  │
│ UNREAD  (1)                                                                  │
│  ask from ap-product: "Review PR #7 test plan"   12:02   [Open thread]       │
```

- **Empty tab:** "No open tasks for ap-qa." (text, not a blank panel)
- The tablist uses arrow keys. Tabs are not tabs in the browser sense; they are real buttons with `aria-selected`.

### 3.3 Activity feed (EventBus)

```
│ core · Activity                                                              │
│ Channels: [All] [gate] [task] [review] [qa] [chat] [alert]    ⏸ Pause live    │
│ ─────────────────────────────────────────────────────────────────────────── │
│ 12:10:08  alert   ap-qa   deaf: 1 inbox item, listener down                  │
│ 12:09:57  gate    human   Gate 1 approved · task "Multi-project UI/UX"       │
│ 12:09:12  task    ap-core moved to Rev/QA                                    │
│ ─────────────────────────────────────────────────────────────────────────── │
│ 7 new since paused                                        [Resume]           │
```

- Filters are toggle buttons with `aria-pressed`. They are not coloured spans.
- Load more: the feed keeps the latest 200 events in view and loads older ones with a button, not infinite scroll.
- Empty: "No events on this channel yet."

### 3.4 Audit

```
│ core · Audit                                                                 │
│ Agent [All ▾]  Kind [All ▾]  Search [              ]  Range [Last 24 h ▾]     │
│ time      agent       kind     summary                                       │
│ 12:08     ap-core     change   edited docs/ux/… (no)                          │
│ Showing 25 of 310   [Load more]                                              │
```

- Filter values are in the URL. Copy the URL to share the same view.

---

## 4. Talk

### 4.1 Thread list

```
│ core · Talk                                                                  │
│ [Open] [Escalated] [Closed]                                  [+ New ask]      │
│ ask_… ap-product → ap-ux   "Confirm F27 line counts"   answered   12:02      │
│ ask_… ap-architect → ap-ux "Token handoff"             open · ETA 12:40      │
│ order_… master → ap-ux     "Fix shared checkout"       closed               │
│                                                                              │
│ New ask: To [ap-architect ▾]  Question [                         ] [Send]   │
│          Options (optional) [                    ]   [ ] Send as order       │
```

- "To" is a select of registered agents for this project. Free text is not accepted.
- Escalated threads show a text label "escalated" and the owner who must act.

### 4.2 One thread

```
│ ← Talk   ask_… ap-architect → ap-ux · open · ETA 12:40 · round 2 of 20       │
│ ap-ux 12:21  Asked: how the browser gets the daemon token?                   │
│ ap-architect 12:24  Working · ETA 12:40                                       │
│ ─────────────────────────────────────────────────────────────────────────── │
│ Reply as human: [                                                  ] [Send]  │
│ Close thread [ ]  (requires a closing note)                                  │
```

- A "working" reply shows its ETA. A missed ETA shows "▲ ETA passed 12:40".
- Closing a thread asks for a note in a text field, not a browser prompt.

### 4.3 Empty and error

```
│ No threads yet. Start one with "New ask".                                    │
│ ▲ Could not send. The thread was not created. [Retry]  (your text is kept)   │
```

---

## 5. Tickets

### 5.1 List and detail

```
│ core · Tickets                                                               │
│ [Open] [Awaiting verify] [Closed]          Concerns (2) ▸                    │
│ T-0041  major   ap-core   fixed · awaiting QA verify    [Open]               │
│ T-0042  minor   ap-docs   triaged                       [Open]               │
│                                                                              │
│ ← T-0041  "Schema migration fails on empty DB"                               │
│ State: fixed (waiting for QA verify)  ·  owner ap-core  ·  QA ap-qa          │
│ Evidence: test run, changed files (2)                                        │
│ Human action: [Close] (requires closing note)  [Reject] (requires reason)     │
```

- Close and reject ask for a note in a field, not `prompt()`.
- Human actions appear only when the human is the next actor. Otherwise the line reads "Waiting for ap-qa".

### 5.2 Empty

```
│ No tickets. QA files tickets when a concern is accepted.                     │
```

---

## 6. Tasks & gates

### 6.1 Board

```
│ core · Tasks & gates                              [+ New goal] [+ New task]  │
│ Goal: [All goals ▾]   Module [All ▾]   Assignee [All ▾]   Stage [All ▾]      │
│                                                                              │
│ Intake  Plan  Gate 1  Dev  Rev/QA  Gate 2  Done                              │
│ ┌──────┬──────┬───────┬──────┬───────┬───────┬──────┐                         │
│ │      │      │ Multi │ Multi│       │       │      │   ← cards, one per task │
│ │      │      │-proj  │ ...  │       │       │      │                         │
│ └──────┴──────┴───────┴──────┴───────┴───────┴──────┘                         │
│ On small screens: one column at a time, with a stage selector.               │
```

- Cards show: title, id, assignee, reviewer, QA, and the next action. Actions are in a menu on the card (Copy brief, Scope check, Block). Wake is shown only where the stage allows it, and it asks for confirmation (§9).
- Keyboard: arrow keys move between cards, Enter opens the task.
- The board is also available as a table (toggle). The table is the default for screen readers.

### 6.2 Task detail with gate decision

```
│ ← Tasks   Multi-project UI/UX · task_4a93… · Gate 1 approved (human)         │
│ Stages  ● Intake ─ ● Plan ─ ● Gate 1 ─ ● Dev ─ ○ Rev/QA ─ ○ Gate 2 ─ ○ Done │
│ (the stepper has a text version beside it: "Current stage: Dev")             │
│ ( ) Plan  (•) Artifacts  ( ) QA verdict  ( ) History                         │
│                                                                              │
│ Plan v1 · submitted by ap-ux · 6 steps · validation 7 of 7 passed            │
│ Scope: docs/ux/ (no code)                                                    │
│ Decision: approved on 12:27 by human (dashboard)                             │
```

- **Pending gate:** the page shows "Gate 1 waiting for your decision" with Approve, Request changes, Reject. Each asks for a note. Approve is not the default-focused button.
- **Gate not yet reached:** "Gate 2 opens after QA verdict."

### 6.3 Empty board

```
│ No tasks yet. Create a goal, then a task linked to it.                       │
```

### 6.4 Error on a single card

```
│ ┌─────────────────────┐                                                      │
│ │ ✕ Could not load    │  [Retry]    (the other cards stay)                    │
│ └─────────────────────┘                                                      │
```

---

## 7. Activity, Gates and Audit: shared empty states

- **Gates (filtered view):** "No gates waiting. Gates appear here when a plan or a final review needs a human decision."
- **Any list, filter with no match:** "No matches for 'x'. [Clear filters]". Never a blank table.

---

## 8. Settings

### 8.1 Onboarding: team blueprint (PRD step 5, M7)

```
│ core · Settings › Onboarding                                                 │
│ Team blueprint: ▲ not approved. Agents can register, but tasks are not       │
│ assigned until you approve.                                                  │
│                                                                              │
│ Size:  ( ) lean 3    (•) recommended 5    ( ) full 7                          │
│ Roles: ap-architect (lead) · ap-product (lead) · ap-ux (lead) · ap-qa (lead)  │
│        · ap-core (lead)                                                      │
│                                                                              │
│ Approve as: [<human name> ▾]   [Approve blueprint]                           │
│ Join prompts (copy one per chat):                                            │
│   ap-architect  [Copy]    ap-ux  [Copy]    ap-qa  [Copy]                     │
```

- **Agent session trying to approve:** button is replaced by text: "Only a human can approve the team blueprint."
- Approve asks for confirmation that names the project and the size chosen.

### 8.2 Alerts thresholds

```
│ Alerts (read from project settings)                                          │
│ Deaf after   [ 2 ] min     (origin default; under review)                    │
│ Stale after  [ 60 ] min                                                      │
│ Silent after [ 10 ] min                                                      │
│ [Save]  Changes apply to new alerts only.                                    │
```

- Each field has a label and a help line. The origin default is shown next to each value.

### 8.3 General

```
│ Project name  core (set at init, read-only in v0.1)                          │
│ Project id    core                                                           │
│ Repository    /…/agentplane (path hidden on shared screens)                  │
```

---

## 9. Dialogs and confirmations

### 9.1 Destructive action (for example: release a lock; later, quarantine)

```
┌──────────────── Quarantine ap-qa? ────────────────┐
│ Project: core                                       │
│ Effect: ap-qa stops receiving tasks until released. │
│ Note (required): [                              ]   │
│                                                    │
│                      [Cancel]  [Quarantine ap-qa]  │
└────────────────────────────────────────────────────┘
```

- Focus starts on Cancel. Escape cancels.

### 9.2 Live action (live tick, wake a worker)

```
┌──────────────── Wake worker now? ───────────────────┐
│ Project: core · task task_4a93…                       │
│ Mode: LIVE  (dry run is the default in Settings)      │
│ Runs in the background and reports progress in Activity│
│                                    [Cancel] [Wake now] │
└───────────────────────────────────────────────────────┘
```

- The mode is shown as a text label, not only as a colour.

### 9.3 Fan-out (publish to all agents)

```
┌──────────────── Publish to all? ────────────────┐
│ Project: core · recipients: 5 agents (listed)    │
│ Message: "[                                ]"    │
│ Type the project name to confirm: [          ]   │
│                               [Cancel] [Publish] │
└──────────────────────────────────────────────────┘
```

- Typing the project name is required only for fan-out.

### 9.4 Refused cross-project write

```
┌──────────── Not sent ────────────────────────────┐
│ This page is for project "core".                  │
│ The request was for project "docs" and was not    │
│ applied to either project.                        │
│                                        [OK]       │
└───────────────────────────────────────────────────┘
```

---

## 10. Cross-cutting states

| State | What the user sees | Rule |
|---|---|---|
| Loading (first) | Skeleton rows at loaded height | No spinner alone; the text "Loading…" is announced once |
| Loading (refresh) | No change; the header shows "updating" for 1 s | Never clear rows during refresh |
| Empty | Text explaining why and the next action | Never an empty table without text |
| Error (page) | Error text, retry, last good data with time | Never replace data with an error silently |
| Error (row/card) | Inline error on that row, others unaffected | |
| Offline / reconnecting | Header text "Reconnecting…" plus the last data time | Colour is not the only signal |
| Paused | "7 new since paused" with Resume | Nothing is dropped |
| Phone (≤480 px) | Stacked cards, top menu, same fields | No horizontal scroll on any page |

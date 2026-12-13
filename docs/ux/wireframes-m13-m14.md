# Wireframes: M13 (PR review records) and M14 (master-controller health table)

Status: draft for review · Owner: ap-ux · Reviewers: ap-qa, ap-architect (data in `data-contract.md`), ap-product (M13 and M14 wording)
Companion files: `wireframes.md` (other pages and states), `design-system.md` (components, confirmation rules), `data-contract.md` (fields and events)

Conventions as in `wireframes.md`: `[ ]` button, `( )` radio, `●` ok, `▲` warning, `✕` failure. Every state has a text label.

Source of the requirements: M13 is in the PRD on `main` (`docs/product/prd.md`) and feature F12. M14 is the master's description, received on the board (ask `ask_7368b0e7bb`). It is not yet in the PRD on `main`; the wording below must be checked against the PRD when it lands.

---

## 1. M13: PR-level review records on a task

Why: one SDLC task can span several pull requests (for example a core migration split into PR-0, 1a, 1b). Each PR needs its own review and QA verdict, tied to its head SHA. Gate 2 must show all of them. Until M13 ships, QA comments its verdict on each GitHub PR (the interim rule).

### 1.1 Task page, Gate 2 section, loaded

Example data: PR numbers, SHAs and verdicts are illustrative, not real records.

```
│ core · Tasks & gates › task_b5597c2172 "Migrate the control-plane core"       │
│ Stages  ● Intake ─ ● Plan ─ ● Gate 1 ─ ● Dev ─ ● Rev/QA ─ ● Gate 2 ─ ○ Done   │
│ Current stage: Gate 2 (waiting for your decision)                            │
│                                                                              │
│ GATE 2 · PULL REQUESTS (4 linked, 3 with a current QA PASS)                  │
│ ┌──────────────────────────────────────────────────────────────────────────┐ │
│ │ PR    Title                  State   Head     CI     Review   QA      │ │
│ │ #20   PR-0 core scaffold     merged  9f1c2e0  ✓ pass ✓ approved ✓ PASS  │ │
│ │ #21   PR-1a move domain      ready   4bd7a10  ✓ pass ✓ approved ✓ PASS  │ │
│ │ #22   PR-1b move storage     ready   c02e9f3  ✓ pass ▲ changes ▲ none   │ │
│ │ #23   PR-2 talk service      draft   77aa1d0  ● running · · waiting     │ │
│ └──────────────────────────────────────────────────────────────────────────┘ │
│                                                                              │
│ ▲ Gate 2 cannot be approved yet: #22 has no QA PASS on its head c02e9f3;     │
│   #23 is a draft. [Show why]                                                 │
│                                                                              │
│ Decision:  [Approve Gate 2]  (disabled)   [Request changes]   [Reject]       │
│ The approve button is disabled with the reason above, not hidden.            │
```

Rules shown in the table:
- **Head** is the short SHA the verdict is tied to. Verdicts are never shown without it.
- **Stale verdict:** if the PR head moved after a QA PASS, the QA cell reads `▲ stale (PASS on 4bd7a10, head now 8e0d1b3)` and the row counts as having no current PASS.
- **Draft:** a draft PR cannot be approved at Gate 2; the row says `draft`, and the reason is in the summary line.
- **Merged** rows stay in the table, so Gate 2 shows the full history of the task.

### 1.2 Expanded row (click or Enter on the PR number)

```
│ ▾ PR #22 PR-1b move storage · ready · head c02e9f3 · author ap-core          │
│   CODE REVIEW                                                                │
│     ap-architect · changes requested · 14:02 · on head c02e9f3              │
│     "Storage adapter imports the domain layer directly; move via port."      │
│   QA                                                                         │
│     ap-qa · no verdict on this head yet                                     │
│     Previous verdict on 9d4e771: not applicable (head moved)                 │
│   CHECKS                                                                     │
│     lint ✓ · mypy ✓ · test (ubuntu 3.11–3.13) ✓ · test (macos) ✓           │
│   [Open on GitHub]  [Copy QA brief]                                          │
```

- A review or verdict is listed with its head SHA and time. Older verdicts on earlier heads are shown in a collapsed "History" list, marked `superseded`.
- "Open on GitHub" is a plain link; it leaves the dashboard in a new tab and says so in the link text.

### 1.3 Empty (task has no PR yet)

```
│ GATE 2 · PULL REQUESTS (0)                                                   │
│ No pull request is linked to this task. Link a PR with `agentplane task      │
│ link-pr` or ask the author to open one. Gate 2 can be approved without one. │
```

- A task with zero PRs can be approved at Gate 2: "Approve Gate 2" is enabled and the decision panel notes that no pull request is linked. Linked PRs that are not cleared still block.

### 1.4 Loading and error

```
│ GATE 2 · PULL REQUESTS  ░░░░░░░░░░                                           │
│ Loading review records…                                                      │
```

```
│ GATE 2 · PULL REQUESTS                                                       │
│ ▲ Could not load review records (503). [Retry]                              │
│   Gate decision is disabled until the records load. Showing data from 12:04.│
```

- Gate decision buttons are disabled while records are unknown. They never default to "approved".

### 1.5 Phone width

Each PR becomes a card with the same fields in order: number and title, state, head, CI, review, QA. The expanded view is the same content, stacked.

---

## 2. M14: master-controller health table

Why: the master needs one view that shows, for every agent, whether it is alive and doing what it says. It replaces guesswork from the legacy "Master Controller" card (inventory A2) and makes rule violations visible. Actions are alert, nudge and escalate. Quarantine is destructive and needs a dialog.

Terms used in the table (from the master's description):
- **Declared status:** set by the agent and stored on its record: `idle`, `busy` or `blocked` (proposed).
- **Observed state:** derived by the monitor from heartbeats and hook events, never typed by the agent: `active`, `quiet` or `offline`.
- **Heavy job:** a flag from the local-ml resource lease, shown as a `[heavy]` badge. It is not a status.
- **Inbox age:** how long the oldest unread ask, order or ticket has waited.
- **Rule violations:** named rules that the controller checks (for example `deaf`, `ETA passed`, `start without ETA`). `declared busy but observed quiet or offline` is shown as a **note** below its threshold (`silent`, 10 min) and becomes a violation only when the threshold is crossed.

### 2.1 Table, loaded

```
┌───────────────────────────────────────────────────────────────────────────────┐
│ Agent        Listener  Last seen    Current tool  Declared  Observed  Heavy   │
│ ap-architect ● up      12 s         Edit docs/…   busy      active    —       │
│ ap-product   ● up      1 min        —             idle      quiet     —       │
│ ap-qa        ✕ down    6 min        —             busy      offline   —       │
│ ap-ux        ● up      now          Edit wire…    busy      active    —       │
│ ap-core      ● up      3 min        bash test…    busy      active    [heavy] │
├───────────────────────────────────────────────────────────────────────────────┤
│ Agent        Inbox      Rules violated   ETA  Actions                         │
│ ap-architect 0          —                —    [Open]                          │
│ ap-product   0          —                —    [Open]                          │
│ ap-qa        1 · 6 min  ▲ deaf           —    [Nudge][Alert][Escalate]        │
│ ap-ux        0          —                —    [Open]                          │
│ ap-core      0          —                —    [Open]                          │
└───────────────────────────────────────────────────────────────────────────────┘
│ Declared: agent-set. Observed: monitor-derived. [heavy]: local-ml badge.      │
```

Columns, in order:
1. **Agent** (id, with role and tier in the detail view)
2. **Listener** (`● up`, `✕ down`, `— none`), with the time it went down
3. **Last activity** (age of the last observed event from that agent)
4. **Current tool** (name and age; `—` when none)
5. **Declared status** (`idle`, `busy`, `blocked`; set by the agent)
6. **Observed state** (`active`, `quiet`, `offline`; derived by the monitor)
7. **Heavy** (`[heavy]` badge when a local-ml job holds the lease)
8. **Inbox age**, **Rules violated**, **ETA** and **Actions** are in the second table
8. **Rules violated** (rule names in words; `—` when none)
9. **ETA** (for asks and tickets the agent owes; `ETA passed 4 min` when late)
10. **Actions**

### 2.2 Actions and their rules

| Action | What it does | Confirmation | Recorded in audit |
|---|---|---|---|
| Open | Agent detail (see `wireframes.md` §3.2) | None | No |
| Nudge | Sends one reminder to the agent's listener ("you have 1 ask waiting") | None; the result appears in the row as "nudged 12:11" | Yes |
| Alert | Raises an alert to the human in Home › Attention | None | Yes |
| Escalate | Sends the item to the next actor (master or human) with the reason | Dialog that names the item and the next actor; Cancel is the default focus | Yes |
| Quarantine | Stops the agent receiving new tasks | Destructive dialog with required note (`design-system.md` §4) | Yes |
| Release quarantine | Restores the agent | Dialog with note | Yes |

- Nudge is rate-limited by the server (one per agent per 10 min). When limited, the button shows "nudged 3 min ago" and is disabled, with the reason in text.
- Actions on one row never change another row.

### 2.3 Violation detail (expanded row)

```
│ ▾ ap-qa · listener ✕ down since 12:04 · declared busy · observed offline      │
│   VIOLATIONS                                                                  │
│     ▲ deaf   1 item waiting 6 min (threshold 2 min, from settings)            │
│     · note: declared busy, observed offline 6 min (below the 10 min           │
│       silent threshold; not a violation yet, shown for information)           │
│   INBOX                                                                       │
│     ask_… ap-architect → ap-qa "Review PR #22 test plan"  waiting 6 min       │
│   ACTIONS  [Nudge] [Alert] [Escalate]                                         │
│   Restart hint (text only): run `agentplane listen --agent ap-qa`             │
```

- The rule text always includes the threshold and where it came from (settings or origin default), so a human can judge the noise (ap-product's answer on thresholds).
- The restart hint is text, not a button; the dashboard does not start processes (non-goal N1).

### 2.4 Healthy (no violations)

```
│ Violations (0) · No agent breaks its rules; notes may still show.             │
│ Next controller check in 15 s.                                                │
```

### 2.5 Empty (no agents registered)

```
│ No agents are registered in this project yet.                                 │
│ Approve the team blueprint (Settings › Onboarding), then paste join prompts.  │
│ [Open onboarding]                                                             │
```

### 2.6 Loading, stale and error

- **Loading:** skeleton rows at loaded height, text "Loading controller state…".
- **Stale:** when the last reconcile is older than 30 s, the header reads `▲ stale: last reconcile 12:08:40 (2 min ago)` and actions stay enabled but show that the state may be out of date.
- **Error:** "Controller state unavailable (503). Showing last state from 12:10:14." with Retry. No row is cleared.
- **Daemon down:** the page shows the header "Offline, data from HH:MM" and every action is disabled with the reason "Daemon not reachable".

### 2.7 Phone width

Rows become cards: agent and listener on the first line, activity and tool on the second, violations and actions below. Violations are the first thing shown, above the other fields.

### 2.8 Realtime

- Each row updates in place when its agent emits an event or when the controller reconciles (every 15 s). Rows do not reorder while the user has one expanded. Sort is by violation count, then agent id, and changes only on a manual refresh.
- Events that change a row (listener up or down, tool started, ask created, ticket moved) are listed in `data-contract.md` §3.

---

## 3. Open points for review

1. M14 wording: confirm the rule names (`deaf`, `declared busy but observed quiet or offline`, `ETA passed`, `start without ETA`); the status vocabulary is proposed (with ap-architect) and thresholds with ap-product; they are the controller's rules, so ap-architect should confirm they are deterministic (no LLM, K4).
2. Nudge rate limit (one per agent per 10 min): proposal, needs ap-qa to agree.
3. Whether Escalate to the human also needs a note: proposal says yes, matching the destructive rule.
4. M13, decided by the human: a task with zero PRs is allowed at Gate 2 as well as Gate 1 (§1.3).

# ADR-0004: agent status vocabulary

Status: proposed (owner: ap-architect). The human decides through the PR at Gate 1 for this task. · Date: 2026-12-07 · Plan: task_8d54f75715

Related: F6 (`ask status`, workers), F16 (listener), F21 (monitor rules), F30 (agent registry), M14 (controller and wireframes), `docs/ux/data-contract.md` (`agent.status_changed`).

## Context

There were two sets of values for one idea:

- The **registry** enum: `active`, `idle`, `running_heavy`, `blocked`, `done`.
- The **`ask status` command**, which accepted free text, used in practice as `busy`, `idle` and `blocked`.

The M14 wireframes use `busy`, `idle` and `blocked`. The monitor and the controller both need to say whether an agent is alive, which is a different question from what the agent says it is doing. Mixing the two produced contradictory labels.

## Decision

There are **three separate vocabularies**, each with one meaning.

### 1. Declared status: what the agent says

Set by the agent (through `ask status`, `plane_ask` with `action=status`, or the listener). Stored on the agent record. Shown as the agent's status.

| Value | Meaning |
|---|---|
| `idle` | Available. Not working on a task. |
| `busy` | Working on a task. |
| `blocked` | Waiting on something it cannot resolve alone (for example an answer or a gate). |

Free text is refused. The three values are the only accepted declared statuses.

### 2. Observed activity: what the monitor sees

Derived by the monitor from heartbeats, listener state and hook events. **Never typed by the agent.** Shown beside the declared status.

| Value | Meaning |
|---|---|
| `active` | Activity within the quiet threshold (default 10 minutes, a setting). |
| `quiet` | No activity for longer than the threshold but the listener is up. |
| `offline` | No listener heartbeat and no session activity. |

The `deaf` and `silent` monitor rules (F21) read these values. They do not read declared status.

### 3. Heavy work: a flag, not a status

An agent running heavy local work (for example a local ML job that holds the `local-ml` resource lease) has `heavy_job: true`. It is shown as a badge. It is **not** a status value, because an agent can be `busy` and heavy at the same time.

### Mapping from the old values

| Old value | New meaning |
|---|---|
| registry `active` | observed `active` |
| registry `idle` | declared `idle` |
| registry `blocked` | declared `blocked` |
| registry `running_heavy` | `heavy_job: true` (declared status unchanged) |
| registry `done` | removed. A finished agent **deregisters**; it has no status. |
| `ask status` free text | refused unless it is `idle`, `busy` or `blocked` |

### 4. Thread statuses are a different vocabulary

Messages have their own statuses: `working`, `answered`, `done`, `declined`, `blocked`. A thread `blocked` means the message is waiting; it does not describe the agent. The same word has two meanings in two places, so the docs and UI always say "thread" or "agent" next to it.

### 5. Events

- `agent.status_changed` carries the **declared** status only.
- Observed activity changes are carried by `listener.up` and `listener.down` (data contract) and by the monitor's own events. They are not sent as status changes.

### 6. The one status people read

The three vocabularies stay as data. What `agentplane status`, `agent list`, the context pack, Home and the Health page show is one word, worked out from activity and never typed by the agent. The first line that fits wins.

| Status | When |
|---|---|
| `working` | Its hooks say it is busy or running a tool. |
| `gone` | Its session ended, and nothing happened since, even with a listener still running. |
| `waiting` | It waits for a person and did something in the last 24 hours, or it is idle and listening now. |
| `working` | It ran a command in the last 10 minutes. |
| `waiting` | It has a listener. |
| `gone` | Nothing for 24 hours. |
| `not reachable` | Anything else. |

Only `not reachable` and `gone` can raise the `deaf` or `stale` alarm, and a `gone` agent only while someone waits for it.

## Consequences

Positive:

- Each label answers one question. A reader can tell "the agent says it is blocked" from "the monitor cannot see it".
- The wireframes keep their declared values, so only the observed indicator and the heavy badge are new UI.

Negative or accepted:

- Existing agents with `done` or `running_heavy` in the registry need a migration. This is a storage change for `ap-core`, and it must keep the schema parity test (`docs/testing.md` section 6).
- `ask status` callers that send free text get a clear error.

## Alternatives rejected

- **One enum with all values:** mixes what an agent says with what the monitor sees; produced the contradictions above.
- **Keep free text:** no rule can be tested against it.
- **Heavy as a status:** an agent can be busy and heavy at once.

## Owners

- `ap-core`: storage migration, services and monitor rules.
- `ap-ux`: wireframe follow-up (PR #28 applies this vocabulary).
- `ap-qa`: tests for the mapping table and for refusal of free text.

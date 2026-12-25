# Architecture

Status: proposed (owner: ap-architect) · Plan: task_8d54f75715 · Decisions: [ADR index](adr/0001-kickoff-decisions.md)

This document describes the system as it is built for v0.1: the context it lives in, the containers that run, the layers inside the Python package, the runtime model, the ask-to-wake-to-reply flow, and how several projects share one install.

## 1. System context (C4 level 1)

```
  Human ──(browser, localhost)──▶ ┌───────────────────────────┐
  Human ──(terminal)────────────▶ │ agentplane (one per user) │
                                  │  daemon, CLI              │
  Agent chats ──(MCP, CLI, hooks)▶│                           │
  (Claude Code, Cursor,           └──────────┬────────────────┘
   Antigravity)                               │ one SQLite file per project
                                              ▼
                                  <repo>/.agentplane/plane.db
```

- **Human** approves Gate 1 (plan) and Gate 2 (final) and reads the dashboard. Only the human decides gates (F11). The written rules (`AGENTS.md`, rule 2) let a master with that permission decide both gates of small work that passes every check in code, never big work or its own; the program does not yet let it.
- **Agent chats** coordinate through asks, orders, tickets and tasks. They never launch workers (N1: we coordinate, we do not launch).
- **Master** (`dev-mcp-agent-1` in this repository) is an agent chat that merges PRs under K16. It is not a service.
- Out of scope: launching workers, shared-folder locks, background-job registries, domain pipelines (feature inventory F13–F14, F31–F39). Context packs, the knowledge store, the index and work items are described in [ADR-0005](adr/0005-context-and-knowledge-store.md), [ADR-0006](adr/0006-semantic-repo-index.md) and [ADR-0007](adr/0007-work-spec-and-dispatch-packet.md).

## 2. Containers (C4 level 2)

| Container | What it is | Process | Talks to |
|---|---|---|---|
| **Daemon** (`agentplane serve`) | One per user, bound to `127.0.0.1`. Hosts the REST API `/v1`, the event stream, MCP over HTTP at `/mcp`, the dashboard static files and the scheduler | long-running | SQLite (per project), browser, MCP clients |
| **CLI** (`agentplane …`) | Argument parsing, JSON output, exit codes | short-lived | Daemon over HTTP; SQLite directly when the daemon is down (K4 fallback) |
| **Hook entry points** | `sync` and the Cursor and Antigravity hook handlers | short-lived, per event | Daemon or SQLite; must finish within the hook budget |
| **Listener** (`agentplane listen`) | Blocks until a wake event for its agent, then exits with a wake report (F16) | per chat, restarted after each wake | Daemon or SQLite |
| **Dashboard** | Static UI built from `ui/` into the wheel (K6, frontend ADR) | browser | Daemon `/v1` and event stream |
| **Project database** | SQLite in WAL mode, one file per project (K5) | file | Daemon, CLI |
| **Search index** | `.agentplane/index.db`, rebuildable, not in git ([ADR-0006](adr/0006-semantic-repo-index.md)) | file | CLI (`index`, `search`) |

Every container reads the same project database through the same storage layer, so the fallback path and the daemon path produce the same results (see `docs/testing.md` section 6).

## 3. Components and layers (C4 level 3)

The package `src/agentplane` is layered (K3). Dependencies point inward only:

```
   interfaces:  api · mcp · cli · scheduler · runtimes · web (static)
                       │
                       ▼
   services:    talk · tickets · workflow · bus · monitor · controller · roles
                context · checkpoints · knowledge · scan · chunk · index · dispatch · ports
                       │
                       ▼
   storage:     db · migrations · repositories (all SQL lives here)
                       │
                       ▼
   domain:      pure models and rules; no I/O
```

| Layer | Responsibility | May import | Must not |
|---|---|---|---|
| `domain` | Models, state machines, validation rules, constants | standard library | I/O, SQL, environment, clock reads |
| `storage` | Connections, WAL, migrations, repositories | `domain` | business rules beyond row mapping |
| `services` | Use cases: ack/ETA rules, gates, tickets, sweeps, controller policy | `domain`, `storage` | import any interface layer; run SQL |
| `api`, `mcp`, `cli`, `scheduler`, `runtimes` | Translate requests, payloads and environment into service calls; format output | `services`, `storage`, `domain` | contain business rules |
| `web` | Prebuilt static UI | nothing at Python level | contain Python logic |

Two rules keep the layers honest:

- **Ports.** When a service needs something from outside (listener health, background jobs, an embedding provider, a knowledge sink), the port is an interface in `services/ports.py`. The caller passes an implementation in; `BackgroundJobs` has none yet: the daemon passes `None` (`cli/compose.py`), so the `bg_crashed` stuck rule and the `heavy_job` badge stay inactive until an implementation exists. Services never import `runtimes`.
- **Composition.** `cli/compose.py` builds the daemon's object graph. The CLI fallback in `cli/main.py` builds its own services. The CLI and the daemon both use a `KnowledgeStore` as the knowledge sink. One shared composition root is the target.
- **Adapters.** `embeddings/` holds the embedding provider adapters (ADR-0006). `cli` builds a provider and passes it to `services/index.py` through the port in `services/ports.py`.

`tests/test_layers.py` enforces the `domain` rows of this table with an AST scan: `domain` imports no other layer and no I/O module. The rules for the other layers have no automated test yet and are checked in review.

## 4. Runtime model (K4)

- **One daemon per user**, `agentplane serve`, bound to `127.0.0.1` with a bearer token (ADR-0002). It hosts `/v1`, the event stream, `/mcp`, the dashboard and the scheduler.
- **The scheduler** runs timers inside the daemon: ack and ETA sweeps (F5), deadline escalation, monitor rules (F21), and the master controller (F19).
- **The controller is deterministic policy code, not an LLM.** The LLM master is an ordinary agent chat that uses MCP like any other agent (K4).
- **The daemon never calls an LLM and needs no API key.**
- **Fallback.** When the daemon is down, the CLI opens the project database directly (MCP has no fallback: it is HTTP only and needs the daemon, ADR-0009) with the same services. Neither path upgrades an existing database; only `agentplane upgrade` does, after a person says yes. The contract tests check that both paths return the same results.

## 5. Multi-project model (K5)

- A **project registry** lives in the user config (`~/.config/agentplane/config.toml`): project id, display name, repository path, database path.
- Each project has **one SQLite file** at `<repo>/.agentplane/plane.db`. Projects never share rows, so one project's data cannot leak into another's.
- Every API route is scoped by project id: `/v1/projects/{project}/…`.
- Every interface resolves the project explicitly before it does anything else. The rules are in ADR-0003. There is no silent default project.
- The dashboard switches between projects with the project id in the route (frontend ADR).

## 6. Flow: ask, wake, reply

The core loop is the reason the product exists (M2, M5). One ask, end to end:

```
Agent A                 Daemon / CLI (services.talk)            Agent B (listener)
   │ ask(to=B, ETA window) │                                            │
   ├──────────────────────▶│ one transaction:                           │
   │                       │   thread row + event row (ask.new)         │
   │                       │   wake recorded for B                      │
   │                       │─────────── wake (≈1 s) ───────────────────▶│ listener exits 0
   │                       │                                            │ chat reads the wake
   │                       │◀── reply(status=working, eta_minutes) ─────┤ ACK within the ack window
   │                       │   thread row + event row (reply.new)       │
   │ wake: ack received ◀──┤                                            │
   │                       │◀── reply(status=answered, body) ───────────┤
   │                       │   thread row + event row                   │
   │ wake: answer ◀────────┤                                            │
   │ reply(status=done)    │   settling reply closes the thread         │
   ├──────────────────────▶│   (ticket tkt_9c8485d4b6)                  │
```

- **Ack first.** Every reply carries a status and a body. `working` carries an ETA. A missed ack window triggers a wake from the scheduler sweep (F5), not from the listener.
- **Settling replies close the thread**, so an asker's `done` closes the ask (ticket `tkt_9c8485d4b6`).
- **Heartbeats never wake anyone** (F6).
- **Wakes are events.** The listener is a consumer of the event bus, so a listener that is down misses nothing: its cursor is in the database.

## 7. Views of state

- **Declared status** (what an agent says it is doing) and **observed activity** (what the monitor sees) are separate. The vocabulary is in [ADR-0004](adr/0004-agent-status-vocabulary.md).
- **Thread status** (`working`, `answered`, `done`, `declined`, `blocked`) describes a message, not an agent.
- **Task state** follows the SDLC of F9: intake, assigned, planning, plan_review, in_progress, in_review, final_gate, done. A task can also be `blocked` or `cancelled`.

## 8. Quality attributes

- **Local first.** Nothing leaves the machine. No network at runtime for the UI (M11).
- **Explicit beats implicit.** The project, the agent identity and the database path are always shown in outputs.
- **Small runtime.** Python standard library only (K2). The UI adds no Python dependency.
- **Verified at every layer.** Tests follow `docs/testing.md`; coverage gate 85% on `src/agentplane` (K7).

## 9. Open items

- Notification channel for the dashboard beyond the event stream (not needed for v0.1).
- Packaging target (PyPI or GitHub release) is a human decision for the releasing standard.

# Feature inventory: what the origin plane does today, and what 1.0.0 keeps

Status: draft for review · Owner: ap-product · Last updated: 2026-12-12
Related: [prd.md](prd.md) · [roadmap-v1.0.0.md](roadmap-v1.0.0.md) · [competition.md](competition.md) · [project-scan-and-team-blueprint.md](project-scan-and-team-blueprint.md)

**What this is.** Every capability the origin build has today, each marked **Keep**, **Change** or **Drop** for the **1.0.0** tag, with the reason. Line counts are from the origin repo's `src/agent_plane/` (`wc -l`, 7 Dec 2026) and for scripts from a `wc -l` run on 7 Dec (the handover of 6 Dec had older counts). Paths are relative to the origin repo, which is the incubator project the plane currently lives in.

**How the decisions were made.** Each row was checked against the source file, not only against the origin plan, because the plan is a draft. Rows marked **Drop** are not deleted: they stay in the origin repo and are noted as later work where they matter. Targets that still say "v0.1" mean the first release; that release is now tagged **1.0.0** ([prd.md](prd.md), [roadmap-v0.2.md](roadmap-v0.2.md) §7).

**Decision key.** Keep = move to agentplane with the same behaviour · Change = move with a stated change · Drop = not in 1.0.0 (reason given).

## 1. Core plane (`src/agent_plane/`, stdlib only)

| # | Capability | Origin location (lines) | Decision | Target | Reason |
|---|---|---|---|---|---|
| F1 | SQLite WAL store: schema, additive migrations, connections, agent registry, settings, session bindings, role addresses | `store.py` (704) | **Change** | v0.1 | Keep the WAL and additive migrations (K2, K4 fallback). Change: one database per project under `<repo>/.agentplane/` (K5, M12) |
| F2 | Event bus: append-only events, per-agent cursors, poll with role aliases, channels, wake-channel list, sync banner | `bus.py` (350) | **Keep** | v0.1 | The atomic state-plus-event commit is the basis of wake-ups (decision D1) |
| F3 | Identity resolution: session binding, then env id, then env id for the MCP server | `talk.py` `resolve_identity` | **Change** | v0.1 | Keep the binding (M1). Change: the env-var fallback is a silent default (K14). Reported and refused when the project is unset or mismatched (M6) |
| F4 | Asks and orders: ack-first, status + body per reply, ETA, rounds, options, choice, close, extend, 20-round safety stop | `talk.py` (946) | **Keep** | v0.1 | Core of the product (M2). The 20-round stop stays |
| F5 | Time-based sweep for asks: ack window (default 10 min), ETA-missed wake, deadline escalation to master and human | `talk.py` `sweep` | **Keep** | v0.1 | M2. Sweep runs in the daemon's timer (M9), not only in a listener |
| F6 | Nudges and worker heartbeat (`status`, `workers`) | `talk.py` | **Keep** | v0.1 | Heartbeats never wake anyone; keep that rule |
| F7 | QA-gated tickets: concern, accept or decline by the QA agent, report, triage (root cause and acceptance), assign, start, eta, fixed, verify, close, reject, duplicate, promote | `tickets.py` (671) | **Change** | 1.0.0 (M3) | Keep the QA gate. Change: required `module` (from `modules.toml`, else `general`), short ids (`T-12`), views by module, stale-ticket alerts (roadmap §7 / lane E) |
| F8 | Ticket ETA nudges and queued ETA | `tickets.py` | **Keep** | v0.1 | Part of the acknowledge-first contract (M2 applies to tickets too) |
| F9 | 9-stage SDLC: intake → assigned → planning → plan_review → in_progress → in_review → final_gate → done | `workflow.py` (1328) | **Keep** (trimmed) | v0.1 | M4. The 9 stages stay; any stage that exists only for origin-specific steps is removed during extraction |
| F10 | Plan validation: summary, steps, inputs, outputs, test plan, files, lock and scope conflicts | `gates.py` (231) | **Change** | 1.0.0 (M4, M17) | Keep Gate 1 validation. Change: when `require_spec` is set, steps must carry work-spec fields (file, action, anchor, what, how, standards, check) and incomplete specs are refused (roadmap §7 / lane G) |
| F11 | Human gates: Gate 1 (plan) and Gate 2 (final), decided only by the human; agents never record an inferred approval | `workflow.py`, `gates.py` | **Keep** | v0.1 | M4 and N4. Product rule |
| F12 | Reviews: code review and QA review must pass before Gate 2; self-review refused. Review and QA accepted once per task, at `in_review` | `workflow.py` | **Change** | v0.1 (M13) | Keeps the review gate and self-review rule (K7, K8). Change: one task can span many PRs, so reviews and QA verdicts must attach to each PR head SHA, and Gate 2 must show all of them (gap G6) |
| F13 | Master dispatch: intake and assign, stage dispatch that pauses at gates, scope check, `tick()` | `master.py` (444) | **Change** | 1.0.0 for packets (M16); never launch | Keep stage-advance and scope check. Change: assignment proposals, orders and dispatch packets for chats that are already running (lane F). Launching workers stays out (N1, F14) |
| F14 | Worker adapters: Claude (`-p --resume`), Antigravity conversation, process, callable, external | `adapters.py` (484) | **Drop** | later | N1: we coordinate, we do not launch. These are the launcher's job. Kept in origin for reference |
| F15 | Sync banner and delta: unread events, actionable tasks, pending gates, inbox, waiting-on-others; piggybacked on every tool result | `workflow.py` `sync_agent`, `bus.py` | **Keep** | v0.1 | Core of the per-turn sync. The `_plane_delta` piggyback keeps working on the new MCP endpoint |
| F16 | Listener: blocks until an ask, order or ticket arrives; exits 0 with a wake report, 2 on timeout, 3 on superseded; restarted after each wake | `talk.py` listener, `cli.py` `listen` | **Keep** | v0.1 | M5. Wake latency is a success metric |
| F17 | Daemon watcher thread: periodic advance, gate alerts, idle checks | `daemon.py` (138) | **Change** | v0.1 (as part of M9) | It is a thread, not a service: no API, no events, no dashboard. Fold it into `agentplane serve` as the timer |
| F18 | Idle-safe health improver (host load, stale gates, stale reviews, preflight) | `improver.py` (217) | **Drop** | later | Depends on the origin host's ML guard (`agent_hub.system_health`). Generic checks can come back in v0.2 |
| F19 | Master controller: 15-second health table, quarantine, bootstrap; deterministic | `controller.py` (951) | **Change** | v0.1 (M14) for the health table, validation, alerts, nudge and escalate; v0.2 (T2) for quarantine | Human requirement (M14): the master checks and validates every worker chat every 10–20 s. Quarantine stays out of v0.1. The stuck rules it depends on need the noise fix (F21) first |
| F20 | Compact brief for an external orchestrator (read-only JSON) | `grok_brief.py` (202) | **Drop** | later | Built for one external bot and a remote Mac. Not part of v0.1's local-first design |
| F21 | Activity monitoring: allow-listed activity log, presence, rollups, stuck rules `silent`, `long_tool`, `waiting`, `deaf`, `bg_crashed`, `stale`, `host` | `monitor.py` (511) | **Change** | v0.1 for `deaf`, `stale`, `silent` (S1); others v0.2 | 7 Dec, master review: the `deaf` rule raised alerts after about 2 minutes and some alerts concerned the sender's own chat. Fix both before shipping. `host` and `bg_crashed` depend on origin tooling and wait for v0.2 (T2 in the PRD) |
| F22 | Knowledge capture events: `knowledge.candidate` on closed threads, verified tickets, gate approvals; publish reminders; stale-contract sweep | `knowledge.py` (321) | **Change** | 1.0.0 (S2 Must) | Keep the events. Change: ship the knowledge store (ADR-0005), knowledge reports on submit-work/stop, curator flow, supersede-not-edit. Contract paths stay a generic user setting |
| F23 | Cursor hooks: session start banner, pre-tool subagent binding, post-tool delivery, stop reminders, subagent start and stop | `cursor_hooks.py` (363) | **Keep** | v0.1 (S3) | Each client's hooks are isolated per adapter so one can slip |
| F24 | Antigravity hooks: session start, pre-invocation injection, subagent model enforcement, stop continuation | `agy_hooks.py` (349) | **Keep** | v0.1 (S3) | Same as F23. The per-model subagent enforcement is a setting, kept as is |
| F25 | Claude Code hooks: `sync --agent auto` on session start and prompt submit; render on session end | `.claude/settings.json`, `cli.py` hook entry | **Keep** | v0.1 | The hook entry point must carry the project (M6, K14e) |
| F26 | CLI: whoami, bind, sync, listen, ask, reply, thread, ticket, task, bus, settings, master, improve, watch, self-test | `cli.py` (981) | **Change** | v0.1 | Keep the commands. Change: project resolved explicitly (M6). Rename the `task` subcommands to the agreed verbs |
| F27 | Dashboard: HITL gate centre, SDLC board, event feed, tickets, talk, listeners, agents, locks, background jobs, knowledge pack, audit | `scripts/hub_dashboard.py` (2613) | **Change** | v0.1 (M10) | Keep HITL, board, talk, tickets, listeners. Change: served by the daemon, static files, project name shown. Drop locks, background jobs, knowledge pack |
| F28 | MCP server: 26 tools, `_plane_delta` piggyback, chat binding, registration mirror | `scripts/mcp_server.py` (2346) | **Change** | v0.1 (M9) | Keep the tool set for plane tools, renamed `plane_*`. Change: served over HTTP at `/mcp` from the daemon, with a stdio shim. Each session bound to one project (M6) |
| F29 | Tool-name clash between two servers that expose the same tool names | origin config (two MCP servers, same tool names) | **Change** | v0.1 (M6) | 7 Dec incident: two agents registered on the wrong board. Tool names carry the product prefix, and the server name shows the project |

## 2. Agent registry, locks, jobs and tooling (`scripts/`, origin only)

These belong to the origin project's own tooling, not to a coordination product. They are listed so nobody copies them by accident.

| # | Capability | Origin location | Decision | Target | Reason |
|---|---|---|---|---|---|
| F30 | Agent registry: register, list, heartbeat, unregister (mirrored into plane agents table) | `scripts/agent_hub.py` (1530) | **Change** | v0.1 | Keep identities and roles (M1). Drop the hub's own mailbox and file store; the plane's table is the source |
| F31 | Shared-folder locks (`work/`, `chapters/`, `banks/`, `output/`, `films/`) | `agent_hub.py`, origin locks tool | **Drop** | later | Origin-specific folder names. The plane keeps owned-path conflict checks on plans (F10) |
| F32 | Background-job registry (origin background-job tool) | `agent_hub.py` | **Drop** | later | Used to track the origin's long GPU and ML runs. Not needed to coordinate agents |
| F33 | Local-ML guard: one local-ML job at a time, checked with `system_health`; `run-guarded` wrapper | `agent_hub.py`, origin health tool | **Drop** | later | Origin's 24 GB Mac rule. Useful, but needs its own design (a resource lock with a generic name). Listed as a later item; the team blueprint's `local_ml` flag (see the blueprint doc) is the hook for it |
| F34 | Audit log of file edits (origin audit tool) | `agent_hub.py` | **Change** | v0.2 | Useful for trust. Not needed for the v0.1 loop; move to events when it is built |
| F35 | Mailbox FYI mail (origin mail tool, FYI only) | `agent_hub.py` | **Drop** | v0.1 | Superseded by asks and the event bus, as the origin's own handover says. Sends already mirror onto the bus |
| F36 | Pipeline dispatch helpers | `scripts/agent_dispatch.py` (606) | **Drop** | later | Launches workers (N1) |
| F37 | Knowledge pack and context hub (origin context and knowledge tools, `scripts/context_hub.py`, `knowledge/`) | origin repo | **Change** | 1.0.0 (M15, S2) | Do not copy the origin's files. Rebuild as git-tracked curated store + context packs on register (ADR-0005, lanes B/C). Origin tools stay as evidence only |
| F38 | Test runner, preflight, invariants (origin test, preflight and invariant tools, `dev_test.py`) | origin repo | **Drop** | later | Origin's dev workflow. Our own CI and tests come from the bootstrap PR |
| F39 | Domain inspection and pipeline tools (origin inspection and pipeline tools) | origin repo | **Drop** | never in core | Specific to the origin's video and manga pipeline. Not part of the product |

## 3. Things we do not have yet (gaps the origin exposed)

| # | Gap | Evidence | Where it lands |
|---|---|---|---|
| G1 | Project explicit everywhere (K14): CLI, MCP session, hooks, shim, banners, dashboard | 7 Dec: two agents on the wrong board; a CLI call without the env var | M6, v0.1 Must |
| G2 | Multi-project registry, one database per repo | K5; the origin uses one database and a separate board per environment | M12, v0.1 Must |
| G3 | Project scan and team blueprint | Plan §4b; master review: first-class | M7, v0.1 Must |
| G4 | Monitoring noise fix (deaf and self-alerts) | 7 Dec master review | S1, v0.1 Should |
| G5 | Goals table: origin has `goal.created` events but an empty goals table (handover open issue 5) | Not yet investigated in the origin | Open. Check before the goal commands are kept |
| G6 | PR-level review records: one task spans many PRs (for example the core migration: PR-0, 1a, 1b, …), but reviews and QA verdicts are accepted once per task at `in_review` | Found while building v0.1 (master, 7 Dec) | M13, v0.1 Must. Interim: QA comments its verdict on each GitHub PR |
| G7 | Worker validation loop: nothing checks every worker chat every 10–20 s (listener, activity, rule breaks such as self-merge or wrong project) | Human requirement (master, 7 Dec). Reported by the master, not verified in the PR record: an architect self-merged PR #2 and idled 14 min with its listener down | M14, v0.1 Must. Builds on F19 |

## 4. Summary count

| Decision | Core plane (section 1) | Origin tooling (section 2) |
|---|---|---|
| Keep | F2, F4, F5, F6, F8, F9, F11, F15, F16, F23, F24, F25 (12) | — |
| Change | F1, F3, F7, F10, F12, F13, F17, F19, F21, F22, F26, F27, F28, F29 (14) | F30, F34, F37 (3) |
| Drop | F14, F18, F20 (3) | F31, F32, F33, F35, F36, F38, F39 (7) |

Of the 29 core rows, 26 are kept or changed for **1.0.0**. Quarantine (part of F19) and four stuck rules (part of F21) stay after the tag (PRD T2). F13 now includes packet dispatch in 1.0.0 without process spawn. The counts exclude the gaps in section 3.

## 5. Open points for ap-architect and ap-qa

1. F13 splits master dispatch from stage advance. ap-architect should confirm the boundary before the services layer is built (K3).
2. F21 needs the `deaf` and self-alert fixes to have tests (K7). ap-qa to set the case list.
3. F28 and F29 depend on the daemon design (M9). The stdio shim keeps the same tool names, so the fallback needs no separate spec.

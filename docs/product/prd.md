# agentplane v0.1: product requirements

Status: draft for review · Owner: ap-product · Last updated: 2026-12-07
Related: [roadmap-v1.0.0.md](roadmap-v1.0.0.md) · [roadmap-v0.2.md](roadmap-v0.2.md) · [competition.md](competition.md) · [project-scan-and-team-blueprint.md](project-scan-and-team-blueprint.md) · [feature-inventory.md](feature-inventory.md)

## 1. Problem

People who run several AI coding agents on one repository (Claude Code, Cursor, Antigravity) end up acting as the message bus between them. Agents cannot reliably tell each other what they need, nobody knows whether a request was handled, and a finished change can pass green checks while being wrong.

Evidence from the origin build, which ran for several days on one 24 GB Mac with about five agent chats:

- Before the plane existed, requests lived in markdown mail. Nothing recorded whether a request had been handled.
- Every chat synced under one shared identity, so messages were addressed to "the agent" rather than to a specific chat.
- A question waited until the human typed in the other chat. Nothing woke the idle agent.
- Wrong outputs passed checks: one shot was labelled with the wrong character and only a QA step caught it.
- On 7 Dec two agents landed on a board that belonged to another project. They had been registered through a same-named MCP server. A coordinating CLI call with no project set also hit the wrong board. This is the incident behind requirement M6.

agentplane is a local coordination layer for these agents. It gives them identities, fast asks with acknowledgement and an ETA, QA-gated tickets, SDLC tasks with human gates, wake-ups, and a dashboard. It does not run or sandbox agents.

## 2. Target users (personas)

| Persona | Setup | What they need from v0.1 | Priority |
|---|---|---|---|
| **P1 Solo developer** | One repo, 2–5 agent chats, one human (the developer) | Chats that can ask each other and wake up; a dashboard where they approve plans; no setup beyond install and init | **Primary** for v0.1 |
| **P2 Small team** | 3–10 people, each with several agent chats on the same repo or a few related repos | Per-person identities; clear ownership (which chat owns which folder); a shared board; no cross-project leaks | Secondary: v0.1 must not block it, v0.2 adds more |
| **P3 Enterprise platform team** | Many repos, central policy, audit needs | Central daemon, remote access, SSO, audit export | **Later** (not v0.1) |

v0.1 is designed and tested for P1. P2 uses the same features with more agents. P3 is out of scope.

## 3. Jobs to be done

| # | When… | I want to… | So that… |
|---|---|---|---|
| J1 | I have two agent chats on one repo and one needs a fact from the other | ask it and get an answer without typing into both chats | I stop relaying messages by hand |
| J2 | I send a request | know at once that the agent has seen it and when it will be done | I don't wait blind or ask twice |
| J3 | An agent says a fix is done | see evidence checked by an independent QA agent | I don't ship a wrong result that passed a green check |
| J4 | An agent wants to start a plan | review the plan and approve it myself | agents never start work I haven't seen |
| J5 | I open a new repo | get a proposal of how many agents the repo needs and which roles | I don't design the team from scratch |
| J6 | I run several projects | be sure every message, command and dashboard page is for the project I think it is | I never act on the wrong board |
| J7 | An agent goes quiet or its listener dies | be told | work doesn't stall unnoticed |

## 4. Onboarding journey

Target: a new user gets two chats talking to each other in under 5 minutes, following the README only.

| Step | User action | System response | Time budget |
|---|---|---|---|
| 1 | Install (`uv tool install agentplane` or `pipx install agentplane`) | Installs the CLI with no runtime dependencies | 1 min |
| 2 | `cd my-repo && agentplane init` | Creates `.agentplane/`, the database and the service config; shows what it will write to client config files and asks first | 1 min |
| 3 | Confirm the client changes | Writes MCP entries and hooks for detected clients, with a backup and diff; writes an `AGENTS.md` block | 30 s |
| 4 | Runs (or accepts) the scan | `agentplane scan` writes `scan.json` and `scan.md`; the team proposal appears (see [project-scan-and-team-blueprint.md](project-scan-and-team-blueprint.md)) | 30 s |
| 5 | Approves or edits the team blueprint | Dashboard shows modules, roles and tiers (lean 3 / recommended 5 / full 7); the user approves | 1 min |
| 6 | Pastes one join prompt per role into each chat | Each chat binds to its identity, starts a listener and posts "ready" | 30 s per chat |
| 7 | Sends the first ask from chat A to chat B | Chat B acknowledges at once; chat A sees the acknowledgement in its next turn; the answer wakes chat A | 1 min |

Requirements that make this work:

- Every step prints the project name it acts on (M6).
- Every write to a file outside the repo asks first and shows a diff.
- Failure in any step leaves a message that names the next command to run. It never leaves a half-configured state without saying so.

## 5. Feature list and priorities (MoSCoW)

"Must" means v0.1 does not ship without it. "Should" means it ships in v0.1 unless it threatens the release date, and then moves to v0.2. "Could" and "Won't" items are listed so they are not added by accident.

### 5.1 v0.1

| ID | Feature | Priority | Notes and evidence |
|---|---|---|---|
| M1 | **Identity and chat binding** per chat (Claude Code session id, Cursor conversation id, Antigravity conversation id); `whoami`; the MCP tools refuse to act as another identity | Must | Shared identity made every chat look like "the agent" (origin build, first days) |
| M2 | **Asks and orders** with acknowledge-first (`working` + ETA), status + body on every reply, ETA nudges, deadline escalation, 20-round safety stop | Must | Human request: "give intimation and ETA". Origin: default ack window 10 min |
| M3 | **QA-gated tickets**: anyone raises a concern; only the QA agent accepts or declines; triage needs a root cause and acceptance criteria; verify before close | Must | One gatekeeper deduplicates and demands evidence |
| M4 | **SDLC tasks with two human gates**: plan validation (inputs, outputs, test plan, files, lock/scope conflicts); Gate 1 before code and Gate 2 before done; agents never record a gate decision they inferred | Must | Human-only gates are a product rule, not a setting |
| M5 | **Wake-ups and sync**: a listener (background job or foreground command) wakes an idle chat on ask, order or ticket; a sync banner each turn shows the inbox and what others owe | Must | Origin: a chat was woken about 1 s after an order arrived |
| M6 | **Explicit project, never a silent default** (K14): every CLI command resolves its project from `--project` or by walking up to `.agentplane/`; no project means an error; each MCP session is bound to one project and a mismatch is refused; banners, responses and dashboard pages show the project name; env vars may select a project but are reported in output; the stdio shim and hooks carry the project | Must | 7 Dec incident: two agents on the wrong board through a same-named MCP server; a CLI call with no env var hit the wrong board |
| M7 | **Project scan and team blueprint** (`agentplane scan`, `/agentplane:understand`, `team.toml`, blueprint page) | Must | Master's review (7 Dec): first-class v0.1 item, not a later phase. Detail in [project-scan-and-team-blueprint.md](project-scan-and-team-blueprint.md) |
| M8 | **Install, init, join prompts**, `doctor` (service, port, token, client config, hook versions, listeners, schema version) | Must | Path P4 in the plan; success criterion is the 5-minute journey |
| M9 | **Service** `agentplane serve` (one localhost daemon: REST `/v1`, event stream, MCP over HTTP at `/mcp`, dashboard, sweep timers); bearer token; stdio shim `agentplane mcp` and direct-SQLite CLI fallback when the daemon is down | Must | Plan §2: one process to upgrade; sweeps run without a listener |
| M10 | **Dashboard** (localhost): HITL gate centre, board, talk (asks and orders with ETA and rounds), tickets, listeners, project name in the header | Must | Humans approve gates here; the dashboard is the human's control surface. Minimal in v0.1 (master, 7 Dec): the full UI and its owner are set after ap-core's services PR (task_aec487e973) |
| M11 | **Local-only, zero runtime dependencies**: Python standard library, SQLite WAL, no network calls from the daemon, no API key | Must | Plan §1 and K2/K4. Makes the security story simple |
| M12 | **Multi-project registry**: one daemon serves several repos, one database per repo, routes scoped by project id | Must | K5. Needed for M6 to mean anything |
| M13 | **PR-level review records**: one SDLC task links to many pull requests (for example a core migration split into PR-0, 1a, 1b, …); each PR gets its own review and QA verdict tied to its head SHA; Gate 2 shows all of them | Must | Found while building v0.1 (master, 7 Dec). The origin accepts a review or QA verdict only once per task at `in_review`. Interim until M13 ships: QA comments its verdict on each GitHub PR |
| M14 | **Worker validation loop** (master controller): checks and validates every worker chat every 10–20 s. Checks: listener up, last activity, current tool, status against real activity, inbox age, ETA overdue. Validates: right project (K14), own worktree (K11), owned paths only, no self-merge (K8, K16), drafts (K15), acknowledge-first. Acts: health table, de-duplicated alerts, nudge, escalate. Deterministic; no LLM | Must | Human requirement (master, 7 Dec). Evidence, reported by the master on 7 Dec and not verified in the PR record: an architect self-merged PR #2 and then idled 14 min with its listener down; a listener restart failed silently. GitHub shows PR #2 merged from the human's account, so the record cannot show who clicked merge |
| S1 | **Activity monitoring** with presence and the stuck rules that caused incidents: `deaf` (inbox waiting, listener down), `stale`, `silent` | Should | Origin: deaf alerts after 2 min and self-alerts. Fix the noise before adding rules |
| S2 | **Knowledge capture hooks**: the plane emits candidate events on closed threads, verified tickets and gate approvals; the knowledge store itself is out of scope | Should | The knowledge-agent intake is a later item |
| S3 | **Cursor and Antigravity adapters** at parity with Claude Code for M1, M2, M5 | Should | Each client's hooks differ and are less documented; isolate them so one can slip without blocking the release |
| S4 | **Doctor/upgrade** commands beyond `doctor` (`upgrade`, `uninstall`) | Should | `uninstall` must remove exactly what init added |
| S5 | **Claude Code plugin** and marketplace entry (`/agentplane:join`, `/agentplane:understand`) | Should | Shortens the join step. The CLI join prompt remains the fallback |
| S6 | **`agentplane scan --diff`**: compares the scan with the approved blueprint and raises changes as an ask to the human (never an automatic edit) | Should | Plan §4b puts it in the same phase as the blueprint (P4b). Detail in [project-scan-and-team-blueprint.md](project-scan-and-team-blueprint.md) §5, TB-8 |

### 5.2 v0.2

| ID | Feature | Notes |
|---|---|---|
| T2 | Full stuck-rule set (`long_tool`, `waiting`, `bg_crashed`, `host`) and the quarantine policy loop (controller; the health table and validation are v0.1 under M14) | Needs S1 noise fixed first |
| T3 | Knowledge-agent intake of candidate events (review threads, supersede) | Depends on S2 |
| T4 | Brew and PyPI install paths beyond the first release; macOS and Linux service units | Brew after a stable release |
| T5 | Group discussions (multi-party asks with consensus) | Deferred in origin |
| T6 | Mirror tickets one way to an external list (for example ClickUp), opt-in | Needs an explicit human decision because content leaves the machine |

### 5.3 Later

| ID | Feature |
|---|---|
| L1 | Remote access and team sharing (P2 and P3 personas) |
| L2 | Enterprise identity (SSO), audit export, central policy |
| L3 | Windows support |
| L4 | Hosted service |

### 5.4 Won't (explicit non-goals)

| ID | Non-goal | Why |
|---|---|---|
| N1 | **We coordinate agents; we do not launch or sandbox them.** No process spawning of agent chats, no containers, no worktree creation on the user's behalf in v0.1 | The orchestrators already do this well (see [competition.md](competition.md)). Launching would make us a second orchestrator and widen the security surface |
| N2 | No LLM calls in the daemon and no API key. The master can be an agent chat that uses the same MCP tools | Keeps cost and data flow visible |
| N3 | No network exposure: localhost bind only, bearer token, no remote access in v0.1 | Plan §6 security decision |
| N4 | No automatic gate approval by any agent, controller or script | Human-only gates are a product rule |
| N5 | No automatic merge or force-push by any agent | Human merges every PR (K8) |
| N6 | No content sent to an external service without an explicit human decision | Plan §1 principle |
| N7 | Not a chat client and not a replacement for Claude Code, Cursor or Antigravity | We sit between them |

## 6. Success metrics

Measured during the v0.1 dogfood week on the origin repo and on one outside repo.

| Metric | Target | How measured |
|---|---|---|
| Time to first answered ask between two chats, fresh Mac, README only | Under 5 minutes | Timed run, three people, one of them not on the team |
| Acknowledgement within the ack window (default 10 min) | At least 95% of asks | Thread data: first reply time |
| Missed ETAs that wake the owner | Fewer than 1 per day after the first two days | Thread data: `eta_missed` events |
| Wrong-project actions (M6) | Zero in the dogfood week | Log review; any incident is a release blocker |
| Gate decisions recorded by an agent without a human decision | Zero | Audit of gate records against dashboard decisions |
| Tickets closed without QA verify | Zero | Ticket history |
| Multi-PR tasks reaching Gate 2 with a PR that has no QA verdict on its head SHA | Zero | Gate 2 review of the task's PR list (M13) |
| Worker-chat problems (listener down, rule breaks under K8, K11, K14, K15, K16) flagged within 20 s, with one alert per incident | 100% in the dogfood week | Health-table history against injected test cases (M14) |
| Listener wake latency (event to chat woken) | About 1 s for background jobs; under 100 ms once the event stream is used | Timed test in the origin repo |
| Cold scan reproduces the recommended team for the origin repo | Yes (5 roles) | Scan output compared with the approved blueprint |
| Cold scan of one outside repo, checked by hand | Proposal accepted or edited by a reviewer with no more than two changes | Manual check |

## 7. Open questions (for the master and the human)

1. Resolved 7 Dec (master, per KICKOFF K4): the daemon (M9) ships in v0.1. The direct-SQLite CLI and the stdio shim are the fallback when the daemon is down, not a replacement.
2. Which client list is v0.1? The plan says Claude Code, Cursor and Antigravity. Cursor and Antigravity are S3 (Should), so the release can ship with Claude Code as the only fully tested client.
3. Name check: PyPI and GitHub availability of `agentplane` has to be confirmed before the first release.

## 8. Decisions carried in from the kickoff

| # | Decision | Where it lands in this PRD |
|---|---|---|
| K1 | Package `agentplane`, src layout, Python 3.11+ | Install step; CI matrix in the plan |
| K2 | Standard library only at runtime | M11 |
| K3 | Layered architecture (domain, storage, services, interfaces) | Architecture follow-up (ap-architect); no requirement here |
| K4 | One localhost daemon, LLM-free, with the CLI fallback | M9, N2 |
| K5 | Multi-project from day one | M12 |
| K6 | Dashboard UI built to static files | M10 |
| K7 | Quality bar (tests, typed APIs, coverage target) | ap-qa owns the gate |
| K8 | Human merges every PR | N5 |
| K9 | Migration is a copy, no changes to the origin repo | Migration doc (not in this PR) |
| K14 | The target project is always explicit | M6 |

# agentplane 1.0.0 roadmap

Status: accepted · Owner: ap-product · Date: 2026-12-12 · Progress audited: 2026-12-12 against `main` at `6743102` (merged PRs from **#60** to **#126**)
The human approved the open questions in [prd.md](prd.md) §7, the scope changes in [roadmap-v0.2.md](roadmap-v0.2.md) §7, and [ADR-0005](../adr/0005-context-and-knowledge-store.md) and [ADR-0006](../adr/0006-semantic-repo-index.md).
Related: [prd.md](prd.md) · [roadmap-v0.2.md](roadmap-v0.2.md) · [competition.md](competition.md) · goal `goal_7ff942b3a5`

## 1. Ship target

**1.0.0 is the first tagged public release.** Its scope is the PRD Musts (M1–M14) plus lanes A–G in the v0.2 roadmap. Should items ship when they do not move the tag. The non-goals N1–N7 stay in force: the product dispatches work to chats that are already running, the daemon does not call a generating model, and agents do not approve gates or merge pull requests.

**Decided by the human, 2026-12-13:** 1.0.0 ships with search as it is (hybrid recall@10 0.66, keyword 0.48 on this repository; see [testing.md](../testing.md#retrieval-quality-adr-0006-section-6)). The 0.8 recall target moves to after 1.0.0; the original target in [ADR-0006](../adr/0006-semantic-repo-index.md) section 6 is kept as written. Dated audit rows below are not rewritten.

The v0.2 roadmap §7 changes are in this release:

- M7 includes the semantic index (ADR-0006).
- Knowledge capture is a Must, with the store in ADR-0005. The intake that was T3 is lane C.
- Context packs on register, dispatch packets, and work specs checked before execution are Musts.
- A ticket's module is required: a module from `modules.toml`, or `general`. Short ids and stale-ticket alerts are part of the same rule.
- The daemon may call a local embedding model. It still has no API key and does not call a generating model.

The package name stays `agentplane` in this plan. [competition.md](competition.md) §4 records that the name is already used on PyPI and npm. Confirming the published name is a gate on the tag. A rename is a separate ADR.

## 2. Phases

Lane detail and the week grid stay in [roadmap-v0.2.md](roadmap-v0.2.md) §4 and §6. This page says which of that work is left before the tag.

| Phase | Status (2026-12-12) | What closes | Done when |
|---|---|---|---|
| **P0** | **Met** (#60, #76, #103; e2e suite from #53) | Onboarding week 1 on macOS (`serve --detach` and `doctor`) | `init` leaves one detached daemon running, a second start does not launch another process, and `doctor` names the next command for each failed check. The five-minute journey is green on macOS |
| **P1** | **Partial** (#67, #69, #71). Open: the Health page still reads a mock | The rest of week 1 | `GET /v1/projects/{project}/health` is the Health page's source. Tickets have short ids (`T-12`). `agentplane join` prints the one prompt for a new chat |
| **P2** | **In progress** | Weeks 2 and 3 of lanes A–G | The week 2 and week 3 cells in the v0.2 grid are done, including daemon autostart across reboots, pack on register, the knowledge report, the index, the new HTTP groups, dispatch packets, and anchor checks |
| **P3** | Open | Release candidate and dogfood | The week 4 cells are done, and the PRD §6 metrics pass on the origin repository and on one outside repository |
| **P4** | Open (name conflict still blocks packaging claims) | Tag | `pyproject` version is `1.0.0`, the tag `v1.0.0` is on the default branch, and the published package name is confirmed |

### P2 headlines

Weeks 2 and 3, by lane. The cell text in the v0.2 grid is the checklist. A cell is **Met** only when a user can reach it on `main` from the CLI, REST, MCP or the dashboard; code that only unit tests call is **Partial**.

| Lane | Week 2 | Week 3 |
|---|---|---|
| A Onboarding | **Met**: daemon autostart (#72); join prompt (#69, #78) | **Met**: uninstall (#76); five-minute e2e test (#53). The README quick start is in (#126); no timed run of the lane's done-when (two chats in under five minutes from the README only) is recorded |
| B Context | **Met**: pack on register, session start for a bound session, checkpoints (#61, #74, #80) | **Partial**: `resume` (#74). Open: budget tuning on two repositories |
| C Knowledge | **Partial**: submit-work and ticket fixed refuse to close without a report, and REST keeps it (#73, #74, #92, #94). The stop hook reminds about a checkpoint only and asks for no report. Open: curator flow; automatic candidates from threads and tickets | **Partial**: manual `knowledge sweep-evidence` (#80); Knowledge page on mock data (#65). Open: check on commit; review ages; distill; knowledge list route |
| D Scan and index | **Met**: chunking; embedding providers; `index.db` (#64, #68). `index` defaults to the test `stub` provider, so real embeddings need `--provider` | **Partial**: unchanged chunks are not re-embedded, and a provider change re-embeds (#64, #98). `search` is keyword only, also on SQLite without FTS5 (#104). Open: hybrid search; eval set and recall target |
| E API and controller | **Partial**: project `/health` and short ticket ids (#67). Open: `/context` and `/knowledge` REST routes (MCP has `plane_context`, and `plane_knowledge` for proposals only); ticket views and links | **Partial**: `/work` routes (#87). Open: `/search` route and tool; MCP dispatch tool; stale-ticket alerts (only ack and ETA nudges exist) |
| F Orchestrator | **Met**: assignment proposal and confirmed order, from `work assign` and REST (#66, #87). Items come from approved plans with structured steps; a proposal names an owner only with a module map and an eligible listening agent | **Partial**: `work packet` builds a dispatch packet (#75, #87). Open: subagent closure; nothing outside tests can mark a work item done |
| G Work specs | **Partial**: anchor and pattern checks exist in `validate_plan` (#75), but no interface sets `require_spec` or passes the symbol map | **Met**: one-step packets and the blocked-step ask, from `work packet` and `work block` (#75, #79, #87). The 10-task small-model benchmark is week 4 |

Work specs stay optional unless the plan sets `require_spec`. Free-text steps stay valid when that flag is off.

### P3 headlines

The dogfood week measures [prd.md](prd.md) §6. Week 4 of the grid is the same exit: the context quiz, knowledge publish and supersede, search recall, controller fault injection, an end-to-end goal run, and the ten-task small-model benchmark.

## 3. Must progress (merged PRs #60–#126)

Evidence date: 2026-12-12, `main` at `6743102`. **Met** means a user can reach the behaviour on `main`. **Partial** names what is missing. Neither means the §6 dogfood metric already passed. Open pull requests do not count.

| Must / item | Status | Evidence (merged PR) and what is open |
|---|---|---|
| M3 short ids and required module | **Partial** | Short ids and the module rule are met (#67, #71). Open: stale-ticket alerts |
| M7 scan and semantic index | **Partial** | Scan, chunks, embeddings and `index.db` (#64, #68, #104). Open: search is keyword only, so stored vectors are not used; the default provider is the test `stub`; no `team.toml`, blueprint page or `/agentplane:understand` |
| M8 install / init / join / doctor | **Met** from source, for Claude Code | #60, #69, #70, #76, #103. There is no published package yet (P4) |
| M9 `serve` detach / daemon lifecycle | **Met** (core) | #60; signals stop the daemon (#103); autostart across reboot #72. The dashboard is served only after a UI build (`ui/`) |
| M14 worker validation and health | **Partial** | Controller and `GET /v1/projects/{project}/health` (#67). Open: the Health page still reads a mock (`USE_HEALTH_MOCKS`); knowledge-debt alerts; dogfood proof of the 10–20 s validation |
| M15 context packs on register | **Partial** | Pack with rules, module brief, open work and handoffs (#61, #74, #80). Open: knowledge entries, symbol map and active agents are not in the pack |
| M16 dispatch for agents and subagents | **Partial** | Proposal, confirmed order, packet and blocked-step ask from `agentplane work` and `/v1/.../work` (#66, #75, #79, #87). Open: no MCP tool; a work item cannot be closed, so a step with `depends_on` stays blocked. Plans are submitted over REST only |
| M17 structured work specs | **Partial** | `validate_plan` enforces specs when `require_spec` is set (#75; standards headings #96), but no CLI, REST or MCP call can set it, and the symbol-map checks run only in tests |
| S2 knowledge store and capture | **Partial** | Store, and a required report on closing that is kept (#73, #74, #84, #92, #94). Open: the CLI and MCP have no submit-work or ticket-fixed call; automatic candidates; curator flow and supersede |
| P0 done-when | **Met** | #60, #76, #103, e2e #53 |
| P1 done-when | **Partial** | Short ids and `join` met (#67, #69, #71). Open: the Health page's source is a mock |

### PR → Must map (#60–#126)

Pull requests in this range that are not listed are fixes to the dashboard, the daemon, documents or CI and change no status.

| PR | Title (short) | Marks |
|---|---|---|
| #60 | `serve --detach` + doctor next command | P0, M8, M9 |
| #61 | Context pack for register / session start | M15, lane B |
| #62 | Roadmap 1.0.0 page | Docs |
| #63 | PRD §7 fold into Musts | Docs (M15–M17, S2 Must) |
| #64 | Index D2–D4 | M7, lane D week 2 |
| #65 | Knowledge page (mocks) | Lane C week 3 UI (partial) |
| #66 | Assignment proposal + order (service) | M16, lane F week 2 |
| #67 | Project `/health` + short ticket ids | P1, M3, M14 |
| #68 | Index follow-up (`allow_remote`) | M7 |
| #69 | `agentplane join` paste prompt | P1, M8, lane A |
| #70 | Global flags after scan/index/search/join | M8 |
| #71 | Live ticket `short_id` in UI | M3, P1 |
| #72 | Daemon autostart (launchd / systemd) | Lane A week 2, M9 |
| #73 | Require closing knowledge report | S2 |
| #74 | Pack on register, checkpoints, knowledge sink | M15, S2 |
| #75 | Subagent packet + plan anchors | M16, M17, lanes F/G |
| #76 | Doctor next commands + uninstall reverse | P0, M8, lane A week 3, S4 |
| #77 | Search page stub | Search page (stub) |
| #78 | Join prompt says register returns the pack | M8, M15 |
| #79 | Blocked-step ask to the planner | M17, lane G week 3 |
| #80 | Session-start inject, `context`, evidence sweep | M15, lanes B/C |
| #84 | Knowledge index refresh before reads | S2 |
| #87 | `agentplane work` and `/v1` work routes | M16, lanes E/F/G |
| #92, #94 | Keep closing reports in the daemon and stdio MCP (the stdio MCP was later removed, ADR-0009) | S2, lane C week 2 |
| #96 | Standards headings checked with `require_spec` | M17 (service only) |
| #98 | Re-embed on provider change | M7, lane D week 3 |
| #103 | Signals stop the daemon; detach fix | P0, M8, M9 |
| #104 | Keyword search on SQLite without FTS5 | M7 |
| #126 | README quick start | Lane A |

Still open before the tag: the Health page on live data, `/context`, `/knowledge` and `/search` routes, stale-ticket alerts, work-item and subagent closure, a way to set `require_spec`, automatic knowledge candidates, hybrid search and its recall target (decided by the human, 2026-12-13: not a condition for the tag, target moved after 1.0.0), the context quiz (9 of 10), the curator flow, a timed README-only journey, P3 dogfood metrics, and the P4 published-name decision ([competition.md](competition.md) §4).

## 4. Exit

The tag waits on the acceptance list for goal `goal_7ff942b3a5`:

- Two chats answer each other in under five minutes on a clean Mac, from the README only.
- A context pack on register answers the module quiz (9 of 10) inside the budget.
- Submit-work requires a knowledge report, and packs include only active entries.
- Scan and hybrid search work, and keyword search works when no embedding provider is installed.
- Dispatch packets go to agents and subagents without starting a process.
- `validate_plan` enforces work specs when the plan sets `require_spec`.
- The dogfood week has zero wrong-project actions and zero gate decisions recorded by an agent.
- The GitHub tag is `v1.0.0` and the published name is confirmed.

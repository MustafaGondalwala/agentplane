# agentplane 1.0.0 roadmap

Status: accepted · Owner: ap-product · Date: 2026-12-12 · Progress audited: 2026-12-12 (merged PRs **#60–#76**)
The human approved the open questions in [prd.md](prd.md) §7, the scope changes in [roadmap-v0.2.md](roadmap-v0.2.md) §7, and [ADR-0005](../adr/0005-context-and-knowledge-store.md) and [ADR-0006](../adr/0006-semantic-repo-index.md).
Related: [prd.md](prd.md) · [roadmap-v0.2.md](roadmap-v0.2.md) · [competition.md](competition.md) · goal `goal_7ff942b3a5`

## 1. Ship target

**1.0.0 is the first tagged public release.** Its scope is the PRD Musts (M1–M14) plus lanes A–G in the v0.2 roadmap. Should items ship when they do not move the tag. The non-goals N1–N7 stay in force: the product dispatches work to chats that are already running, the daemon does not call a generating model, and agents do not approve gates or merge pull requests.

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
| **P0** | **Met** (#60, #76; e2e suite from #53) | Onboarding week 1 on macOS (`serve --detach` and `doctor`) | `init` leaves one detached daemon running, a second start does not launch another process, and `doctor` names the next command for each failed check. The five-minute journey is green on macOS |
| **P1** | **Met** (#67, #69, #71) | The rest of week 1 | `GET /v1/projects/{project}/health` is the Health page's source. Tickets have short ids (`T-12`). `agentplane join` prints the one prompt for a new chat |
| **P2** | **In progress** (many week-2 cells met; week-3 still open) | Weeks 2 and 3 of lanes A–G | The week 2 and week 3 cells in the v0.2 grid are done, including daemon autostart across reboots, pack on register, the knowledge report, the index, the new HTTP groups, dispatch packets, and anchor checks |
| **P3** | Open | Release candidate and dogfood | The week 4 cells are done, and the PRD §6 metrics pass on the origin repository and on one outside repository |
| **P4** | Open (name conflict still blocks packaging claims) | Tag | `pyproject` version is `1.0.0`, the tag `v1.0.0` is on the default branch, and the published package name is confirmed |

### P2 headlines

Weeks 2 and 3, by lane. The cell text in the v0.2 grid is the checklist. Marks below are from merged PRs **#60–#76** (plus noted follow-ups).

| Lane | Week 2 | Week 3 |
|---|---|---|
| A Onboarding | **Met**: daemon autostart (#72); join prompt (#69, #78) | **Partial**: uninstall / reverse-init (#76). Five-minute e2e suite exists (#53); dogfood timing is still P3 |
| B Context | **Met**: pack on register and session start; checkpoints (#61, #74) | Open: resume; budget tuning on two repositories |
| C Knowledge | **Partial**: required knowledge report on close (#73, #74). Curator / candidate intake still thin vs ADR-0005 full lane | **Partial**: Knowledge page mocks (#65). Open: evidence-hash on commit; review ages; distill; live Knowledge list API |
| D Scan and index | **Met**: chunking; embedding providers; `index.db` (#64, #68) | Open: hybrid search polish; incremental re-index; eval / recall target |
| E API and controller | **Partial**: project `/health` + short ticket ids (#67, #71). Open: full `/context` and `/knowledge` route groups | **Partial**: Search stub (#77, after #76). Open: `/dispatch` HTTP group; stale-ticket alerts |
| F Orchestrator | **Met**: assignment proposals and confirm order (#66) | **Met / follow-up**: dispatch packet + anchors (#75); blocked-step ask (#79, after #76). Subagent closure still to prove end-to-end |
| G Work specs | **Met**: anchor checks against the symbol map (#75) | **Partial**: one-step packets + blocked-step ask (#75, #79). Small-model 10-task benchmark is P3 |

Work specs stay optional unless the plan sets `require_spec`. Free-text steps stay valid when that flag is off.

### P3 headlines

The dogfood week measures [prd.md](prd.md) §6. Week 4 of the grid is the same exit: the context quiz, knowledge publish and supersede, search recall, controller fault injection, an end-to-end goal run, and the ten-task small-model benchmark.

## 3. Must progress (merged PRs #60–#76)

Evidence date: 2026-12-12. "Met" means the behaviour landed on `main` under those PRs (or an earlier prerequisite). It does **not** mean the §6 dogfood metric already passed.

| Must / item | Status | Evidence (merged PR) |
|---|---|---|
| M3 short ids + live ticket module | **Met** | #67, #71 (module rule earlier; short ids live in UI) |
| M7 semantic index (chunk + embed + `index.db`, keyword fallback) | **Met** (core) | #64, #68; scan structure earlier. Hybrid/eval still open |
| M8 install / init / join / doctor | **Met** | #60, #69, #70, #76 (join + doctor next-commands + uninstall reverse) |
| M9 `serve` detach / daemon lifecycle | **Met** (core) | #60; autostart across reboot #72 |
| M14 / health surface | **Partial** | Controller + `/health` API #67; Health page reads live project health. Full 10–20 s validation + knowledge-debt alerts still need dogfood proof |
| M15 context packs on register | **Met** | #61, #74, #78 |
| M16 dispatch packets (no process spawn) | **Met** (core) | #66, #75; #79 blocked-step ask |
| M17 work-spec / `require_spec` validation | **Met** (core) | #75 (anchors); earlier work-spec domain PRs |
| S2 knowledge store + required report | **Partial → mostly Met** | Store earlier; required closing report #73, #74. Curator queue / supersede UX still open |
| P0 done-when | **Met** | #60, #76 + e2e #53 |
| P1 done-when | **Met** | #67, #69, #71 |

### PR → Must map (#60–#76)

| PR | Title (short) | Marks |
|---|---|---|
| #60 | `serve --detach` + doctor next command | P0, M8, M9 |
| #61 | Context pack for register / session start | M15, lane B |
| #62 | Roadmap 1.0.0 page | Docs |
| #63 | PRD §7 fold into Musts | Docs (M15–M17, S2 Must) |
| #64 | Index D2–D4 | M7, lane D week 2 |
| #65 | Knowledge page (mocks) | Lane C week 3 UI (partial) |
| #66 | Assignment proposal + order | M16, lane F week 2 |
| #67 | Project `/health` + short ticket ids | P1, M3, M14 surface |
| #68 | Index follow-up (`allow_remote`) | M7 |
| #69 | `agentplane join` paste prompt | P1, M8, lane A |
| #70 | Global flags after scan/index/search/join | M8 polish |
| #71 | Live ticket `short_id` in UI | M3, P1 |
| #72 | Daemon autostart (launchd / systemd) | Lane A week 2, M9 |
| #73 | Require closing knowledge report | S2 / C1 |
| #74 | Pack on register, checkpoints, knowledge sink | M15, S2 |
| #75 | Subagent packet + plan anchors | M16, M17, lanes F/G |
| #76 | Doctor next-commands complete + uninstall reverse | P0/P1 polish, M8, S4 |

Still open before the tag (not claimed met by #60–#76 alone): full `/context` and `/knowledge` HTTP groups, stale-ticket alerts, hybrid-search eval / recall target, context quiz 9/10, knowledge curator completeness, P3 dogfood metrics, and the P4 published-name decision ([competition.md](competition.md) §4).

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

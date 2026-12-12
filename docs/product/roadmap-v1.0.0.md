# agentplane 1.0.0 roadmap

Status: accepted · Owner: ap-product · Date: 2026-12-12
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

| Phase | What closes | Done when |
|---|---|---|
| **P0** | Onboarding week 1 on macOS. Pull request 60 (`serve --detach` and `doctor`) | `init` leaves one detached daemon running, a second start does not launch another process, and `doctor` names the next command for each failed check. The five-minute journey is green on macOS |
| **P1** | The rest of week 1 | `GET /v1/projects/{project}/health` is the Health page's source. Tickets have short ids (`T-12`). `agentplane join` prints the one prompt for a new chat |
| **P2** | Weeks 2 and 3 of lanes A–G | The week 2 and week 3 cells in the v0.2 grid are done, including daemon autostart across reboots, pack on register, the knowledge report, the index, the new HTTP groups, dispatch packets, and anchor checks |
| **P3** | Release candidate and dogfood | The week 4 cells are done, and the PRD §6 metrics pass on the origin repository and on one outside repository |
| **P4** | Tag | `pyproject` version is `1.0.0`, the tag `v1.0.0` is on the default branch, and the published package name is confirmed |

### P2 headlines

Weeks 2 and 3, by lane. The cell text in the v0.2 grid is the checklist.

| Lane | Week 2 | Week 3 |
|---|---|---|
| A Onboarding | Daemon autostart; join prompt | Uninstall; five-minute end-to-end test |
| B Context | Pack on register and session start; checkpoints | Resume; budget tuning on two repositories |
| C Knowledge | Report on submit-work, ticket fixed, and the stop hook; curator; candidates from threads and tickets | Evidence-hash check on commit; review ages; distill; Knowledge page |
| D Scan and index | Chunking; local embedding provider; `index.db` | Hybrid search; incremental re-index; eval set |
| E API and controller | `/context` and `/knowledge`; ticket views and links | `/search` and `/dispatch`; stale-ticket alerts |
| F Orchestrator | Assignment proposals; orders | Dispatch packet; subagent closure |
| G Work specs | Anchor and pattern checks against the symbol map | One-step packets; a blocked step becomes an ask |

Work specs stay optional unless the plan sets `require_spec`. Free-text steps stay valid when that flag is off. Anchor, `how` range, and standards-heading checks wait on the symbol map.

### P3 headlines

The dogfood week measures [prd.md](prd.md) §6. Week 4 of the grid is the same exit: the context quiz, knowledge publish and supersede, search recall, controller fault injection, an end-to-end goal run, and the ten-task small-model benchmark.

## 3. Already on the way to this tag

These week-1 pieces are merged or in review. They are not P1 leftovers.

- Client config from `init`, and `doctor`'s next-command checks, are in review as pull request 60 (P0).
- The module map, the context pack (rules, module brief including `docs`, open work, token budget), the knowledge entry schema, the search-hit shape, and the work-spec step shape are merged or on a branch waiting to merge.
- The Health page exists. It still reads a mock until the live `/health` route in P1 is what the page calls.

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

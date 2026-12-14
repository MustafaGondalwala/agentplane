# 1.0.0 release checklist

Status: draft · Covers: [roadmap-v1.0.0.md](product/roadmap-v1.0.0.md) §2 (P4) and §4 (exit) · [releasing.md](standards/releasing.md) §1–§2

How to read the status column:

- **Unverified:** nothing in the repository shows the item has been run or met. This is the default.
- **Repo proves it:** a file or config in the repository shows the item is in place. It does not show a run passed.
- **Open:** the repository shows the item is not met yet.
- **Waived:** the human decided to release without it.

Update the status and evidence when a check is run. Link the run, the CI job, or the PR that proves it.

## A. Exit criteria (roadmap §4)

| # | Criterion | Status | Evidence / related merged work |
|---|---|---|---|
| A1 | Two chats answer each other in under five minutes on a clean Mac, from the README only | Unverified | Scripted walk of the README as commands on macOS (`54d520db`, 2026-12-14): install from the GitHub commit, `init`, two agents, ask, wake, answer, close in 11 seconds of machine time, with `--port` because 8766 was in use. No two real chats and no clean Mac: that run is the human's. The human accepted the release on 2026-12-14. |
| A2 | A context pack on register answers the module quiz (9 of 10) inside the budget | Verified | Graded with answers from fresh chats that saw only the printed pack, 2026-12-14: `agentplane` 10/10 and `ui` 10/10 on `5f2d4859` (the `ui` `entry` answer names both entry files and says the pack does not tell which starts the app; 9/10 without it), `tests` 10/10 on `a5269c1c`. Coverage mode on `a5269c1c` passes all three. Run with `--quiz tests/fixtures/quiz/agentplane.toml`; there is no `.agentplane/quiz.toml`. |
| A3 | Submit-work requires a knowledge report, and packs include only active entries | Verified | Run on made-up boards on `f89bca7a`, 2026-12-14: a missing or empty knowledge report is refused and proposed candidates stay out of packs. On the real board the pack lists exactly the 8 active entries, no `needs_review` or superseded one. #73, #92, #94. |
| A4 | Scan and hybrid search work, and keyword search works when no embedding provider is installed | Verified | Run on made-up boards on `f89bca7a`, 2026-12-14: scan, index and keyword search pass with no embedding provider. #45, #64, #104 (keyword fallback without FTS5). **Decided by the human, 2026-12-13:** 1.0.0 ships with search as it is (hybrid recall@10 0.66, keyword 0.48 on this repository, see [testing.md](testing.md#retrieval-quality-adr-0006-section-6)); the 0.8 recall target moves to after 1.0.0. |
| A5 | Dispatch packets go to agents and subagents without starting a process | Verified | Run on made-up boards on `f89bca7a`, 2026-12-14: dispatch builds packets and starts no process. #75, #79, #87. |
| A6 | `validate_plan` enforces work specs when the plan sets `require_spec` | Verified | Run on made-up boards on `f89bca7a`, 2026-12-14: `require_spec` refuses a missing standards path. #52, #96. |
| A7 | The dogfood week has zero wrong-project actions and zero gate decisions recorded by an agent | Waived | Waived by the human, 2026-12-14: released without a recorded dogfood week. |
| A8 | The GitHub tag is `v1.0.0` and the published name is confirmed | Open | The name `agentplane` is confirmed; 1.0.0 is released from GitHub only (human, 2026-12-14). The tag follows the merge of this change. PyPI and npm hold the name for other projects ([competition.md](product/competition.md) §4). |

## Upgrade and uninstall

| Item | Status | Evidence |
|---|---|---|
| A board of the previous schema upgrades with a backup | Verified | A schema 7 board made by the code of `938a6370`, upgraded by `54d520db`, 2026-12-14 to schema 8: `doctor` named `agentplane upgrade` and left schema 7; agents, thread, message and event were kept; `backups/plane-before-upgrade.db` holds schema 7. |
| `uninstall` removes what `init` wrote | Verified | Walk (`54d520db`, 2026-12-14): `.mcp.json`, `AGENTS.md` and the files in `.claude/` were removed. An empty `.claude/` folder stays, and `.agentplane/` stays. |

## B. Tag phase (roadmap §2, P4)

| Item | Status | Evidence |
|---|---|---|
| `pyproject` version is `1.0.0` | Repo proves it | `pyproject.toml`, `uv.lock`, `agentplane.__version__` and the daemon say `1.0.0`; `tests/test_packaging.py` checks that they agree. |
| Tag `v1.0.0` is on the default branch | Open | The tag follows the merge of this change. |
| Published package name is confirmed | Verified | `agentplane`, released from GitHub only (human, 2026-12-14). Nothing is published to PyPI, so no rename is needed for 1.0.0. |
| P0: `init` leaves one detached daemon running, and `doctor` names the next command | Verified | Walk (`54d520db`, 2026-12-14): `init` started one daemon; `doctor` printed `ok: True`. On the older board `doctor` named the next command. |
| P0: five-minute journey is green on macOS | Verified | The suite with `tests/e2e/test_five_minute_journey.py` passed on macOS (`54d520db`, 2026-12-14), locally and on Python 3.11 in Full matrix run 49282183444. |

## C. Package and UI build (releasing standard §1)

| Item | Status | Evidence |
|---|---|---|
| Build backend is `hatchling`, with a `src/` layout and an `agentplane` console script | Repo proves it | `pyproject.toml`: `build-backend = "hatchling.build"`, `packages = ["src/agentplane"]`, `[project.scripts] agentplane`. |
| Runtime dependencies are empty | Repo proves it | `pyproject.toml`: `dependencies = []`. |
| `ui/` is built into `src/agentplane/web/` and packaged in the wheel | Verified | From a clean clone (`54d520db`, 2026-12-14): 104 UI tests passed, `pnpm build` matched the committed bundle, and `uv build` produced `agentplane-1.0.0` with `agentplane/web/index.html` and two assets. |
| `src/agentplane/web/` is committed and matches `ui/` | Repo proves it | `.gitignore` does not list it; the `check` job in `.github/workflows/ci.yml` rebuilds and fails on a difference. |

## D. Release verification (releasing standard §2)

| Item | Status | Evidence |
|---|---|---|
| CI builds `ui/`, builds the wheel, and checks that `index.html` and static assets are in the `.whl` | Verified | The `check` job passed on PR 280 (`54d520db`, 2026-12-14). A wheel built by hand from the same commit holds them, `py.typed`, the four role texts, the six skills and both licence files. |
| `ruff`, `mypy`, and `pytest` pass on the release commit | Verified | Locally on macOS (`54d520db`, 2026-12-14): ruff check and format clean, mypy clean, 1746 passed, 1 xpassed. |
| Coverage is at least 85% | Verified | 92% locally (`54d520db`, 2026-12-14). |
| Platform target is macOS only | Verified | Full matrix run 49282183444 (`54d520db`, 2026-12-14): macOS and Ubuntu on Python 3.11, 3.12 and 3.13 all passed. |

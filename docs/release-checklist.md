# 1.0.0 release checklist

Status: draft · Covers: [roadmap-v1.0.0.md](product/roadmap-v1.0.0.md) §2 (P4) and §4 (exit) · [releasing.md](standards/releasing.md) §1–§2

How to read the status column:

- **Unverified:** nothing in the repository shows the item has been run or met. This is the default.
- **Repo proves it:** a file or config in the repository shows the item is in place. It does not show a run passed.
- **Open:** the repository shows the item is not met yet.

Update the status and evidence when a check is run. Link the run, the CI job, or the PR that proves it.

## A. Exit criteria (roadmap §4)

| # | Criterion | Status | Evidence / related merged work |
|---|---|---|---|
| A1 | Two chats answer each other in under five minutes on a clean Mac, from the README only | Unverified | #53 (five-minute e2e test), #126 (README quick start). No clean-Mac run is recorded. |
| A2 | A context pack on register answers the module quiz (9 of 10) inside the budget | Unverified | #58, #61, #74, #122 (quiz scoring). No quiz run is recorded. |
| A3 | Submit-work requires a knowledge report, and packs include only active entries | Unverified | #73, #92, #94. |
| A4 | Scan and hybrid search work, and keyword search works when no embedding provider is installed | Unverified | #45, #64, #104 (keyword fallback without FTS5). **Decided by the human, 2026-12-13:** 1.0.0 ships with search as it is (hybrid recall@10 0.66, keyword 0.48 on this repository, see [testing.md](testing.md#retrieval-quality-adr-0006-section-6)); the 0.8 recall target moves to after 1.0.0. |
| A5 | Dispatch packets go to agents and subagents without starting a process | Unverified | #75, #79, #87. |
| A6 | `validate_plan` enforces work specs when the plan sets `require_spec` | Unverified | #52, #96. |
| A7 | The dogfood week has zero wrong-project actions and zero gate decisions recorded by an agent | Unverified | #95, #144. No dogfood record is in the repository. |
| A8 | The GitHub tag is `v1.0.0` and the published name is confirmed | Open | `git tag` lists no tags. `pyproject.toml` version is `0.0.1`. [competition.md](product/competition.md) §4 records that the name `agentplane` is already held on PyPI and npm. |

## B. Tag phase (roadmap §2, P4)

| Item | Status | Evidence |
|---|---|---|
| `pyproject` version is `1.0.0` | Open | `pyproject.toml` line 7 is `version = "0.0.1"`. |
| Tag `v1.0.0` is on the default branch | Open | No tags exist yet. |
| Published package name is confirmed | Open | Same conflict as A8. A rename would need its own ADR (roadmap §1). |
| P0: `init` leaves one detached daemon running, and `doctor` names the next command | Unverified | #60, #76, #78. |
| P0: five-minute journey is green on macOS | Unverified | #53, #133. |

## C. Package and UI build (releasing standard §1)

| Item | Status | Evidence |
|---|---|---|
| Build backend is `hatchling`, with a `src/` layout and an `agentplane` console script | Repo proves it | `pyproject.toml`: `build-backend = "hatchling.build"`, `packages = ["src/agentplane"]`, `[project.scripts] agentplane`. |
| Runtime dependencies are empty | Repo proves it | `pyproject.toml`: `dependencies = []`. |
| `ui/` is built into `src/agentplane/web/` and packaged in the wheel | Repo proves it | `ui/vite.config.ts` sets `outDir: "../src/agentplane/web"`. `pyproject.toml` lists `artifacts = ["src/agentplane/web/**"]`, and the sdist carries the built dashboard, so the wheel built from it does too (#159). No wheel build run is recorded. |
| `src/agentplane/web/` is gitignored | Repo proves it | `.gitignore` contains `src/agentplane/web/`. |

## D. Release verification (releasing standard §2)

| Item | Status | Evidence |
|---|---|---|
| CI builds `ui/`, builds the wheel, and checks that `index.html` and static assets are in the `.whl` | Repo proves it (the check covers `index.html` only, not static assets) | `.github/workflows/ci.yml` job `check`, steps "Typecheck, test, and build UI" and "Build wheel and check contents", which greps the wheel for `agentplane/web/index.html` (#33; single job per PR in #123; sdist fix in #159). The standard names this job "ui build, test, and wheel content", which does not match the CI job name. |
| `ruff`, `mypy`, and `pytest` pass on the release commit | Unverified | CI runs `ruff check .`, `ruff format --check .`, `mypy`, and `pytest --cov`. The standard names `ruff check src tests` and `mypy src`. Reconcile the two before tagging. |
| Coverage is at least 85% | Unverified | `pyproject.toml` sets `fail_under = 85`. No coverage run is recorded. |
| Platform target is macOS only | Unverified | The standard says "v0.1 platform target", and roadmap P0 is macOS. Update the standard's wording for 1.0.0. |

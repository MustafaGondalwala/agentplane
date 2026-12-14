# Testing strategy

Status: proposed (owner: ap-qa). Decisions K1–K13 are in the project kickoff and are binding. This document
turns them into a test pyramid, fixtures, gates and a verdict process.

## 1. Goals

- Every behaviour change ships with tests (K7). A PR without tests for changed behaviour is rejected.
- The layered architecture (K3) is tested as a rule, not only by review: dependencies point inward only.
- Coordination semantics are the product, so the ack-first, ETA, gate and thread rules get the most tests.
- Runs are deterministic and offline. No test touches the network, the real home directory, or another
  agent's state directory.
- Public repository hygiene: fixtures are synthetic. No personal paths, usernames, or data from other
  projects appear in tests or fixtures.

## 2. Test pyramid

| Layer | Scope | Where | Real I/O? | Typical share |
|---|---|---|---|---|
| Unit (domain) | Pure models and rules (`agentplane.domain`) | `tests/unit/domain/` | No | ~50% of tests |
| Integration (storage) | SQLite WAL, migrations, repositories | `tests/integration/storage/` | Temp SQLite file | ~15% |
| Integration (services) | Use cases: talk, tickets, workflow, monitor, knowledge, controller | `tests/integration/services/` | Temp SQLite file, injected clock | ~20% |
| Contract (API) | REST `/v1` and event stream against the schema snapshot | `tests/contract/api/` | In-process ASGI/WSGI client | ~5% |
| Contract (MCP) | Tool schemas and JSON-RPC envelopes for `/mcp` (HTTP only, ADR-0009) | `tests/contract/mcp/` | In-process | ~5% |
| CLI | Command parsing, exit codes, JSON output, direct-SQLite fallback (K4) | `tests/cli/` | Subprocess against temp state dir | ~3% |
| End-to-end smoke | "Two chats talk": two identities exchange ask → working → reply → close | `tests/e2e/` | Two processes, one state dir | 2–3 scenarios |
| Architecture | Import direction (K3), no `print` in library code (K7), no blind `except` | `tests/test_layers.py` | Static (AST) | a handful |

Rules of thumb:

- Test a rule at the lowest layer that can express it. Do not re-test domain rules through the API.
- Each public service method has at least one happy-path test and one test per documented error type (K7: errors
  are typed exceptions).
- The e2e layer stays small. Each scenario must be something a human would notice if it broke.

## The module quiz

A new chat should be able to answer the module quiz from its context pack (release check A2). This repository's
quiz is a test fixture, so pass it by name; `.agentplane/quiz.toml` is local to one machine and not tracked:

```sh
agentplane quiz --quiz tests/fixtures/quiz/agentplane.toml
```

## 3. Tooling

- Runner: `pytest` with `pytest-cov` (branch coverage on).
- Static checks: `ruff check` and `ruff format --check`; `mypy --strict src/`.
- Dev environment: `uv` venv in the repository (`uv sync --group dev`). Runtime stays stdlib-only (K2); test
  dependencies must not leak into `[project.dependencies]`.
- Hooks: `pre-commit` runs ruff on staged files and mypy strict on all of `src/` (`pass_filenames: false`). CI is the authority, not the hook.
- Ruff rules that enforce K7 at lint time: `E`, `F`, `I`, `B`, `UP`, `SIM`, `BLE` (blind except), `S110`
  (try/except/pass), `T20` (no `print`). Library code under `src/agentplane` has no per-file ignores for these.

## 4. Layout and naming

```
tests/                         # planned layout; PR #2 has only tests/test_smoke.py, the rest arrives with the first real test PR
  conftest.py                 # shared fixtures (see §5)
  unit/domain/                # mirrors src/agentplane/domain/
  integration/storage/        # migrations, repositories, WAL behaviour
  integration/services/       # mirrors src/agentplane/services/
  contract/api/              # REST /v1 + events
  contract/mcp/              # MCP tool schemas + JSON-RPC
  cli/
  e2e/
  architecture/
  fixtures/                   # synthetic JSON and SQL snapshots only
```

Naming:

- Files: `test_<module>.py`, mirroring the source module.
- Tests: `test_<unit>_<expected_behaviour>_when_<condition>`, for example
  `test_reply_closes_thread_when_asker_settles_with_done`. Name the behaviour, not the implementation.
- Parametrised cases use `ids=` with a short label, so failures read as sentences.
- No test depends on another test's order or on state left by it.

## 5. Fixtures

- `tmp_state_dir` (function scope): an empty directory used as `AGENT_PLANE_DIR`. Every test that touches
  storage uses it. Tests never write to the user's home or to the repository root.
- `plane` (function scope): an initialised plane (`init` applied) on `tmp_state_dir`, with a `clock` attached.
- `clock`: an injectable clock object with `now()` and `advance(minutes)`. No test calls `time.sleep` or reads the
  wall clock. ACK and ETA rules are tested by advancing the clock.
- `agents(plane)`: factory that registers identities with a role and tier, for example `ap-qa` (qa, lead) and a
  worker. Identities are synthetic (`ap-*` style IDs, no personal names).
- `json_fixture`: loads files from `tests/fixtures/`. Fixtures are hand-written, small, and reviewed like code.
- Schema snapshots: `tests/fixtures/schema/v<N>.sql`, one per released migration version, used by the migration
  tests in §6.

Forbidden in fixtures: real repository paths, usernames, session IDs or chat transcripts from any project.

## 6. Storage, concurrency and migration tests

WAL and concurrency:

- Two writer processes against one temp database, each performing N interleaved `ask`/`reply` operations. The test
  asserts no lost writes, no duplicate sequence numbers, and that every reply is attached to its thread.
- Busy handling: a writer holding a write lock longer than the busy timeout produces a typed error, not a hang or a
  silent retry loop. Tests run with a short timeout.
- Reader during write: a reader using a separate connection sees a consistent snapshot while a write transaction is
  open.
- Concurrency tests are marked `@pytest.mark.concurrency`. They run in CI on every PR, but they have a per-test
  timeout of 30 s.

Migrations:

- Upgrade path: for each released version `N`, load `schema/vN.sql`, apply all later migrations, and compare the
  result with the schema produced by a fresh `init`. The comparison is structural (tables, columns, indexes,
  triggers), not a text diff.
- Idempotency: running migrations twice leaves the schema and `schema_migrations` unchanged.
- Data survival: seed rows at version N, migrate, and assert every row is still present and readable.
- A migration PR must add a new `schema/v<N>.sql` snapshot. A migration without a snapshot fails the architecture
  check.
- Downgrades are not supported. The test asserts a clear error, not a partial rollback.

Fallback (K4): when the daemon is down, the CLI opens SQLite directly. A contract test runs the same service-level
scenario through the daemon client and through the direct path and asserts identical results.

## 7. Contract tests

REST `/v1` and events:

- A committed schema snapshot (`tests/fixtures/contract/api_v1.json`) lists routes, methods, request and response
  shapes, and error codes.
- Any change to the snapshot must come in the same PR as the code change, and the PR description must say whether
  the change is breaking. A breaking change without a version bump fails review.
- Every error response is checked against the typed-error table: status code, `code`, and `message` present.

MCP:

- Tool names, input schemas and output envelopes are snapshotted (`tests/fixtures/contract/mcp_tools.json`).
- JSON-RPC: malformed requests get a JSON-RPC error object, never a traceback.
- Ack-first rule: a `reply` without `status` or without `body` is rejected; `status="working"` without
  `eta_minutes` is rejected. These are tested at the MCP boundary and at the service boundary.

## 8. CLI tests

- Run through `subprocess` against `tmp_state_dir`, never against the user's real plane.
- Each command is checked for exit code, stdout as JSON where documented, and stderr for human-readable errors.
- The CLI never prints library-level debug output. Logging goes to stderr only when `--verbose` is set.
- The hook entrypoints (`sync --format hook`, Cursor and Antigravity hooks) must finish within their configured
  timeout on an empty plane (budget: 1 s on CI hardware). A test asserts the time bound with generous slack.

## 9. End-to-end smoke: "two chats talk"

One scenario, two identities, one state directory, two OS processes acting as chats:

1. Identity `ap-a` asks `ap-b` a question with an ETA deadline.
2. `ap-b` acknowledges with `status=working` and `eta_minutes`. The thread shows the ETA.
3. `ap-b` replies with `status=answered` and a body.
4. `ap-a` replies with `status=done` and a body (the asker's settling reply).
5. The thread ends `closed`, not `open`, and neither identity has an unread inbox item for it.

Assertions cover the ticket concern `tkt_9c8485d4b6`: step 4 must not reopen the thread. This scenario is the
regression test for that concern once the fix lands.

The e2e suite runs in CI on every PR (the `check` job, Linux, Python 3.11) and in the manual full matrix on Linux and
macOS. It must complete in under 60 seconds.

### 9.1 Five-minute journey (A5 / PRD success metric)

Automated in `tests/e2e/test_five_minute_journey.py`:

1. Fresh temp git repo and isolated user config (never the developer's board).
2. `agentplane init` (with `--yes` when A2 has landed; otherwise without).
3. Daemon up via the same composition root as `serve` (stand-in for A3 `serve --detach`).
4. Two chat identities register, ask, acknowledge with ETA, answer, and close.
5. Every step's CLI envelope asserts the project **name** (K14). Soft wall-clock budget: 300 s.

CI: the `check` job collects `tests/e2e/` under its `pytest --cov` run (Linux, Python 3.11); the `Full matrix` workflow (`full.yml`, manual) runs it on Ubuntu and macOS for Python 3.11, 3.12 and 3.13.

## 10. Architecture tests

- Import direction (K3): an AST test builds the import graph of `src/agentplane` and fails if any layer imports a
  layer it may not depend on. Allowed direction: `domain` ← `storage` ← `services` ← (`api`, `mcp`, `cli`,
  `scheduler`, `runtimes`, `web`). `web` contains no Python logic beyond serving static files.
- No `print` calls in `src/agentplane` (K7). Enforced by ruff `T20` and by a test that scans the AST.
- No blind or silent `except` (K7). Enforced by ruff `BLE` and `S110`, plus a test that catches `except:` with
  `pass`.
- Docstrings on public symbols (K7): a test lists public names without a docstring; the list must be empty.
- No `TODO` without an issue id (K7): a test greps `src/` and `tests/` for `TODO` and requires `TODO(#<number>)`.
- Dead code: `vulture` is run in CI with an allow-list file reviewed in the PR. Not a test gate on its own, but a
  failing run blocks merge until the allow-list is updated.

## 11. Coverage gate

- Measured on `src/agentplane`, excluding `src/agentplane/web`.
- Gate: line and branch coverage **≥ 85%**, enforced in CI through `fail_under = 85` in `pyproject.toml` (set by the
  bootstrap PR #2, and binding from that PR on).
- While `src/agentplane` has few statements the gate is trivially met. It starts to bind once feature code lands, so
  no feature PR may reach `main` below 85% on the lines it adds.
- Coverage may not drop on a PR. A PR that lowers total coverage below 85%, or that adds uncovered changed lines
  without a stated reason, gets `changes_requested`.
- Coverage is never met by excluding files. The only exclusion is `src/agentplane/web/*` (prebuilt UI output). It needs
  a review comment and an issue reference: issue #17 tracks it, together with the UI coverage gate for `ui/src`.

`ui/src` has its own gate in `ui/vitest.config.ts`, enforced in CI by `pnpm test:coverage`: statements and lines
≥ 55%, branches ≥ 68%, functions ≥ 46%. These are floors just under the first measurement, not targets.

## Retrieval quality (ADR-0006 section 6)

```bash
uv run agentplane --json search-eval tests/fixtures/repos/search_eval/queries.jsonl \
  tests/fixtures/repos/search_eval/repo --provider none
```

The command prints recall@10 for keyword search and, with vectors, for hybrid search. A question
counts when any expected file is among the first ten hits.

| Query set | Provider | Keyword recall@10 | Hybrid recall@10 |
|---|---|---|---|
| fixture, 50 questions, 54 chunks | `none` | 0.94 | not measured |
| fixture, 50 questions, 54 chunks | `ollama` (`nomic-embed-text`) | 0.94 | 0.98 |
| this repository at `f331c8e`, 50 questions, 2484 chunks | `none` | 0.48 | not measured |
| this repository at `f331c8e`, 50 questions, 2687 chunks, with chunks capped at 3000 characters (#189) | `ollama` (`nomic-embed-text`) | 0.48 | 0.66 |

`tests/services/test_search_eval.py` fails when keyword recall on the fixture drops below the
baseline. With 54 chunks, ten hits are a large share of the index, so this number guards against
regressions and says little about quality on a real repository. Vectors of the `stub` provider carry
no meaning, so its hybrid number only checks the plumbing.

A real hybrid measurement uses `--provider auto` with Ollama ready, one local model job at a time.
For a repository that must not be written, add `--state-dir` outside it. Query sets about a private
repository stay outside this one.

### Status of the 0.8 target

**Decided by the human, 2026-12-13:** 1.0.0 ships with search as it is (hybrid recall@10 0.66, keyword 0.48 on this
repository). The 0.8 target moves to after 1.0.0. The original target, as written below, is not deleted.

The target of ADR-0006 section 6 (recall@10 of at least 0.8) is **not met**: hybrid search on this
repository measures 0.66 with `nomic-embed-text`. A second run of the same snapshot during review of #189
gave keyword 0.50 and hybrid 0.64. The fixture passes the target, but says little for the reason above.
The origin repository named in the ADR is private and was not measured.

The questions about this repository are in `tests/fixtures/eval/agentplane_queries.jsonl`, written
before the first run. Measure a copy of the tree without that file (for example `git archive` of the
commit above, which predates it), so the questions are not in the index:

```bash
uv run agentplane --json search-eval tests/fixtures/eval/agentplane_queries.jsonl <snapshot> \
  --provider auto --state-dir <dir outside the snapshot>
```

To reach 0.8 (after 1.0.0), ranking has to improve. Candidates to try, none of them measured: the `search_query:` and
`search_document:` prefixes of `nomic-embed-text`, the path and symbol name in the embedded text, and at
most one hit per file among the ten.

Memory pressure above normal pauses indexing, and `search-eval` then reports nothing. On a busy 24 GB
Mac, run it when pressure is normal.

## 12. Flaky-test policy

- A flaky test is one that fails and passes on the same commit. It is a defect, not a fact of life.
- No automatic retries in CI. Retries hide the cause.
- When a flaky test is found, the PR author either fixes it in the same PR or moves it to quarantine.
- Quarantine: `@pytest.mark.quarantine(issue="#<number>", until="YYYY-MM-DD")`, registered in `pyproject.toml`.
  `tests/test_quarantine.py` fails on any entry without a `#<number>` issue, a valid `YYYY-MM-DD` date, or an
  expiry within 14 days. No test is quarantined today, so CI runs the full suite; when a test is quarantined,
  the main job excludes `-m "not quarantine"` and a separate non-blocking job runs `-m quarantine`.
- Quarantine lasts at most 14 days. After that the test is fixed or deleted.
- Any ap-qa verdict that relies on a quarantined test names the test and its issue.

- Every test has a time limit (`tests/conftest.py`): 120 seconds, or `AGENTPLANE_TEST_TIMEOUT` seconds. A test that runs longer fails with its name and a stack, so one blocked wait does not hang the whole run. To find a slow or stuck test, run the suite with `AGENTPLANE_TEST_TIMEOUT=2`; every test that takes longer than two seconds is then named. Waits in tests always carry a timeout (`proc.wait(timeout=...)`, `thread.join(timeout=...)`, `barrier.wait(timeout=...)`).

## 13. CI matrix and required checks for `main`

Every pull request and push to `main` runs one job, `check`, on Linux with Python 3.11: ruff, format check, mypy,
pytest with the coverage gate (including architecture, contract and e2e tests), the UI gates and the wheel contents.

The `Full matrix` workflow (`.github/workflows/full.yml`) runs the tests on Ubuntu and macOS for Python 3.11, 3.12 and
3.13. It is started by hand (Actions tab or `gh workflow run full.yml`) and must be green before a release tag. Run
tests on a Mac locally before asking for review.

## 14. QA verdict process

For every PR that touches `src/`, `tests/`, `docs/` or CI, ap-qa posts a `submit_qa` verdict on the task with:

1. Lint, types and tests run locally in the uv venv on the PR head. Output summarised, failures quoted.
2. Coverage delta against `main`.
3. Contract snapshot and migration snapshot diffs, with breaking-change status.
4. Findings with `file:line` references. Each finding is either blocking (must fix) or a note.
5. Verdict: `pass`, `changes_requested`, or `fail`.

Tickets:

- ap-qa is the only agent that files tickets. Other agents raise concerns; ap-qa accepts or declines them with
  evidence.
- A verified defect is filed with severity (`blocker`, `major`, `minor`, `trivial`), evidence and acceptance
  criteria. Acceptance criteria always include a regression test.
- ap-qa verifies a fix by re-running the failing test and the affected suite on the fix commit, then records a
  verdict. It does not close a ticket on the owner's word.

## 15. Open questions for the human and ap-architect

1. Resolved: macOS is in the CI matrix (confirmed by ap-architect; in PR #2).
2. Open: confirm that `vulture` runs as a report, not a gate.
3. Open: confirm that the 14-day quarantine limit is acceptable.
4. Open: task `task_31bd4552c7` still lists `ap-architect` as `qa_agent`. KICKOFF says `ap-qa` files and verifies
   tickets, so the master must reassign it. Raised with the master.

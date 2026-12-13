# ADR-0001: index of the kickoff decisions

Status: accepted (decisions K1–K16 were made by the human and the master; this index records them) · Owner: ap-architect · Plan: task_8d54f75715

The kickoff brief (`.agentplane/KICKOFF.md`, not in git) lists sixteen decisions. Each one is listed here with its status and a pointer to the document that carries its detail. Where a decision needed its own record, because it has real alternatives, it has a separate ADR.

| # | Decision | Status | Detail |
|---|---|---|---|
| K1 | Import name `agentplane`, CLI `agentplane`, src layout, Python ≥ 3.11, CI on 3.11, 3.12 and 3.13 | in force (bootstrap PR #2) | `pyproject.toml`, `docs/standards/python-style.md` |
| K2 | Runtime is Python standard library only; dev tools via `uv` | in force | `pyproject.toml` (empty `dependencies`) |
| K3 | Layered architecture, inward dependencies, enforced by a test | in force | `docs/architecture.md` §3 |
| K4 | One user-level daemon (`agentplane serve`); scheduler; deterministic controller; MCP over HTTP; stdio shim; direct-SQLite fallback | in force; the stdio shim part was removed 2026-12-13 by [ADR-0009](0009-mcp-http-only.md) | `docs/architecture.md` §4 |
| K5 | Multi-project from day one: registry in user config, one database per repo, API scoped by project id | in force | `docs/architecture.md` §5, `docs/design/api.md` |
| K6 | UI source in `ui/`, built into the package; end users never need Node | in force (revised by the frontend ADR) | `docs/adr/frontend-stack.md` |
| K7 | Quality bar: typed APIs, no `print` in library code, typed errors, no silent `except`, tests with every change, coverage ≥ 85% | in force | `docs/standards/python-style.md`, `docs/standards/errors-and-logging.md`, `docs/testing.md` |
| K8 | Git workflow: protected `main`, one branch per change, Conventional Commits, PR per change, humans or the master merge | in force (amended by K15, K16) | `docs/standards/git-workflow.md` |
| K9 | Migration is a copy: never modify the origin repository; record the source snapshot | in force | `docs/migration.md` |
| K10 | License Apache-2.0; public repository | in force | `LICENSE` |
| K11 | One git worktree per agent under `.worktrees/`; never switch branches in the shared folder | in force | `docs/standards/git-workflow.md` |
| K12 | Commit attribution: each agent uses the `Co-Authored-By` line of its own session | amended by [ADR-0010](0010-no-agent-names-in-prs.md): no co-author line is required, and PRs and commits name no agent or model | `docs/standards/git-workflow.md` |
| K13 | CLI fallback when the `plane` MCP server is not loaded; bind, do not re-register | in force | `docs/design/cli.md` (bind) |
| K14 | Target project always explicit; never a silent default | in force | [ADR-0003](0003-project-resolution.md) |
| K15 | Every PR opens as a draft; only QA marks it ready | in force | `docs/standards/git-workflow.md` |
| K16 | The master merges after QA PASS on the current head SHA, covering the full diff | in force | `docs/standards/git-workflow.md`, `docs/testing.md` section 14 |

## Decisions with their own ADR

- [ADR-0002](0002-browser-authentication.md): how the dashboard authenticates without putting the bearer token in the browser.
- [ADR-0003](0003-project-resolution.md): project resolution order and refusal on mismatch (K14).
- [ADR-0004](0004-agent-status-vocabulary.md): one vocabulary for agent status (declared versus observed).
- [ADR-0009](0009-mcp-http-only.md): the stdio MCP shim is removed; MCP is HTTP only (amends K4).
- [Frontend stack](frontend-stack.md): Preact, TypeScript, Vite, pnpm, built into the wheel (K6). Filename kept unnumbered on purpose.

## Changing a decision

A decision marked in force changes only by a new ADR that names the decision it replaces. The human approves the change. The master records it in KICKOFF.

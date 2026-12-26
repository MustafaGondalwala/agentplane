# ADR-0003: project resolution and refusal on mismatch

Status: proposed (owner: ap-architect). The human decides through the PR at Gate 1 for this task. · Date: 2026-12-07 · Plan: task_8d54f75715

Related: K5 (one database per project), K14 (the target project is always explicit), M6 and F3 (identity and tool-name clash), F26 (CLI), F28 and F29 (MCP and tool names).

## Context

On 7 December two agents registered on the demon project's board through a same-named MCP server, and a master CLI call without the environment variable hit the wrong board. Both happened because a missing project fell back to a default. K14 forbids that. This ADR says how every interface finds the project, and what it does when it cannot.

## Decision

### 1. One resolver

A single function, `cli/project.py: resolve_project`, is the only place a project is chosen. Every interface calls it: CLI commands, the MCP session, the stdio shim (removed by ADR-0009), hook entry points and the daemon's per-project routes. No other code reads the project path from the environment.

### 2. Resolution order

The resolver returns a project and a **source**. It tries these in order and stops at the first that yields a project:

1. **Explicit flag** `--project <path-or-id>`. It takes a registry id or a path to a repository.
2. **Environment** `AGENT_PLANE_DIR`, which points at a project's `.agentplane` directory. It is kept for compatibility with every existing hook (migration item 4).
3. **Working directory.** Walk up from the current directory until a directory contains `.agentplane/`. A linked git worktree stands for its main checkout: when the main checkout has `.agentplane/`, it wins over the worktree's own copy of the tracked files, unless the registry names the worktree's directory.

If none yields a project, the command **fails with an error** (exit code 66, see `docs/design/cli.md`). It never falls back to another project, and it never guesses from the user's home directory.

*(Amended 2026-12-26: a project found by walking up is refused, with exit code 66 and nothing written, when `agentplane init` set up its board and the user config in use does not list it. A temporary `HOME` moves the user config but not the walk-up, so a trial run inside a repository reached the real board. A board that `init` never set up, and a project named with `--project` or `AGENT_PLANE_DIR`, resolve as before.)*

### 3. Mismatch is refused

If two sources resolve to different projects (for example `--project A` while `AGENT_PLANE_DIR` points at project B), the command **fails with exit code 65** and names both. It does not pick one.

### 4. Every output names the project

Every response, banner and dashboard page shows the project name and the source. For example:

```
project: demon-pipeline (source: env AGENT_PLANE_DIR)
```

Environment-selected projects are therefore visible in every output (K14d). A reader can see which board they are on.

### 5. MCP sessions are bound to one project

- The HTTP MCP endpoint is per project: `/mcp/{project_id}`. K4 names the endpoint `/mcp`; this ADR refines it to the per-project form that K14(b) asks for ("per-project MCP URL or an explicit project id"). **Amending K4 needs the master's and the human's agreement.** Until then the bare `/mcp` path answers only with an error that names the per-project form. A tool call that names a different project is refused.
- *(Amended by [ADR-0009](0009-mcp-http-only.md), 2026-12-13: the stdio shim was removed. The original text said: the stdio shim is started as `agentplane mcp --project <path>` and refuses to start without a resolvable project.)*
- Each tool response includes the project name (K14c). A session that lists agents from another project is a bug covered by the contract tests.

### 6. Hooks carry the project

`agentplane init` writes hook commands with the absolute project path (`--project <path>`). A hook that runs without a resolvable project prints an error to stderr and exits non-zero. It never writes into another board.

### 7. Identity is checked against the project

The agent identity (`AGENT_PLANE_AGENT_ID`, or the session binding) must be registered in the resolved project. An unknown identity in a project is an error, not a new registration. Registration happens only through `agentplane agent register`, which names the project.

### 8. What the database does not do

The database file path is never computed from a default. A path is always derived from a resolved project. This keeps the fallback path (direct SQLite when the daemon is down) on the same rules as the daemon.

## Consequences

Positive:

- The wrong-board incident cannot happen silently: a missing or conflicting project is an error with a visible source.
- One resolver means one set of rules to test (`docs/testing.md`: CLI and contract tests).
- The dashboard and the CLI show the same project name, so a human can check where a command went.

Negative or accepted:

- Every command needs a project: a user outside a repository must pass `--project`. This is intended.
- Hook configuration must be rewritten when a repository moves. `agentplane init --repair` does that.

## Alternatives rejected

- **Default project from the last used one:** silent state; the 7 December failure mode.
- **Project from the MCP server name alone:** two servers with the same tool names can still clash (F29), so the server name is not enough.
- **Resolve from the hook's working directory only:** hooks run in unpredictable directories (IDE workspaces), so this would guess.

## Tests that prove it

- Resolver unit tests for each source and for every mismatch pair.
- CLI tests: exit 66 with no project; exit 65 on mismatch; the banner names the source.
- MCP contract test: a tool call with a foreign project id is refused.
- Hook test: a hook without a project exits non-zero and writes nothing.

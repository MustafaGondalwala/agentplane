# ADR-0009: MCP is HTTP only; the stdio shim is removed

Status: accepted (owner decision) · Date: 2026-12-13 · Related: K4, ADR-0003 §5 · Replaces: the stdio shim part of K4 ([ADR-0001](0001-kickoff-decisions.md)) and the stdio bullet of [ADR-0003](0003-project-resolution.md) §5 · Owner: ap-architect

## Context

K4 gave MCP two transports: HTTP on the daemon, and a stdio shim (`agentplane mcp --project <id>`) for clients without HTTP MCP, which fell back to the database when the daemon was down. `init` wrote both servers into `.mcp.json`. Two paths meant two places to keep in step (auth, project binding, identity, tool results) and a second way for a chat to bypass the daemon.

## Decision

The repository owner decided on 2026-12-13 that all agentplane MCP goes through the HTTP API.

- `agentplane init` writes only the `agentplane` HTTP entry. On re-run it removes the `agentplane-stdio` entry, only when it is the one agentplane wrote (command `agentplane`, args starting with `mcp`), and shows the removal in the diff. Other servers are untouched. `uninstall` removes a leftover entry by the same rule.
- `mcp/stdio.py`, its tests and the `agentplane mcp` command are removed. An old config that still runs `agentplane mcp` gets exit status 2 and a message on stderr: use HTTP, re-run `agentplane init`.
- `agentplane mcp-headers` stays (HTTP auth needs it). With the daemon down it exits 1 and names `agentplane serve --detach`; `doctor` already does the same.
- The CLI's direct-database fallback is not part of this decision and is unchanged.

K4 and ADR-0003 are not rewritten: each keeps its original wording and carries a pointer to this ADR. `.agentplane/KICKOFF.md` is not in git; the master records the K4 change there.

## Consequences

- MCP needs the daemon. A chat that starts while it is down sees a failed connection; the next step is `agentplane serve --detach`.
- One MCP code path (`mcp/http.py`), one auth path.
- `docs/migration.md` keeps its provenance row for `serve_stdio`, marked removed.

## Tests that prove it

`tests/cli/test_cli_main.py` (fresh init, re-init, user-owned stdio server, uninstall, old command, `mcp-headers` with the daemon down) and `tests/cli/test_compose_serve.py::test_mcp_over_http_with_the_mcp_headers_token` (real temporary daemon, `tools/list` and `tools/call`).

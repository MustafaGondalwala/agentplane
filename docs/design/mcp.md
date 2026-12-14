# MCP design: tools, transports and binding

Status: proposed (owner: ap-architect) · Decisions: K4 (MCP over HTTP; the stdio shim was removed by [ADR-0009](../adr/0009-mcp-http-only.md)), K14 (project binding), [ADR-0003](../adr/0003-project-resolution.md) · Feature rows: F15, F28, F29

## 1. Transports

| Transport | Endpoint | Used by |
|---|---|---|
| HTTP | `POST /mcp/{project}` on the daemon, JSON-RPC 2.0 | Every MCP client. The only transport (ADR-0009) |

There is no stdio transport. MCP needs the daemon: when it is down, start it with `agentplane serve --detach`. `agentplane mcp` (the old stdio command) exits with status 2 and tells the user to use HTTP and re-run `agentplane init`. The CLI's direct-database fallback is unchanged.
`agentplane init --yes` writes the Claude Code HTTP entry as `http://127.0.0.1:<port>/mcp/<project-id>` only. The value is not a filesystem path. Re-running `init` removes the old `agentplane-stdio` entry, but only when it is the one agentplane wrote (command `agentplane`, args starting with `mcp`); other servers are never touched.

**No token in the repository.** `.mcp.json` is a file that gets committed, so the HTTP entry carries `"headersHelper": "agentplane mcp-headers"` and no `headers` (ticket `tkt_bbdf248c0b`). Claude Code runs the helper on each connection, after the user has trusted the folder. The helper reads the user config and prints `{"Authorization": "Bearer <token>"}`.

The URL in `.mcp.json` comes from the repository, so the helper must not trust it. It prints the token only when `CLAUDE_CODE_MCP_SERVER_URL` is `http`, its host is `127.0.0.1` and its port is the daemon's port from the user config. In every other case it prints nothing on stdout, names the reason on stderr and exits non-zero.

`init` replaces a static `Authorization` header that an earlier version wrote. Because that token may already be in git history, `init` then tells the user to run `agentplane serve --rotate`.

Both transports refuse requests that do not name a resolvable project (ADR-0003 §5). The bare `/mcp` path is answered with an error that names the per-project form; K4's wording is refined by ADR-0003 and needs the master's and human's agreement to amend K4.


## 2. Tool catalogue (v0.1)

Tool names carry the product prefix `plane_` (F29). The origin's `demon_plane_*` names are not used.

The table is the design. The actions implemented today are: `plane_ask` `ask`, `reply`, `list`, `close`; `plane_ticket` `list`, `raise_concern`; `plane_task` `list`, `board`, `submit_plan`, `create_goal`, `list_goals` (`create_goal` records the calling agent as creator; `owner` is who the goal is for and defaults to `human`); `plane_bus` `sync`, `publish`; `plane_master` `status`; `plane_knowledge` `propose`; `plane_health`, `plane_context` and `plane_search` take no action. Any other action returns an error.

| Tool | Purpose | Origin tool |
|---|---|---|
| `plane_ask` | Ask, reply, wait, inbox, status, close, extend | `demon_plane_ask` |
| `plane_ticket` | Concerns, tickets, transitions | `demon_plane_ticket` |
| `plane_task` | Goals, tasks, plans, work, reviews, QA verdicts, gates | `demon_plane_task` |
| `plane_bus` | Publish, poll, ack, recent, sync, stats | `demon_plane_bus` |
| `plane_master` | Intake, scope check, tick, controller status. Dispatch is v0.2 (F13) | `demon_plane_master` |
| `plane_health` | Project health. Same `controller.status` object as `GET /v1/projects/{p}/health`, including that route's `listener_health` and `background_jobs` ports | — |
| `plane_knowledge` | Publish and propose entries. `propose` keeps the bus event and saves a knowledge candidate (source `mcp`). Required: `title`, `summary`, `evidence` (paths that look like repository files, such as `src/x.py:10-12`); `kind` is optional, default `gotcha`. The result field `candidate` is `saved`, `known` (already recorded) or `not_saved`, which is an error (F22) | `demon_plane_knowledge` |
| `plane_search` | Search the repository index: `query` (required), `module`, `limit` (1 to 50, default 10). Result: `query`, `hits` (`path`, `start_line`, `end_line`, `symbol`, `module`, `score`, `source`; no file text), `indexed`, `provider`, and a `note` when there is no index or no hit. Keyword search needs no model; a query is embedded only by a loopback model that made the stored vectors, so an `openai-compatible` index is searched by keyword here ([ADR-0006](../adr/0006-semantic-repo-index.md)) | — |
| `plane_context` | Context pack for one `module`, `role` or `task` inside a token `budget` ([ADR-0005](../adr/0005-context-and-knowledge-store.md)) | — |

Deferred: `plane_improve` (F18), knowledge sweeps that depend on the origin's contract files, and all origin tools in F30–F39 (feature inventory section 2).

Every tool accepts the same identity rules (§4) and returns the same envelope (§3).

`plane_task` `submit_plan` takes `task_id`, `summary`, `steps`, `inputs`, `outputs`, `test_plan`, `files_to_touch`, `risks`, `no_code_changes` and `require_spec`. The author is the calling agent. The flags must be JSON booleans. The checks are those of `POST …/tasks/{id}/actions/submit-plan` (`docs/design/api.md` §10).

## 3. Result envelope

Each tool result is JSON text with:

```json
{
  "project": { "id": "...", "name": "...", "source": "..." },
  "result": { },
  "_plane_delta": { "agent_id": "...", "unread_count": 0, "events": [ ], "actionable_tasks": [ ], "pending_gates": [ ] }
}
```

- `project` is in every result. A reader sees which board answered (K14c).
- `_plane_delta` carries the sync banner information for the calling agent (F15). It is attached to tool results, so a chat learns about new work on its next tool call. It is omitted on errors that carry no identity.
- Errors use the same codes as the API (`docs/design/api.md` §3) inside `error`.

## 4. Identity and project binding

- **Identity** comes from the session binding, or from `AGENT_PLANE_AGENT_ID` when the session is not bound. The identity must be registered in the resolved project (ADR-0003 §7). `human` is refused on every MCP call (`forbidden`). An `agent_id` argument that differs from the `X-AgentPlane-Agent` header is refused. HTTP header names are case-insensitive, so `x-agentplane-agent` works too.
- **Reserved events.** `plane_bus` `publish` and `agentplane bus publish` refuse the `gate` and `system` channels and `gate.*` and `task.*` kinds. Only the plane emits them.
- **Binding.** One MCP session is bound to one project for its lifetime. A tool call that names a different project id gets `project_mismatch` and is not executed.
- **No silent fallback.** An unbound session with no identity gets `unauthorized`, not a default agent. The F3 env fallback is kept only as an explicit, reported source.

## 5. Ack-first rules at the tool boundary

These are enforced in the tool layer and tested there (`docs/testing.md` section 7):

- A `plane_ask` reply without `status` or without `body` is rejected.
- `status="working"` without `eta_minutes` is rejected.
- A settling reply (`answered`, `done`, `declined`) closes the thread (ticket `tkt_9c8485d4b6`).

## 6. Schemas and snapshots

- Each input schema declares the tool's actions as an `enum` and every argument it reads; `agent_id` is declared on every tool. A test compares the schemas with the dispatcher.
- Tool names, input schemas and output envelopes are snapshotted in `tests/fixtures/contract/mcp_tools.json`.
- A change to a snapshot is reviewed like an API change (`docs/design/api.md` §6): additive changes are allowed; a removed or renamed field is breaking and needs a version note.
- JSON-RPC errors are JSON-RPC error objects. A traceback never goes to stdout.
- A JSON-RPC notification (a request with a `method` and no `id`, such as `notifications/initialized`) gets HTTP `202` with an empty body (`Content-Length: 0`), not a JSON-RPC answer. A request with an `id`, even `id: null`, always gets a JSON-RPC response.

## 7. Server metadata

- Server name: `agentplane`. Version: taken from the package version.
- The server name is per project in the client configuration (for example `agentplane-<project>`), so two projects never share a tool name (F29).

## 8. Tests

- Contract tests for every tool's schema and envelope.
- Project binding: foreign project id refused; unbound session refused; env fallback reported.
- Ack-first rules: rejected without status, body or ETA.
- Old `agentplane mcp` command: exit 2, nothing on stdout, a message on stderr naming HTTP, `agentplane init` and `agentplane serve --detach`.
- `agentplane mcp-headers` with the daemon down: exit 1 and `next: agentplane serve --detach`.
- A real temporary daemon answers `tools/list` and `tools/call` with the header `mcp-headers` prints.

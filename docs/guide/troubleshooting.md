# Troubleshooting

Start with `agentplane doctor` in the repository. Each failed check names a next command. A
`listeners down` failure only means that some registered agent has no listener running right now.
Finished agents, and agents with no open work that were not seen for 7 days, are only counted.

## Stop or restart the daemon

To restart the background daemon and open a new dashboard link, run in a terminal:

```sh
agentplane dashboard
```

`agentplane serve --detach --restart` still restarts and prints the link. Both stop nothing without a
terminal. There is no stop command. To stop it, signal the daemon:

```sh
kill "$(head -n 1 ~/.config/agentplane/daemon.pid)"
agentplane serve --detach
```

The second line starts it again; it prints a link only in a terminal. While a daemon is running, `serve --detach` only reports
`daemon already running`, even with another `--port`. For `--rotate`, see [Change the token](#change-the-token).

A daemon started in the foreground has no pid file; stop it with `Ctrl-C`.

## Symptoms

| Symptom | Cause and fix |
|---|---|
| `daemon did not stay up` | Read `~/.config/agentplane/daemon.log` |
| `port 8766 is in use by another process` | Stop that process, or [use another port](init.md#using-another-port) |
| `error [project_required]` (exit 66) | Run inside the repository or pass `--project <id-or-path>` |
| `error [project_mismatch]` (exit 65) | `--project` and `AGENT_PLANE_DIR` name different projects. Unset the variable or fix the flag |
| `agent identity required` | Pass `--as <agent-id>` or set `AGENT_PLANE_AGENT_ID` |
| `working reply requires eta_minutes` | Add `--eta <minutes>` |
| `knowledge report required` | Send the report: see [Tasks and gates](tasks-and-gates.md) or [Tickets](tickets.md) |
| `acting as 'human' needs an interactive terminal` | Run the command yourself in a terminal; agents use their own id |
| `listen` returns at once, again and again | Run `agentplane --as <id> sync --advance` first |
| MCP call fails with `agent identity is required` or `is not registered` | Register the agent and pass `agent_id` in the arguments |
| Dashboard answers `not found` at `/` | The install has no built dashboard. [Reinstall](install.md) with `--reinstall` |
| `Invalid or expired link` or `Expired or missing pairing code` | The link was used or is older than 10 minutes, or it has no code. [Get a new one](dashboard.md#pair-a-browser) |
| `missing or invalid CSRF token` | Reload the page. If it stays, pair again |
| `cannot read project <id>`, or `readable: false` in `agentplane project list` | agentplane may not open that project folder, or a folder link in it loops. The other projects keep working. Give your user access or fix the link, then run `agentplane doctor`. If you no longer use the project, run `agentplane project remove <id>` |
| `paused because the computer is low on memory` after `agentplane index` or `init --index` | Keyword search already works. Free some memory, then run the command the message ends with. |

## The daemon is down

Most commands then work directly on the project database, so chats can still talk. The dashboard, the
HTTP MCP server and timed follow-ups need the daemon. Add `--no-fallback` to make a command fail (exit
67) instead.

## Change the token

With the daemon running:

```sh
agentplane serve --rotate          # changes the token and exits; add --port if yours differs
```

The running daemon drops the old token and every dashboard session on its next request. There is no
need to run `init` again: `.mcp.json` does not hold the token. Restart your chats so that they read the
new one. To pair a browser again, [get a new link](dashboard.md#pair-a-browser).

`cannot read ... config.toml: access is blocked`: the app sandboxes its terminal. See
[Apps that sandbox their terminal](sandboxed-apps.md).

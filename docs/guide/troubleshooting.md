# Troubleshooting

Start with `agentplane doctor` in the repository. Each failed check names a next command. A
`listeners down` failure only means that some registered agent has no listener running right now.

## Stop or restart the daemon

There is no stop command, and `Ctrl-C` and `kill` do not currently stop the daemon. Use:

```sh
kill -9 "$(head -n 1 ~/.config/agentplane/daemon.pid)"
agentplane serve --detach 3</dev/null
```

The second line starts it again. While a daemon is running, `serve --detach` only reports
`daemon already running`, even with `--rotate` or another `--port`.

A daemon started in the foreground has no pid file; stop it with `kill -9` and its process id.

## Symptoms

| Symptom | Cause and fix |
|---|---|
| `OSError: [Errno 9] Bad file descriptor` from `init` or `serve --detach` | Add `3</dev/null` to the command |
| `daemon did not stay up` | Read `~/.config/agentplane/daemon.log` |
| `port 8766 is in use by another process` | Stop that process, or [use another port](init.md#using-another-port) |
| `error [project_required]` (exit 66) | Run inside the repository or pass `--project <id-or-path>` |
| `error [project_mismatch]` (exit 65) | `--project` and `AGENT_PLANE_DIR` name different projects. Unset the variable or fix the flag |
| `agent identity required` | Pass `--as <agent-id>` or set `AGENT_PLANE_AGENT_ID` |
| `working reply requires eta_minutes` | Add `--eta <minutes>` |
| `knowledge report required` | Send `knowledge` with the request, as in [Tickets](tickets.md) |
| `listen` returns at once, again and again | Run `agentplane --as <id> sync --advance` first |
| MCP call fails with `agent identity is required` or `is not registered` | Register the agent and pass `agent_id` in the arguments |
| Dashboard answers `not found` at `/` | The UI was not built. [Build and reinstall](install.md) |
| `Expired or invalid pairing link` | The link was used or is older than 10 minutes. Restart the daemon and take the new link from the log |
| `missing or invalid CSRF token` | Reload the page. If it stays, pair again |

## The daemon is down

Most commands then work directly on the project database, so chats can still talk. The dashboard, the
HTTP MCP server and timed follow-ups need the daemon. Add `--no-fallback` to make a command fail (exit
67) instead.

## Change the token

[Stop the daemon](#stop-or-restart-the-daemon), then:

```sh
agentplane serve --detach --rotate 3</dev/null
agentplane init --no-autostart 3</dev/null     # rewrites .mcp.json; repeat in every project
```

Then restart your chats.

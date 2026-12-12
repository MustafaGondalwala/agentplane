# Set up a project

agentplane has one local daemon per machine and one database per project, in
`<repo>/.agentplane/plane.db`.

## Initialise

Run this in the repository:

```sh
cd path/to/your/repo
agentplane init --no-autostart 3</dev/null
```

- `3</dev/null` works around a bug: without it, starting the background daemon fails with
  `OSError: [Errno 9] Bad file descriptor`.
- `--no-autostart` skips the login item that would start the daemon after a reboot. Leave it off for
  now: the login item starts the daemon the same way and can hit the same bug.
- `--yes` writes the Claude Code files without asking. **Without `--no-autostart`, `--yes` also installs
  the login item.**

`init` does the following:

1. Creates `.agentplane/` and registers the project in `~/.config/agentplane/config.toml`. The id comes
   from the directory name.
2. Creates the daemon's bearer token in that file, if there is none.
3. If it finds Claude Code, shows a diff and asks before it writes:
   - `.mcp.json`: the `agentplane` (HTTP) and `agentplane-stdio` MCP servers
   - `.claude/settings.json`: hooks that run `agentplane hook claude <Event>`
   - `AGENTS.md`: a short block between `<!-- agentplane:start -->` and `<!-- agentplane:end -->`
4. Starts the daemon on `127.0.0.1:8766`.

In a script or any other non-interactive shell, client files are written only with `--yes`.

## Keep the token out of git

`.mcp.json` contains the daemon token in clear text, and `.agentplane/` holds the database and backups of
your client files. `init` adds no ignore rules, so do it yourself before you commit:

```sh
printf '.mcp.json\n.agentplane/\n' >> .gitignore
```

If `.mcp.json` is already tracked, an ignore rule does nothing. Do not commit the token.

## Check it

```sh
agentplane doctor
agentplane whoami
agentplane project list
```

Every command finds its project from `--project <id-or-path>`, then the `AGENT_PLANE_DIR` variable,
then the nearest parent directory that has `.agentplane/`. There is no default project.

## Using another port

Port 8766 is the default. To use another one, put it in the config file **before** `init`:

```toml
# ~/.config/agentplane/config.toml
[daemon]
port = 9000
```

`serve` does not read that setting: always pass `--port 9000` to `agentplane serve`, or it moves the
daemon back to 8766 and records that in the file.

## Remove it

```sh
agentplane uninstall          # removes the client file entries and the login item; keeps the data
agentplane uninstall --purge  # also deletes .agentplane/ and the registry entry
```

`uninstall` does not stop the daemon.

**`uninstall` removes the machine-wide login item**, `~/Library/LaunchAgents/com.agentplane.daemon.plist`,
whichever project you run it in. `--project` and `--config` do not limit that. If another project or
another install relies on it, run `agentplane init --autostart` there again.

## Try it without touching your setup

`init`, `serve` and `uninstall` write under your home directory. To experiment, give them a temporary one,
in a shell you close afterwards:

```sh
export HOME="$(mktemp -d)"
```

`--config` alone is not enough: the login item path still comes from `HOME`. A temporary `HOME` does not
separate the port, so [choose another one](#using-another-port) if your real daemon is running. Installed
commands stay on your `PATH`.

Next: [run two chats](two-chats.md).

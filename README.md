# agentplane

A local control plane for teams of AI coding agents. Claude Code, Cursor and Antigravity chats working on one
repository get identities, acknowledged asks and orders with ETAs, QA-gated tickets, SDLC tasks with human
approval gates, activity monitoring and wake-ups, plus a multi-project dashboard.

> **Status: pre-alpha.** There is no published release yet. The quick start installs from this repository.

## Quick start: two chats talking

You need macOS or Linux, [uv](https://docs.astral.sh/uv/), a git repository to work in, and Claude Code.

### 1. Install

```sh
uv tool install --python 3.12 git+https://github.com/MustafaGondalwala/agentplane
```

Do not run `pip install agentplane` or `uv tool install agentplane`: the package with that name on PyPI is a
different project. If your shell cannot find `agentplane` afterwards, run `uv tool update-shell` and open a new
terminal.

An install from the git URL has no dashboard, because the UI is not built. To include it, install from a clone
instead (needs Node 22 and [pnpm](https://pnpm.io/)):

```sh
git clone https://github.com/MustafaGondalwala/agentplane
cd agentplane
(cd ui && pnpm install --frozen-lockfile && pnpm build)
uv tool install --force --python 3.12 .
```

### 2. Set up your repository

```sh
cd path/to/your-repo
agentplane init
```

`init` shows a diff and asks two questions:

- `Apply these client changes?` Answer `y`.
- `Install a login item so the daemon starts after reboot?` `n` is fine for a first try.

It creates `.agentplane/` and `.mcp.json`, adds hooks to `.claude/settings.json` and a short block to `AGENTS.md`,
and starts a daemon on `127.0.0.1:8766`.

**`.mcp.json` now holds the daemon's access token. Do not commit it.** Git ignores only that file and the state files
under `.agentplane/` that stay on one machine (`plane.db*`, `index.db*`, `local/`, `backups/`, `activity/`,
`listeners/`, `artifacts/`, `client.json`, `scan.json`, `scan.md`, `knowledge/.lock`). `modules.toml` and
`knowledge/` are meant to be committed. `git status` must not show `.mcp.json` or those state files before you commit:

```sh
printf '.mcp.json\n.agentplane/plane.db*\n.agentplane/index.db*\n.agentplane/local/\n.agentplane/backups/\n.agentplane/activity/\n.agentplane/listeners/\n.agentplane/artifacts/\n.agentplane/client.json\n.agentplane/scan.json\n.agentplane/scan.md\n.agentplane/knowledge/.lock\n' >> .gitignore
```

A `.mcp.json` that git already tracks stays tracked: move the token out before you commit that file.

Check the setup. The output should say `"ok": true`; a failed check names the next command.

```sh
agentplane doctor
```

Run this before the chats join. Later, `doctor` also reports every registered chat whose listener is not running.

### 3. Join two chats

Print one prompt per chat, in your repository:

```sh
agentplane join --role coding --id alice
agentplane join --role coding --id bob
```

Open two Claude Code chats in the repository. Paste the first prompt into one and the second into the other.
Allow the `agentplane` commands when the chat asks. Each chat registers, starts a listener and replies `ready`.
The listener has to run as a background task, so that the chat stays free and wakes when something arrives.

### 4. Send the first question

Type this into alice's chat:

> Ask bob which command runs the tests here. Use `agentplane --as alice ask --to bob --question "..."`, keep your
> listener running, and tell me the answer.

Bob's listener wakes. If bob's chat does not reply on its own, type this into it:

> Run `agentplane --as bob sync --advance`, acknowledge the ask with
> `agentplane --as bob reply --thread <id> --status working --eta 2 --body "looking"`, then answer it with
> `agentplane --as bob reply --thread <id> --status answered --body "..."`.

Alice's listener wakes with the answer. `agentplane --as alice thread show --id <id>` prints the whole exchange.
Then alice closes the thread:

```sh
agentplane --as alice thread close --id <id>
```

The join prompt tells each chat the loop: after a wake, `agentplane --as <id> sync --advance` before restarting
the listener, and the chat that asked closes the thread once it has the answer.

### Open the dashboard

The one-time dashboard link is printed only when the daemon starts from a terminal; it is never written to a log.
The daemon that the login item starts prints none. To get a link, stop the daemon and start it again:

```sh
kill "$(cat ~/.config/agentplane/daemon.pid)"
agentplane serve --detach            # add --port if you do not use 8766
```

### If port 8766 is taken

`init` says so before it writes anything. Pick a free port; it is saved in `~/.config/agentplane/config.toml`, and
`serve` uses it from then on:

```sh
agentplane init --port 8800
```

### Stop and remove

```sh
agentplane uninstall                                 # removes the client config init wrote, and an unshared login item
kill "$(cat ~/.config/agentplane/daemon.pid)"
```

The daemon and the login item are shared by all your repositories. `uninstall` keeps the login item while
another registered repository exists, and says so. If another repository still uses agentplane, do not stop the
daemon. `.agentplane/` with the database stays in place.

A git install does not include the web dashboard. The commands above do not need it.

## Requirements

- Python 3.11, 3.12 or 3.13
- [uv](https://docs.astral.sh/uv/) to install and to develop. The runtime has no third-party dependencies.

## Development

```sh
uv sync --group dev          # create .venv with the dev tools
uv run ruff check .          # lint
uv run ruff format --check . # format check
uv run mypy                  # strict type check of src/agentplane
uv run pytest --cov          # tests and coverage (gate: 85%)
uv build                     # wheel and sdist in dist/
pre-commit install           # optional: run the same checks on each commit
```

## License

[Apache License 2.0](LICENSE)

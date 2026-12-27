# agentplane

A local control plane for teams of AI coding agents. Claude Code, Cursor and Antigravity chats working on one
repository get identities, acknowledged asks and orders with ETAs, QA-gated tickets, SDLC tasks with human
approval gates, activity monitoring and wake-ups, plus a multi-project dashboard.

> **Status: 1.0.0.** macOS is the supported platform. Install from this repository, as below.

## Quick start: two chats talking

You need macOS or Linux, [uv](https://docs.astral.sh/uv/), a git repository to work in, and Claude Code.

### 1. Install

```sh
uv tool install --python 3.12 git+https://github.com/MustafaGondalwala/agentplane
```

Do not run `pip install agentplane` or `uv tool install agentplane`: the package with that name on PyPI is a
different project. If your shell cannot find `agentplane` afterwards, run `uv tool update-shell` and open a new
terminal.

The install includes the dashboard; you do not need Node.

### 2. Set up your repository

```sh
cd path/to/your-repo
agentplane init
```

`init` shows a diff and asks two questions:

- `Set up agentplane here: ...?` Answer `y`. A no writes nothing and starts nothing.
- `Install a login item so the daemon starts after reboot?` `n` is fine for a first try.

It creates `.agentplane/` and `.mcp.json`, adds hooks to `.claude/settings.json` and a short block to `AGENTS.md`,
and starts a daemon on `127.0.0.1:8766`.

`.mcp.json` does not hold the daemon's access token: Claude Code gets it by running `agentplane mcp-headers`, so
`agentplane` must be on the `PATH` of the program that runs the chat. MCP is HTTP only and needs the daemon (`agentplane serve --detach`). The file does name your daemon port and
project id. If your team does not share those, ignore it:

```sh
echo .mcp.json >> .gitignore
```

`init` also writes `.agentplane/.gitignore`, which keeps the database and the other files that stay on one machine
out of git. The rest of `.agentplane/` is meant to be committed.

Check the setup. When every check passes, the output says `ok: True`; `agentplane doctor --json` prints `"ok": true`. A failed check names the next command.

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

To have the chats build something for you, start one chat with `agentplane join --role master` and the others with
`agentplane join --role coding --id <name>`, then tell the master your goal. It plans and checks, the workers write
the code, and you approve the plan and the result in the dashboard.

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

The git install above includes the [web dashboard](docs/guide/dashboard.md); the steps on this page do not need it.

The one-time dashboard link is printed only when the daemon starts from a terminal; it is never written to a log.
The daemon that the login item starts prints none. To get a link and open the dashboard, run this from a terminal:

```sh
agentplane dashboard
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

### Update

Stop the daemon first. There is no stop command: kill the process whose pid is in `~/.config/agentplane/daemon.pid`.
The daemon is shared by all your repositories, so they all wait until you start it again.

```sh
kill "$(head -n 1 ~/.config/agentplane/daemon.pid)"
```

Reinstall the new version from git. `--python 3.12` makes uv use a Python this version supports (3.11 to 3.13);
without it, uv may pick a newer one:

```sh
uv tool install --reinstall --python 3.12 git+https://github.com/MustafaGondalwala/agentplane
```

If you work from a clone, pull it and install from the clone itself, not from GitHub. The URL form above would
install from GitHub instead. Run these inside the clone:

```sh
git pull
```

```sh
uv tool install --reinstall --python 3.12 .
```

Then run `agentplane upgrade` in each project. When the database is from an older version, `upgrade` first copies
it to `backups/plane-before-upgrade.db` inside `.agentplane/`, so you can go back to that copy if the new version
has a problem.

Start the daemon again:

```sh
agentplane serve --detach
```

A chat that was listening may need `agentplane listen` started again after the restart.

## Requirements

- Python 3.11, 3.12 or 3.13
- [uv](https://docs.astral.sh/uv/) to install and to develop. The runtime has no third-party dependencies.

## Development

```sh
uv sync --group dev          # create .venv with the dev tools
uv run ruff check .          # lint
uv run ruff format --check . # format check
uv run mypy                  # strict type check of src/agentplane
uv run pytest tests/<file>   # only the tests of the files you changed
uv build                     # wheel and sdist in dist/
pre-commit install           # optional: run the same checks on each commit
```

Do not run the whole suite on your machine. GitHub runs it with coverage (`pytest --cov`, gate: 85%) on every pull
request, and that check is the full run.

## License

[Apache License 2.0](LICENSE)

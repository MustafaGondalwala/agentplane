# Set up a project

agentplane has one local daemon per machine and one database per project, in
`<repo>/.agentplane/plane.db`.

## Initialise

Run this in the repository:

```sh
cd path/to/your/repo
agentplane init --no-autostart
```

`init` in a linked work folder, a subfolder of one, or a path that names one writes nothing. When the main checkout already has a board, it says the project is set up already and that agentplane commands work from this folder as they are. When the main checkout has no board, it prints `agentplane init` with the quoted main checkout path. A path with a space is quoted, and that command works when typed as printed.

- `--no-autostart` skips the login item that would start the daemon after a reboot.
- `--yes` writes the Claude Code files without asking. **At a terminal, `--yes` also installs the login
  item unless `--no-autostart` is given.** A script or an agent has no terminal and installs none; run
  `agentplane init --autostart` in a terminal to add it.
- A `--config` that is not your own config installs no login item unless `--autostart` is given. The
  printed next command is `agentplane --config` with the quoted path, then `init --autostart`.

`init` first scans the repository and shows what it would change, then asks once. A no, end of input, or a
run without a terminal and without `--yes` writes nothing, starts no daemon and exits 1, naming the command
to run instead. After a yes it does the following:

1. Creates `.agentplane/` and registers the project in `~/.config/agentplane/config.toml`. The id comes
   from the directory name.
2. Creates the daemon's bearer token in that file, if there is none.
3. If it finds Claude Code, writes the changes it showed:
   - `.mcp.json`: the `agentplane` MCP server (HTTP only). An old `agentplane-stdio` entry that agentplane wrote is removed; other servers are left alone
   - `.claude/settings.json`: hooks that run `agentplane hook claude <Event>`
   - `AGENTS.md`: a short block between `<!-- agentplane:start -->` and `<!-- agentplane:end -->`

   The preview shows `***` for every value `init` does not write itself, so a token of another MCP server
   is not printed. The files are written with your values unchanged.
4. Saves the scan (at most 20,000 files; a file over 1 MiB is listed by size and not read). A folder that
   holds code is proposed whatever its size. If the project has no `.agentplane/modules.toml`, the same
   answer writes the proposed map there. **`init --yes` now also writes `modules.toml`**:
   it is your consent to the map that was printed. An existing `modules.toml` is never overwritten. A scan
   that fails or finds nothing does not fail `init`. `--no-scan` skips this step. A folder or file whose name
   holds a control or format character is left out of the map, with a warning that shows the name escaped. So is a
   folder whose name starts with `next:` or `#`, which would read as an order or a header in a context pack.
5. Starts the daemon on `127.0.0.1:8766`.

6. Asks which files decide who may do what (see [Protected files](#protected-files)).

`init` ends with the files to commit and the `agentplane join` commands for the lead, a worker and a tester. The one-time dashboard link
comes last, and only on a terminal. With a daemon already running there is no new link; `init` prints the two
steps that restart it. The login item is one per user account, so it is also left alone when `HOME` is not your home folder, or when it already starts agentplane with another existing config file (unless you pass `--autostart` on purpose). If that config file no longer exists, the dead login item is replaced. A daemon started
with `agentplane serve` in the foreground, on the configured port, counts as running.

`init` and `uninstall` change only a block in `AGENTS.md` that is exactly what `init` wrote. A marker line
that belongs to no such block, or a block you edited, leaves the file unchanged; the warning names the lines.

In a script or any other non-interactive shell, `init` needs `--yes`. `agentplane scan --accept` writes
`modules.toml` from the proposal when there is none. Only a person at an interactive terminal can run it;
a chat is told to ask the human.

Without a module map, a new chat's context pack carries a short project overview from the scan (what it
is, languages, main folders, how to run and test) and the active knowledge entries, newest first. Entries
of scope `general` reach every chat. When something is missing, the pack names the command that fixes it.

## Protected files

A change to a protected file is big work, never small. agentplane does not yet act on this:
nothing is blocked today.

Every project protects these:

- agent and team rules: `AGENTS.md`, `CLAUDE.md`, `.claude/`, `.cursor/rules`, and the settings and
  scripts in `.agentplane/` (not its knowledge or artifacts)
- CI and release: `.github/`, `.circleci/`, `.gitlab-ci.yml`, `Jenkinsfile`, deploy folders and
  release or deploy scripts
- secrets and keys: `.env*`, `*.pem`, `*.key`, `id_*`, `secrets*`, `credentials*`
- stored data: `migrations/`, files with `migration` in the name, `schema.*`, `*.sql`
- infrastructure: `terraform/`, `*.tf`, `k8s/`, `helm/`, `docker-compose*`, `Dockerfile*`, `*.dockerfile`
- dependencies and build: lock files (`*.lock`, `go.sum`), package manifests, `requirements*.txt`, `Makefile`
- `.gitignore`
- login and permission code: `auth`, `permission` or `security` anywhere in the path

Test files are left out of the `migration`, `auth`, `permission` and `security` matches. The name
match is wide on purpose (`auth` also matches `author`).

Each project adds its own list. At a terminal, `init` shows the files whose names suggest they decide
rights. Type `y` to take that list, type paths or globs with commas, or press Enter for none. With
`--yes` or without a terminal nothing is stored. Only the human can change the list, later too:

```sh
agentplane settings set protected.paths 'src/app/roles.py,src/app/flow/**'
agentplane settings show
```

## Keep local state out of git

The daemon token is not written into the repository. `.mcp.json` names `agentplane mcp-headers` as its
`headersHelper`, and Claude Code runs that command to get the token from your user config. So `agentplane`
must be on the `PATH` of the program that runs the chat. MCP needs the daemon: if the chat cannot connect, run `agentplane serve --detach` (`agentplane doctor` says the same).

`.mcp.json` still names your daemon port and project id. Ignore it if your team does not share those:

```sh
echo .mcp.json >> .gitignore
git status
```

An older build wrote the token into `.mcp.json` in clear text. If yours has a token in it, run `init`
again. If that file was ever committed, also [change the token](troubleshooting.md#change-the-token).

`init` writes `.agentplane/.gitignore`, which keeps the machine-local files (database, index, client
file backups, listeners and scan output) out of git. Do not ignore the whole `.agentplane/` folder: that
`.gitignore` and files such as `modules.toml` and `knowledge/` are meant to be committed so that your team
shares them ([ADR-0005](../adr/0005-context-and-knowledge-store.md)).

`init` also ignores `knowledge/candidates.jsonl`, because it can hold text copied from messages. Running `init` again on an older project adds that line. If git already tracks the file, `init` prints the one command for you to run, `git rm --cached .agentplane/knowledge/candidates.jsonl`. `init` never changes git itself.

## Check it

```sh
agentplane doctor
agentplane whoami
agentplane project list
```

Every command finds its project from `--project <id-or-path>`, then the `AGENT_PLANE_DIR` variable,
then the nearest parent directory that has `.agentplane/`. There is no default project. In a git worktree,
the main checkout's project is used, unless the worktree is registered as a project of its own.

## Using another port

Port 8766 is the default. To use another one, put it in the config file **before** `init`:

```toml
# ~/.config/agentplane/config.toml
[daemon]
port = 9000
```

`agentplane serve` reads that setting too. `agentplane init --port 9000` writes it for you, and so does
`agentplane serve --port 9000`: the port you pass stays saved for later runs, it does not apply to one run
only. Client files written before the change still name the old port; run `agentplane init --yes` in each
repository to update them.

## Remove it

```sh
agentplane uninstall          # removes the client file entries; keeps the data
agentplane uninstall --purge  # also deletes the database and index, and removes the project from the registry
```

`uninstall` does not stop the daemon.

`--purge` deletes the database and index files, `client.json`, the scan output, and the `backups`,
`activity`, `artifacts` and `listeners` folders in `.agentplane/`. It keeps `.agentplane/.gitignore`,
`knowledge/`, `modules.toml` and any other file, so the folder stays while one of them is left. It does not
touch your repository's other files.

There is one login item per user account, shared by all projects. `uninstall` removes it only when it
starts the daemon with your current config and no other registered project needs it. Otherwise it keeps
it and says why.

## Try it without touching your setup

`init`, `serve` and `uninstall` write under your home directory. To experiment, give them a temporary one,
in a shell you close afterwards:

```sh
export HOME="$(mktemp -d)"
```

`--config` alone does not give you a separate login item path, because that path still comes from `HOME`.
With a real `HOME`, `--yes` and answering `y` leave an existing login item alone when it starts agentplane
with another existing config file; only `agentplane init --autostart` replaces it on purpose (a dead login
item whose config file no longer exists is replaced). A temporary `HOME` does not
separate the port, so [choose another one](#using-another-port) if your real daemon is running. Installed
commands stay on your `PATH`.

Next: [run two chats](two-chats.md).

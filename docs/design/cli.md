# CLI design

Status: proposed (owner: ap-architect) · Decisions: [ADR-0003](../adr/0003-project-resolution.md) (project), [ADR-0004](../adr/0004-agent-status-vocabulary.md) (status) · Feature rows: F26, F16, F25

## 1. Principles

- **Every command names its project.** The project is resolved by ADR-0003 and printed in the output. No command runs without one (exit 66).
- **Ack-first messages.** `ask`, `reply` and `ticket` follow the ack rules in `docs/testing.md` section 7.
- **Stable output.** `--json` prints one JSON object per command with a `project` field. Human output starts with a banner line naming the project and its source.
- **One binary.** `agentplane` is the only entry point. Hook entry points are subcommands, so hook configuration needs no second script.

## 2. Global options

| Option | Meaning |
|---|---|
| `--project <path-or-id>` | Explicit project (ADR-0003 step 1). A name that is not a registered id and is not an existing path is refused, and nothing is created |
| `--as <agent-id>` | Acting identity; default is the session binding or `AGENT_PLANE_AGENT_ID`. `human` is accepted only at an interactive terminal |
| `--json` | JSON output on stdout; errors as JSON on stderr |
| `-v`, `--verbose` | Log to stderr at INFO; never prints library debug output |

## 3. Command tree

This table is the design. The parser does not yet implement all of it: `task gate-decide` is missing (see below), and `master` has no dispatch (v0.2). `checkpoint`, `resume`, `context`, `knowledge needs-review|sweep-evidence|restore|queue|keep|merge|drop|retire|undo|log` and `hook` exist and are not listed below. agentplane also writes a checkpoint itself after `task submit-work`, `submit-review` and `submit-qa`, and on a session-end hook when the agent has work open. `handover --task ID` prints what the records and git say about one task and writes nothing.

| Command | Purpose | Feature |
|---|---|---|
| `agentplane init [--port <n>] [--yes] [--no-scan] [--autostart\|--no-autostart] [--index] [--lessons <file>]` | `--port` saves the daemon port in the user config; other repositories need `init` again after a change. A port held by another process is refused before anything is written. Create `.agentplane/` with a `.gitignore` for what is local to one machine: databases, client-config backups, activity, listeners, artifacts, scan output (ADR-0005; `uninstall` keeps it because it keeps the database) and the bearer token. Before anything is written, show the module map and, when Claude Code is detected, a diff, then ask once. Only `--yes` or an interactive yes sets up: a no, end of input, or no terminal writes nothing, starts no daemon, exits 1 and names `agentplane init --yes --no-autostart` (plain `--yes` when the login item is already wanted; `doctor` suggests the same). The closing lines name a tester chat (`join --role qa`). Ctrl-C stops `init` with a short message and exit 130; what it had already written stays, and running it again finishes. At a terminal, `--yes` / `--autostart` also installs a login item (launchd) or systemd user unit so `serve --detach` runs after reboot; `uninstall` removes it. `init` in a linked work folder writes nothing: if the main checkout already has a board, it says the project is set up already; otherwise it prints `agentplane init` with the quoted main checkout. A `--config` other than the user's own installs no login item unless `--autostart` is given, and the printed next command carries `--config` and the quoted path. Its closing join lines carry it too, and one line says that the board is listed only in that file: every command needs it, hooks and MCP entries do not carry it and stop with exit 66, and `agentplane init <repo>` sets up a board that chats can use. The line says to stop this board's daemon first, with its `kill <pid>`, because that daemon holds the port. Without a terminal, or with a `HOME` that is not the user's home folder, no unit is installed and launchd and systemd are not called. A unit agentplane did not write is neither unloaded nor changed. Then `init` builds the word index for `agentplane search` itself, with no model and no network, unless `--no-scan` was given; `--index` also builds search by meaning with a local provider; a failed build never fails `init`. Last, an interactive run without `--yes` offers to import the lessons of an earlier tool from `<repo>/knowledge/entries.jsonl` or `--lessons <file>`. Every lesson must make a valid entry whose evidence is a file of the repository holding the cited lines; a stored line hash must still match, and a lesson without one gets the hash of the lines as they read now. Refused lessons are listed with the reason. Lessons are written only after a typed yes, never for `--yes`; a later run skips the ids already there | F25, M6, lane A |
| `agentplane serve` | Run the daemon: `/v1`, event stream, `/mcp/{project}`, dashboard, scheduler. `--detach` starts one background daemon (pidfile and log under the config directory) and returns. `--rotate` changes the bearer token and drops sessions (ADR-0002). The one-time dashboard link is printed only when the daemon starts from a terminal; `--detach` on a running daemon says how to get a new one: `agentplane dashboard`, from a terminal, stops that daemon and starts a new one. `--detach --restart` still does the restart and prints the link. Without a terminal, or when the listener on the port does not name the recorded pid in its health answer, it stops nothing. `--restart` needs `--detach` and excludes `--rotate`. `--port` defaults to `[daemon] port` in the user config, else 8766; a busy port is refused with both ways out | F17, M9 |
| `agentplane dashboard` | From a terminal: same restart guard as `serve --detach --restart`, print the new one-time link, and open it in the browser. `--port` and `--config` as for `serve`. Without a terminal it stops nothing and says to run it in a terminal. If no browser opens, the printed link remains and the command says so | F17, M9 |
| `agentplane doctor` | Check daemon, port, token mode, client MCP + `AGENTS.md`, hook commands, autostart unit (when enabled), listeners, and schema. The listener check names agents seen in the last 7 days or holding open work; older ones without open work and finished ones are one count in the same line, not a failure. Each failure names the next command: `serve --detach`, `init --yes`, `init --autostart`, `upgrade`, or `listen --as <id>`. The `projects` check fails while any registered project cannot be read, and names it; when it is this project, the checks that open its files are left out | new |
| `agentplane upgrade` | Apply database migrations for the installed version, after a person types `yes` at a terminal; no other command changes the version of an existing database. A read of a database older than this version prints one line that names `agentplane upgrade`. An unknown project name, or a folder with no database, is refused and nothing is created | F1 |
| `agentplane uninstall` | Remove only the MCP server keys, Claude hook commands, `AGENTS.md` block, and login/user autostart unit that `init` wrote. The unit is one per user account: it stays while it starts the daemon with another config or another registered project exists. Keeps the database unless `--purge`, which deletes only the files agentplane generated in `<repo>/.agentplane` (knowledge and other files stay). A symlinked or out-of-repo state directory is refused | new |
| `agentplane project list \| add \| remove` | Manage the user-level registry (K5). A project's id comes from the registry entry for its path, never from the directory name alone; a second directory of the same name gets a suffixed id, and `--id` cannot repoint another repository's id. `list` marks each project `readable` `true` or `false`, and a project that cannot be read does not stop the others. `add` refuses a folder this user may not look into. The CLI uses the daemon only for a registered path | M12 |
| `agentplane whoami` | Show the resolved project, source and identity | F26 |
| `agentplane quiz [--module <m>] [--quiz <path>] [--budget 4000] [--print \\| --answers <json>]` | Score the context pack against 10 questions per module; exit 1 unless every module scores 9 within budget. `--print` shows pack and questions without the key; `--answers` grades them | B |
| `agentplane join --role <role> [--module <m>] [--id <agent>]` | Print one paste prompt for a new chat: a common head (register, the listen loop with `sync --advance`, the message commands, how to pass on a lesson) and the text of the role from `agentplane/roles`: `master` (plan and check, never edit files), `worker` (own worktree, plan, Gate 1, build, `submit-work`), `qa` (test in its own checkout, `submit-qa` naming the commit), `research` (sources first, one page for the human). Any other role gets the worker text. Default agent id is `<role>-1`. Text mode prints only the prompt | A4, M8 |
| `agentplane skill list \| show <name>` | `list` prints one line per team skill (name and when to use it); `show` prints that skill's SKILL.md. Reads the files from the installed package; copies nothing into the project. `show` still works when no project is found. When a project is found, each successful `show` is counted and `list` prints that count. An unknown name fails and lists the valid names. `join` shows the same skills to every role | team skills |
| `agentplane context [--module \| --role \| --task] [--budget n] [--section <name>]` | Print the context pack. `--section` prints one section whole, such as one the pack listed as omitted (the pack prints the command with its selector); without a selector it uses the agent's role | lane B |
| `agentplane bind --agent <id>` | Bind this chat or session to an identity. The only step needed when the MCP server is not loaded (K13) | F3, K13 |
| `agentplane agent register \| list \| grant \| heartbeat \| finish \| reopen \| remove` | Identities and roles. `grant <id> --tier <tier>` is human only. `remove --id <id>` or `--old` is for a master or the human and takes only agents not seen for 7 days with no open work and no listener up (a master or a quarantined agent: human only); history stays. `agentplane status` hides those agents; `status --all` lists them | F30, ADR-0004 |
| `agentplane sync` | Unread events, actionable tasks, pending gates, inbox. | F15, F25 |
| `agentplane listen` | Block until a wake for the agent arrives, then exit (see §5) | F16 |
| `agentplane ask` | Ask or order another agent. Sender and recipient must be registered ids, `human`, or the master address | F4 |
| `agentplane reply` | Reply in a thread: `--thread` (or `--id`), `--status` and `--body` required; `working` needs `--eta` in minutes (`5` or `5m`) | F4 |
| `agentplane thread show \| list \| close \| extend` | Thread lifecycle; `extend` is master or human only after the 20-round stop | F4 |
| `agentplane git` | Show each work tree with its agents: changed files, new files and commits only on this machine, or why that is unknown. Read only; it starts no filter or file watcher of the project. The same reading runs at hand-in, reassignment, a passing code review and when a chat ends, and tells the master once per change what is at risk | F6 |
| `agentplane status` | Declared status (`idle`, `busy`, `blocked`) and observed activity | F6, ADR-0004 |
| `agentplane ticket list \| show \| concerns \| raise-concern \| accept-concern \| decline-concern \| report \| triage \| assign \| start \| eta \| fixed \| verify \| close \| reject \| duplicate \| promote` | QA-gated tickets. `report` and `accept-concern` are open to agents with role `qa`, masters, the `qa_agent` and the human | F7, F8 |
| `agentplane goal create \| list` | Goals that tasks join with `task create --goal`. `create` takes `--title`, `--description`, `--priority`, `--accept` (repeatable) and `--parent`; `list` takes `--status` and shows task progress | F9 |
| `agentplane task create \| list \| show \| assign \| submit-plan \| submit-work \| submit-review \| submit-qa \| master-approve \| merge \| gate-decide \| pending-gates \| board` | SDLC tasks and gates. `gate-decide` is human only; `master-approve --id` lets the master approve a small plan or result when every check passes; `merge --id` merges the approved head when every merge check passes, or prints every refusal | F9, F10, F11 |
| `agentplane task create --title <t> --for-you <text> [--description <text>]` | `--for-you` is what the human reads and is required: at most three sentences and 400 characters on what the task gives them, why it matters and how they will know it works, with no file names or ids. `--description` is for the agent; the dashboard folds it. `ticket promote` takes `--for-you` too | D10 |
| `agentplane work materialize \| ready \| assign \| packet \| block \| close` | Work items from an approved plan, their owner and one-step dispatch packets. `assign` only proposes until `--owner` is given. `close` takes the knowledge report as `--knowledge-json`. Nothing is launched (N1) | lanes F, G |
| `agentplane task link-pr \| pr-verdict` | Link pull requests to a task and record the QA agent's verdict per head commit. A linked task passes Gate 2 only when every PR that is not closed is out of draft, has no failing CI and has a PASS on its current head. A pass from `submit-qa --head` is applied to that head when it is linked later; otherwise `link-pr` reports the missing verdict and tells the tester. When `gh` is installed, `link-pr` reads CI status with it, and a pass from `submit-qa` or `pr-verdict` for a head the PR no longer has on GitHub is refused | M13 |
| `agentplane task attach --id <task> (--file <path> \| --link <url> --title <text> [--snapshot <path>])` | Put a file or a link in the task's folder, shown on the task page: md, txt, png, jpg, pdf, csv or json, at most 5 MB. A text holding a common kind of key is refused; pictures are not scanned | D5 |
| `agentplane bus publish \| poll \| recent \| stats` | Event bus for diagnostics | F2 |
| `agentplane settings show \| set` | Project and user settings | F26 |
| `agentplane master intake \| scope-check \| tick \| controller` | Master intake, scope check and the deterministic controller. Dispatch of workers is v0.2 | F13, F19 |
| `agentplane mcp` | Removed (ADR-0009). Exits 2 with a message: MCP is HTTP only, re-run `agentplane init`, start the daemon with `agentplane serve --detach` | F28 |
| `agentplane mcp-headers` | Print the daemon `Authorization` header for Claude Code, only when `CLAUDE_CODE_MCP_SERVER_URL` is this machine's daemon. Exits 1 with `next: agentplane serve --detach` when the daemon is not running | K4 |
| `agentplane self-test` | Isolated smoke run on a temporary database | F26 |
| `agentplane scan [path] [--accept]` | Structural scan into `.agentplane/scan.json`, `scan.md`, and `modules.proposed.toml` (stdlib; no daemon). `--accept` (interactive terminal only) also writes `modules.toml` from the proposal when there is none; `init` does the same after the human's yes | M7, lane D |
| `agentplane index [path]` | Build or refresh `.agentplane/index.db` from a scan (rebuildable; not committed to git). `--provider auto\|none\|ollama\|openai-compatible\|stub` (default `auto`: `ollama` when it answers on `127.0.0.1:11434` and has `nomic-embed-text`, else `none`; `stub` is for tests); `--force` re-embeds; a local model runs one job per user (`local-ml.lock` beside the user config) and pauses under memory pressure, and then says why, that keyword search works and the command that finishes; a long run says on stderr how far it is; the daemon refreshes an existing index every five minutes when files changed; remote OpenAI-compatible hosts need `--allow-remote`, setting `index.allow_remote=true`, or `[index] allow_remote = true` in `<repo>/.agentplane/config.toml` (N6) | ADR-0006, lane D |
| `agentplane search <query> [path]` | Hybrid search over `index.db`: BM25 keyword rank (any word) and cosine rank merged by reciprocal rank fusion. `--module <name>` boosts that module, `--limit` caps the hits. Text output shows each hit with its location and a barred snippet read from inside the repository (`--json` keeps the JSON shape, with `indexed` and `provider` added); with no index it says so and creates no `index.db`. Keywords only when the index has no vectors, no model is ready or the model lock is busy. An `openai-compatible` index needs `--openai-base-url` here too | ADR-0006, lane D |
| `agentplane search-eval <queries.jsonl> [path]` | Recall@10 of keyword and hybrid search on a query set of `{"q", "expect": [paths]}` lines. `--provider auto\|none\|stub`, `--state-dir` to keep `index.db` elsewhere; a folder that is not a repository root is indexed from a temporary copy. Baseline in [testing.md](../testing.md) | ADR-0006, lane D |

`sync`, `task board`, `agent list` and `thread show` print short text, the `next:` lines first: one line per
item, open tasks only on the board, and the agents that work or listen. `--json` prints everything.

**Merge.** `task merge --id` is for the human at a terminal or a registered master. The master may run it only when the permission is approve and merge. It refuses, in plain sentences, a moved head, a draft, a pull request that does not target main, an unknown pull request target, a missing ready mark, a missing test pass, failing CI, a task that is not done, an empty `merge.check`, a held lock, a trial-merge conflict, a failed combined check, and a main that moved during the check. A failed check names the last lines of its output. A refused push prints `main refused the push. Merge pull request N on the host at HEAD, then run this command again.` and does not record the pull request as merged. `merge.check` is human-only, runs with no shell, and stops at 45 minutes, including the check's child processes. Without git or a pull request the merge stays with the human. The command uses the project root, not the folder it was typed in. An older Gate 2 approval with no stored head is refused: merge the pull request on the host, then run this command again so it is recorded. If the work is already in main, by a merge commit or because a trial merge would change nothing, the command only records it. A host merge is recorded from the pull request state only when the host says the base is main. When the pull request target cannot be read, the refusal says to merge on the host and run again. The master may not merge big work or its own work; the human at a terminal may. A second run after success says the pull request is merged already. A moved head or a trial-merge conflict puts the done task back with its worker and orders a fix. After the approved head is in main, `merge.check` runs on main with no shell and the same time limit. If that check fails, a worker is ordered to open a revert pull request, the human is told in one sentence, and `master.permission` switches off. Main is never rewritten.

**Human-only rules.** `task gate-decide` is not in the CLI yet: `--as` is self-declared, so the CLI cannot prove that the human is deciding. Gates are decided on the dashboard. Every command accepts the `human` identity only at an interactive terminal; this is a guard against accidents, not authentication. `task submit-qa` records a `qa_test` verdict and `submit-review` a `code_review` verdict. `submit-qa` needs the task's QA agent (or the `qa_agent` setting), and a `fail` is also accepted while the task waits at Gate 2: the gate closes with the reason and the task goes back to its worker; `submit-review` needs the task's reviewer when it has one. `submit-review` and `submit-qa` take `--head`, the commit looked at; `master-approve` needs both. A passing `submit-review` may propose one lesson with `--lesson` and `--at` (a proposal, kept later by the master); `submit-qa` has no such option. Both need a registered agent, or the human. The ticket service decides who may do each `ticket` step, and `ticket verify` takes `--passed` or `--failed`.

**`next:` lines.** `task create`, `assign`, `submit-plan`, `submit-work`, `submit-review`, `submit-qa`, `ask`, `reply`, `sync` and `listen` end with `next:` lines: who acts, and the exact command. They are worked out from the current task or thread state, so a late wake does not name a finished step. Only the CLI prints them; MCP tools do not. With `--json` they are in `result.next` (`listen`: appended to the message).

**Evidence on hand-in.** `task submit-work --tests` takes one value per item of the approved test plan, in order: the command and what it showed. The values are stored as the lines of `test_summary` (REST callers send that string). A missing, empty or `<...>` line is refused and the item is named. The count is checked, not that a command ran. `handover --task` prints the lines, and the review and QA `next:` lines ask to rerun two.

**Finishing an agent.** `agent finish --id <agent>` is for a master, or the human at a terminal: its work is done. It raises no alarm, `status` and the context pack leave it out, and it is never proposed as an owner. It is refused, with the reason, for the caller itself, a quarantined agent, one named in `qa_agent` or `master_address`, one that waits for the human, one with unsaved work in its own folder or in a work tree named with its id and a dash (changed or new files, commits only on this machine, or anything that cannot be read; a work tree that matches the longer name of another agent is that agent's; a leftover folder of an agent no longer registered is named, and the refusal says to save or remove it), open tasks, reviews, tests or tickets, or one that is busy. A master is also refused for another master, for an agent no master gave work, and for an agent that can still be reached and wrote no handover since its last work. Messages asked of it and not answered pass to the master (closed if a master asked); a question of the human passes too and stays the human's, and one that had expired can be answered at once. A passed question does not keep the finished agent's ETA. What it asked is closed. The answer says which folders were read, or that none was found and unsaved files were not checked. Finishing or removing an agent deletes no file. It is back, with the same rights, when it runs a command, registers or starts `listen` again (an editor hook does not count), and the master is told. Given work again, warnings apply again. `agent reopen --id <agent>` undoes it; passed and closed messages stay so. The daemon removes an agent finished 7 days ago, never a master; tasks, messages and history stay.

**One name, two chats.** `agent register` warns, and still registers, when the name has a live listener and the chat that runs it is not bound to that name. A `listen` that another chat supersedes says so and exits 3, as any superseded listener does. Chats are told apart by their session id; without one the second message is left out.

**Plan submission.** `task submit-plan --id ID --summary TEXT` takes `--steps-json`, `--inputs-json`, `--outputs-json`, `--test-plan-json`, `--risks-json` (JSON arrays), `--parts-json` (a JSON object with the five plain parts: `for_you`, `notice`, `risk_and_undo`, `proof`, `not_included`; a plan without them is refused, and the refusal names the missing part), `--files` (a repeated flag adds up), `--no-code-changes` and `--require-spec`. The assignee may send a plan again while one waits at Gate 1: a valid one replaces it and its gate, a refused one leaves both as they are. A coding task whose files are only `changes/`, `docs/` or top-level `.md` files is refused without `--no-code-changes`. The files in force are those of every approved plan of the task. With `--require-spec` the steps must be work steps whose anchors exist in the repository (`docs/design/api.md` §10). A refused plan is stored as `validation_failed`, and the command exits 1 with `plan_refused` and the errors. It goes through the daemon when the daemon is up.

**Settings that grant rights (ADR-0008).** `settings set` changes `qa_agent`, `master_address`, `index.allow_remote`, `knowledge.require_report`, `knowledge.master_lessons` and `notify.desktop` only at an interactive terminal with no agent identity (none, or `--as human`). `knowledge.master_lessons` (`on`/`off`, off by default) lets the master and the knowledge agent keep, merge, drop and retire lessons; while off they are refused. `master_address` is a delivery address and grants nothing. `notify.desktop` is `on` or `off` and defaults to `on`. `doctor` lists these values and who holds tier `master`.

**Tier `master` (ADR-0008).** A chat registers without it; the human then runs `agentplane agent grant <id> --tier master`. The grant stays with the agent id: registering again without `--tier`, or with the tier it already has, needs no human.

**Client files.** The applied diff writes an HTTP MCP entry at `http://127.0.0.1:<port>/mcp/<project-id>` with `headersHelper: agentplane mcp-headers` (never the token), no stdio entry (an old `agentplane-stdio` entry written by agentplane is removed and shown in the diff), Claude hooks (`agentplane hook claude <Event>`), and an `AGENTS.md` block between `<!-- agentplane:start -->` and `<!-- agentplane:end -->`. `uninstall` removes only those keys, commands, and that block. A partial write names `agentplane uninstall`.

**Hook output.** `agentplane hook` prints no project banner. For `claude` it prints the context pack as plain text on `SessionStart` of a bound session and nothing else, because Claude Code adds that stdout to the model context. `cursor` and `antigravity` get one JSON object with `additional_context` or `followup_message`, or `{}`. `--json` prints the full result.

Dropped from the origin CLI (F18, F20, F36): `improve`, `grok brief`, dispatch helpers. `watch` is replaced by `serve`, because the watcher becomes the daemon's timer (F17).

Subcommand names for `task` follow F26's rename; the mapping is in the storage standard's migration table.

## 4. Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Error (domain or runtime); message on stderr |
| 64 | Usage error (bad flags or arguments) |
| 65 | Project mismatch: two sources name different projects (ADR-0003 §3) |
| 66 | No project resolved (ADR-0003 §2) |
| 67 | Daemon unreachable and the direct database path is not allowed by `--no-fallback` |

`listen` has its own codes (§5). Codes are stable; a change is a breaking change for hooks and needs a version note.

## 5. Listener

`agentplane listen --as <agent>` blocks, then exits:

| Exit | Meaning |
|---|---|
| 0 | A wake arrived; the report is on stdout. The chat reads it and restarts the listener |
| 2 | Timeout with no wake (`--timeout`, default 7200 s), or a process above the listener is gone |
| 3 | Superseded: a newer listener for the same agent took over; or the agent was finished while it listened. Start no other |

A verify or decide item wakes `listen` once. The wake names each inbox item. The same item does not wake the next `listen` until that ticket or concern changes. `sync` still lists those items each time. Shown marks live on the agent, so a restarted chat does not see the same item again.

Restarting the listener after every wake is part of the chat's loop (K4, F16). A listener that is down is visible to the monitor as `offline` (ADR-0004).

At start the listener notes every process above it, up to but not including pid 1, and exits 2 when one of
them ends, so a dead chat does not stay listening. The direct parent is not enough: a chat often starts
`listen` through a shell that outlives it. When `ps` cannot be run, only the direct parent is watched. A starter that exits before
the listener has looked, as in `sh -c "agentplane listen &"`, leaves it with a parent that adopts
orphans (`launchd`, `systemd` or `init`); it then exits 2 after five seconds. A
listener detached on purpose stops when what started it exits. A client that only runs `listen` in the
foreground, with a command limit, passes `--timeout` a minute under that limit.

## 6. JSON output

```json
{
  "project": { "id": "demon", "name": "demon", "source": "env AGENT_PLANE_DIR" },
  "ok": true,
  "result": { }
}
```

Errors:

```json
{
  "project": { "id": "...", "name": "...", "source": "..." },
  "ok": false,
  "error": { "code": "invalid_status", "message": "…", "details": { } }
}
```

When no project resolves, `project` is `null` and the error code is `project_required`.

## 7. Configuration precedence

From highest to lowest:

1. Command-line flags
2. Environment variables (`AGENT_PLANE_DIR`, `AGENT_PLANE_AGENT_ID`). A project taken from `AGENT_PLANE_DIR` is shown as the project source in the output (K14d)
3. Project config: `<repo>/.agentplane/config.toml`
4. User config: `~/.config/agentplane/config.toml` (registry, token file location)
5. Built-in defaults

Settings that name an agent (QA agent, knowledge agent) have **no built-in default** (migration item 8). The project sets them, and an unset value is an error where it is needed.

## 8. Tests

- Subprocess tests against a temporary state directory (`docs/testing.md` section 8).
- Each exit code has a test. The `project` field is asserted in every JSON output.
- Hook commands finish within the hook budget on an empty plane.
- A5 five-minute journey: `tests/e2e/test_five_minute_journey.py` (init → detached daemon → two chats ask/ack/answer/close under 300 s). CI runs it in the `check` job on every PR, and the manual `Full matrix` workflow runs it on every OS and Python version.

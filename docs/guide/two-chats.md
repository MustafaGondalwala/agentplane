# Run two chats

One chat hands out work (`master`), a second one does it (`core-1`). Run all commands from the repository.

## Register the agents

```sh
agentplane agent register --id master --role master --tier master
agentplane agent register --id core-1 --role core
agentplane agent list
```

`agent list` names the agents that work or listen; add `--json` for every agent and every field.

Every command and call of a registered agent counts as activity, recorded at most once a minute, so an
agent without client hooks does not look dead while it works.

In Claude Code, `agent register` also binds the chat to the agent, from `CLAUDE_CODE_SESSION_ID`, so hook
activity counts for it. Other clients set no id that agentplane knows; the output shows the `bind` command.

A new agent does not read the history: it starts at the latest event, or just before the first one about an
open task of its own. Asks, orders, tickets and tasks that wait for it still show.

The `master` tier may assign tasks, and triage and assign tickets. Only the human gives it: `--tier master`
works only at an interactive terminal, and an agent that tries it is refused. Without a terminal, register
`master` without `--tier`, then have the human run `agentplane agent grant master --tier master` at an
interactive terminal. `ask` refuses an id that is not registered.

A new chat gets a context pack. It lists only agents that are listening or working, plus a live master, and counts the rest; `agentplane status` shows all of them. With more than five matching knowledge entries it shows titles only, and names the `agentplane context ... --section knowledge` command that prints them in full.

## Start the second chat

Print a prompt and paste it into the new chat:

```sh
agentplane join --role core
```

The default id is `<role>-1`; use `--id` for another one. Agent ids must use 1–64 lowercase letters, digits, `-` or `_`, starting with a letter or digit (previously registered ids on a board continue working). The prompt is a short common part (register, listen, messages) plus the text of the role: `master`, `worker`, `qa` or `research`. Any other role gets the worker text. The prompt tells the chat to register, keep a
listener running and acknowledge every message first.

Restart Claude Code chats after `init`, so they load the MCP servers and hooks, and approve the project's
MCP servers when asked.

## Listen

Each chat runs its listener as a background command:

```sh
agentplane --as core-1 listen
```

It exits when something needing this agent arrives (an ask, order, thread reply, actionable task/gate/review/ticket, an alert for it, or a `--wake` broadcast from a human or master). Other events such as broadcasts (`task.done`, `goal.*`), `*.closed`, and `*.extended` do not wake `listen` and stay visible in `sync --json` and on the dashboard. That exit is what wakes the chat.

`listen` also stops when any process above it ends, such as the chat or its app, so a closed chat does
not show as listening. A listener detached on purpose stops when what started it exits. A client that can
only run a command in the foreground, with a time limit of its own, passes `--timeout` with about a
minute less than that limit and starts it again on exit 2. A command the client kills leaves the agent
shown as not listening.

| Exit code | Meaning |
|---|---|
| 0 | Something arrived; the report is on stdout |
| 2 | Timed out (`--timeout` seconds, default 7200, two hours), or a process that started it is gone |
| 3 | A newer listener for the same agent took over |

After a wake, mark the events read **before** you restart the listener, or it exits again at once:

```sh
agentplane --as core-1 sync --advance
agentplane --as core-1 listen
```

## Ask, acknowledge, answer

```sh
# master
agentplane --as master ask --to core-1 --question "Can you take the parser?"

# core-1: read it, acknowledge with an ETA in minutes, then answer
agentplane --as core-1 sync
agentplane --as core-1 reply --thread <thread_id> --status working --eta 20 --body "On it"
agentplane --as core-1 reply --thread <thread_id> --status done --body "Parser is in"

# master: read the answer and close the thread
agentplane thread show --id <thread_id>
agentplane --as master thread close --id <thread_id> --note "ok"
```

- `thread close --answered` closes every answered thread you asked, in one step.
- `ask` prints the `thread_id`. `agentplane thread list` shows all threads.
- Add `--order` for an order instead of a question.
- Reply statuses are `working`, `blocked`, `done`, `answered` and `declined`. `working` needs `--eta`.

## Status and handoffs

```sh
agentplane --as core-1 agent heartbeat --status busy --note "parser"   # idle, busy or blocked
agentplane status
agentplane --as core-1 checkpoint --module parser --done "wrote parser" --next "add tests"
agentplane resume --module parser
```

`agentplane status` shows each agent as `working`, `waiting`, `not reachable` or `gone`, worked out from what it did; the status an agent sets itself is shown only where there is no other.

A working Claude Code chat does not have to wait for the end of its turn: after a tool call, the hook says once for each new message how many wait and asks it to run `sync`. It never puts the text of a message into the chat. Cursor and Antigravity chats do not get this yet.

A checkpoint is a handoff note for the next chat that works on the same module.

## From MCP

A Claude Code chat can use these tools instead of the command line:

| Tool | Actions |
|---|---|
| `plane_ask` | `ask`, `reply`, `list`, `close` |
| `plane_bus` | `sync`, `publish` |
| `plane_ticket` | `list`, `raise_concern` |
| `plane_task` | `list`, `board`, `submit_plan` |
| `plane_master` | `status` |
| `plane_knowledge` | `propose` |
| `plane_health`, `plane_context` | (no action) |
| `plane_search` | (no action; `query`) |

Register the agent first, and pass `agent_id` in the arguments of every call, unless the session is bound
to an agent. Without either the call fails with `agent identity is required`. A bound session cannot act
under another id. The other arguments have the names used above: `to_agent`,
`question`, `thread_id`, `status`, `body`, `eta_minutes`. The listener is still a command line job.

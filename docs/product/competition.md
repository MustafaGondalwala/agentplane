# Competition and differentiation

Status: draft · Owner: ap-product · Research date: 2026-12-07
Related: [prd.md](prd.md) · [feature-inventory.md](feature-inventory.md)

**How to read this.** Facts below come from public pages and third-party write-ups found by web search on 2026-12-07. Where sources disagree, the row says so. Nothing here was installed and tested by us. Before any claim goes into external marketing, a reviewer needs to install the tool and check it. Each entry lists sources under "Sources".

## 1. The market in one table

| Group | Tools | What they do | Overlap with agentplane |
|---|---|---|---|
| **Orchestrators and launchers** | Conductor, Claude Squad, Vibe Kanban, Parallel Code, workmux, Tenex | Start several agents, each in its own git worktree, and show them in one UI or terminal | Low. They run agents. We coordinate agents that are already running in the user's own chats |
| **Coordination layers** | MCP Agent Mail | Identities, inboxes and file reservations for agents | **High.** Closest competitor. Same category and similar install pattern |
| **Native features** | Claude Code (subagents, agent teams, `--worktree`), Cursor (subagents, `/multitask`), OpenAI Codex (subagents) | Parallel work inside one vendor's tool | Medium. They parallelise work inside one tool. None of them coordinates across tools or adds QA and human gates |

## 2. Entries

### 2.1 MCP Agent Mail (coordination layer) · closest competitor

- **What it does.** An HTTP-only MCP server for coding agents. Each agent registers a memorable name, which is unique per project. Each agent has an inbox and outbox with searchable history, plus advisory "file reservations" on paths or globs to signal editing intent. Main tools include `register_agent`, `file_reservation_paths`, `send_message`, `fetch_inbox` and `acknowledge_message`. Storage is Git (auditable artifacts) and SQLite with FTS5.
- **Install path.** A one-line installer that detects installed agents and configures them. Also available on PyPI. A Rust rewrite exists as a separate project.
- **Gaps against our scope (from the sources).**
  - No stated human approval gates or gate records on tasks.
  - No stated QA-only gatekeeping for tickets, and no triage with root cause.
  - No stated ack-first contract with an ETA, or ETA nudges and escalation (sources describe mail and acknowledgement, not an ETA contract).
  - No stated activity monitoring or stuck-agent rules.
  - Default port: the origin plan records 8765 for Agent Mail, which is also the origin dashboard's port. This research did not verify the port, so re-check it before we pick our own default (the plan's §6 asks us to avoid the clash).
- **Where we differ.** Lead with what it lacks: human gates, QA-gated tickets, ack and ETA with escalation, cross-runtime wake-ups, and activity monitoring. We also differ on the daemon model: our service has a REST API, an event stream and a dashboard in one process; theirs is an MCP server plus mail.
- **Risk.** It validates the category and gives a strong install pattern to copy. If its roadmap adds tasks and gates, the gap closes. Keep the review cadence on its releases.

### 2.2 Conductor (Mac app)

- **What it does.** A Mac app from Melty Labs that runs several Claude Code agents at once, each task in its own workspace, branch, terminal and diff. It shows what each agent is doing and lets the user review diffs, open PRs and merge.
- **Install path.** Download the Mac app. The app is free and uses the user's existing Claude Code login.
- **Agents supported (sources disagree).** Older coverage lists Claude Code and Codex only. The current docs list Claude Code, Codex, Cursor and OpenCode. Treat the docs as current and verify before marketing.
- **Platform.** Mac with Apple Silicon. Windows on a waitlist per one source. No Linux, per the same source.
- **Gaps against our scope.** An orchestrator. It starts and reviews agents. It does not let agents ask each other, does not wake idle chats and has no QA or human gate records as described.
- **Where we differ.** We coordinate agents the user already runs, in the editors they already use, and we run on Linux and Mac. We do not own the agent lifecycle (N1).
- **Note.** Conductor's own guide says `claude --worktree` leaves setup, process management, diffs and cleanup to the user. That gap is one we may document, but we do not fill it in v0.1 (N1).

### 2.3 Claude Squad (terminal app)

- **What it does.** An open-source terminal app (Go; installed as `cs`). Each task gets its own git worktree and tmux session, so agents keep running after a disconnect. Supports Claude Code (default), Codex, Gemini CLI and Aider. Cleans up the worktree after merge or discard.
- **Install path.** Open source, GitHub. Requires tmux and the GitHub CLI.
- **Gaps against our scope.** Same category as Conductor: runs agents, does not coordinate them. No stated inbox, ack or gate.
- **Ecosystem.** A fork named Loom (diverged April 2026) adds a daemon and renames the config directory. Related tools: workmux (tmux-centric, one command makes a worktree and a tmux window) and Tenex (terminal multiplexer with agent swarms).
- **Where we differ.** We do not require tmux. We do not create worktrees.

### 2.4 Vibe Kanban (local web board)

- **What it does.** An open-source kanban board for AI coding agents. Tasks are cards, assigned to one or more agents, each running in its own workspace with a branch, terminal and dev server. Built-in diff review and one-click merge per editor integration. Supports Claude Code, Codex, Gemini CLI and Amp.
- **Install path.** `npx vibe-kanban`, local. A self-hosted cloud option exists. License Apache-2.0.
- **Status.** One source says it is now community-maintained. Verify before relying on it.
- **Gaps against our scope.** Its board is a task tracker for agents it launches. It has no agent-to-agent ask with ack and ETA, no wake of an idle chat in the user's own editor, and no QA-only ticket gate as described.
- **Where we differ.** Our board tracks tasks for agents the user already has. The ask and wake layer and the human gate are the parts we add. A board is a view on our data (dashboard, M10), not the product.

### 2.5 Parallel Code (open-source app)

- **What it does.** Runs several terminal coding agents in parallel, each in its own git worktree. Lets the user review diffs, compare results and keep the best.
- **Agents supported (sources disagree).** The project README lists Claude Code, Codex CLI, Gemini CLI, Antigravity CLI and Copilot CLI. A launch article dated November 2026 lists only Claude Code, Codex API access and GitHub Copilot agent. We follow the README but flag the conflict.
- **Install path.** Open source, MIT. Product Hunt lists it as free.
- **Gaps against our scope.** Launches and compares agents. No cross-agent messaging, no wake, no gates as described.
- **Where we differ.** As with the other orchestrators, we coordinate rather than launch.

### 2.6 Native features (Claude Code, Cursor, Codex)

These are the most important alternatives for users who do not want a separate tool. They parallelise work inside one vendor's product.

| Vendor | Feature | What it does | Limits we can see from the sources |
|---|---|---|---|
| **Claude Code** | Subagents | Spawns workers from one chat; the parent gets results back | Work stays inside one session tree |
| **Claude Code** | Agent teams | Peer-to-peer teammates. Experimental and off by default; enabled with `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` | Experimental; the docs list known limits on resume, coordination and shutdown. Works only inside Claude Code |
| **Claude Code** | `claude --worktree` | Starts a session in its own worktree | Only the worktree. No coordination |
| **Cursor** | Subagents (`.cursor/agents/`) | Parallel subagents from one chat; also reads `.claude/agents/` and `.codex/agents/` | Same-tool scope. Community reports of concurrency limits and model-selection problems (secondary sources) |
| **Cursor** | `/multitask` | Async subagents that run in parallel instead of queuing (Cursor 3.2, April 2026 per secondary sources) | Same-tool scope |
| **OpenAI Codex** | Subagents | Spawns parallel agents when asked; results come back as summaries; custom agents in TOML (`~/.codex/agents/`, `.codex/agents/`) | Same-tool scope. OpenAI advises caution with parallel write-heavy work |

**Differentiation against native features.** They make one tool faster. We connect tools the user already runs side by side, and we add the parts none of them has: acknowledgement with ETA, a QA-only ticket gate, human-only plan and final gates, and wake-ups across runtimes. A user with only Claude Code can still use the coordination layer for its ask and gate features.

## 3. Our differentiation (summary)

1. **Cross-runtime.** One team made of Claude Code, Cursor and Antigravity chats, plus subagents as workers. Native features and most orchestrators stop at their own tool.
2. **Process, not just mail.** Ack-first with ETA and nudges; QA-only tickets with evidence; triage with root cause; SDLC tasks with two human gates; escalation on missed deadlines.
3. **Wake-ups.** Idle chats are woken by a listener or hook when an ask, order or ticket arrives.
4. **Activity monitoring.** Stuck rules (planned for v0.1 as Should; see the PRD) and presence.
5. **Local-first and zero-dependency.** Standard library plus SQLite. Nothing leaves the machine without a human decision.
6. **Explicit project (M6).** A multi-project product with the project always shown and never silently defaulted. None of the sources we reviewed states this as a design rule. We treat it as a must because of our 7 Dec incident.

## 4. What this means for the roadmap

- MCP Agent Mail is the reference for install and identity. Copy the install pattern. Do not copy its scope.
- Orchestrators are not competitors for v0.1. Keep N1 (no launching) to stay out of their lane. Say so in the README.
- Native features will get better every release. Our defence is the process layer (gates, QA, ack and ETA) plus cross-runtime wake-ups, not parallel execution.
- Re-check this page before each release. Cutoff of this research: 2026-12-07.

## Sources

- MCP Agent Mail: [GitHub, Dicklesworthstone/mcp_agent_mail](https://github.com/Dicklesworthstone/mcp_agent_mail) · [PyPI, mcp-agent-mail](https://pypi.org/project/mcp-agent-mail/) · [Rust port](https://github.com/Dicklesworthstone/mcp_agent_mail_rust) (search summary; not verified against the repo)
- Conductor: [Conductor docs](https://www.conductor.build/docs) · [Conductor guide: parallel Claude Codes](https://www.conductor.build/workflows/run-parallel-claude-codes) · [Morph review](https://www.morphllm.com/conductor-ai-coding) · [Product Hunt](https://www.producthunt.com/posts/conductor-b15c0e1e-ebd2-441d-a8e2-17003b39744a) · [Melty Labs, Y Combinator](https://www.ycombinator.com/companies/melty)
- Claude Squad: [GitHub, smtg-ai/claude-squad README](https://raw.githubusercontent.com/smtg-ai/claude-squad/main/README.md) · [DEV Community write-up](https://dev.to/stevengonsalvez/claude-squad-run-multiple-ai-agents-in-parallel-without-the-mess-1hfl) · [workmux](https://github.com/raine/workmux) · [Tenex on docs.rs](https://docs.rs/crate/tenex/1.0.7)
- Vibe Kanban: [GitHub, BloopAI/vibe-kanban](https://github.com/BloopAI/vibe-kanban) · [Y Combinator](https://www.ycombinator.com/companies/vibe-kanban) · [Jimmy Song overview](https://jimmysong.io/en/ai/vibe-kanban)
- Parallel Code: [GitHub, johannesjo/parallel-code README](https://raw.githubusercontent.com/johannesjo/parallel-code/main/README.md) · [Emergent launch article](https://emergent.sh/news/parallel-code-launches-multi-agent-cli-claude) · [Product Hunt](https://www.producthunt.com/posts/parallel-code)
- Termic (open-source desktop alternative, mentioned in Conductor coverage): [GitHub, easdkr/termic](https://github.com/easdkr/termic)
- Claude Code agent teams: [Claude Code docs, agent teams](https://code.claude.com/docs/en/agent-teams) · [Claude Code plugins reference](https://code.claude.com/docs/en/plugins-reference)
- Cursor subagents and multi-agent: [Cursor docs, subagents](https://cursor.com/docs/subagents) · [Cursor help, multi-agent](https://cursor.com/help/ai-features/multi-agent) · [Cursor forum, subagent concurrency report](https://forum.cursor.com/t/subagents-dont-maximize-parallel-dispatch/152679)
- OpenAI Codex subagents: [OpenAI developers, Codex subagents](https://developers.openai.com/codex/subagents)

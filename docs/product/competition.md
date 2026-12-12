# Competition and differentiation

Status: draft · Owner: ap-product · Research date: 2026-12-07 · Updated: 2026-12-12 (entries 2.7–2.11, section 4)
Related: [prd.md](prd.md) · [feature-inventory.md](feature-inventory.md)

**How to read this.** Facts below come from public pages and third-party write-ups found by web search on 2026-12-07, and from the repositories, READMEs and package registries read on 2026-12-12. Where sources disagree, the row says so. Only one tool was installed and run by us: basilisk-labs/agentplane (entry 2.7), in a throwaway repository. Before any claim goes into external marketing, a reviewer needs to install the tool and check it. Each entry lists sources under "Sources".

## 1. The market in one table

| Group | Tools | What they do | Overlap with agentplane |
|---|---|---|---|
| **Orchestrators and launchers** | Conductor, Claude Squad, Vibe Kanban, Parallel Code, workmux, Tenex | Start several agents, each in its own git worktree, and show them in one UI or terminal | Low. They run agents. We coordinate agents that are already running in the user's own chats |
| **Coordination layers** | MCP Agent Mail | Identities, inboxes and file reservations for agents | **High.** Closest on messaging between agents. Same category and similar install pattern |
| **Git-native workflow control** | basilisk-labs/agentplane | A deterministic CLI that owns task state, plan approval, verification evidence and PR routing; agents receive one bounded step at a time | **High.** Closest on human gates and evidence. Same name as ours (section 4) |
| **Native features** | Claude Code (subagents, agent teams, `--worktree`), Cursor (subagents, `/multitask`), OpenAI Codex (subagents) | Parallel work inside one vendor's tool | Medium. They parallelise work inside one tool. None of them coordinates across tools or adds QA and human gates |
| **Policy and routing** | KK-18-dot/agentplane (PyPI `agentplane`) | Renders one policy file into `CLAUDE.md`, `AGENTS.md` and Cursor rules; routes tasks to provider CLIs; records each run | Low on features. Holds our PyPI name (section 4) |
| **Agent runtime infrastructure** | TheAgentPlane (TokenOps, Chronicle, control plane) | Token budgets, trace recording and replay for agents built on LLM APIs | Low. Not about coding-agent chats. Holds the "AgentPlane" brand (section 4) |
| **Plan and document tools** | ghmeier/agent-plan, agentplan.app | Store plan documents on a git branch; share HTML plans behind a link | Low. They keep plans; they do not coordinate agents |

## 2. Entries

### 2.1 MCP Agent Mail (coordination layer) · closest on messaging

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

### 2.7 basilisk-labs/agentplane (Git-native workflow control) · closest on gates and evidence

- **What it does.** "The Git-native control plane for coding agents." A deterministic CLI owns task state, plan approval, worktrees, PR artifacts, verification and closure. The agent gets one bounded "semantic episode" at a time (planner, executor or evaluator), writes a typed JSON result to a given path, and runs the exact resume command the CLI printed. Every packet is bound to a state fingerprint, so a stale result is rejected. Each task keeps a `README.md` (summary, scope, plan, verify steps, verification log, rollback plan, findings) and a machine-readable Agent Change Record (`acr.json`) under `.agentplane/tasks/<id>/`.
- **Modes.** `direct` (work in the current checkout) and `branch_pr` (the CLI creates the task worktree and branch, opens the GitHub PR or GitLab MR, waits for hosted checks, integrates and cleans up). A managed runner (`task run`) can also launch the agent itself.
- **Approvals.** Four routes with recorded provenance: repository policy (SYSTEM), a host user decision event, a signed user receipt, and a manual `task plan approve --by USER`. The docs state that an agent must not approve its own plan. An independent evaluator step is required before completion.
- **Install path.** `npm install -g agentplane` (Node 24+), MIT, TypeScript. 87 stars and 12 forks on 2026-12-12; first commit January 2026; latest release v0.7.13 (2026-11-03). Owns the npm name `agentplane` and the domain agentplane.org.
- **What we saw when we ran it** (v0.7.13 on Node 22, in a throwaway repository, 2026-12-12):
  - It runs on Node 22 despite declaring Node 24.
  - `agentplane init --yes --tool claude` wrote 37 files (about 1,800 lines: `CLAUDE.md`, `.agentplane/WORKFLOW.md`, 15 role profiles, policy files), made its own commit, and installed four git hooks (`pre-commit`, `commit-msg`, `pre-push`, `post-merge`).
  - `task create "Add a hello.txt file"` picked the `branch_pr` route because requirements were uncertain and asked for a PLANNER step. `task advance --agent-json` returned a read-only, network-denied planning packet with a 12 KB result schema.
  - The full command list (`help --all`) has no daemon, dashboard, MCP server, listener, wake-up, agent-to-agent message, ticket or activity monitor. `task ask` records a blocking question for the human, not for another agent.
- **Gaps against our scope.** No asks or orders between agents, no acknowledgement or ETA, no waking an idle chat, no QA-only ticket desk, no presence or stuck-agent rules, no multi-project dashboard. It supervises one task at a time rather than a team of running chats.
- **Where we overlap.** Deterministic control code around the model, human-only approval, evidence before closure, and support for Claude Code, Codex, Cursor and Aider. Our M4 (plan validation, Gate 1, Gate 2) and M13 (per-PR review records) cover similar ground.
- **Where we differ.** It drives git and PRs on the agent's behalf; we do not (N1). It keeps state in files committed to git; we keep it in a per-project SQLite database behind a daemon. Its process is heavy for a small change (a planning episode, an approval and an evaluator for one file); ours is a conversation layer that agents use while working.
- **Risk.** Highest of all entries. It is active, has users, and is already strong on gates and evidence. If it adds messaging between agents, it covers most of our scope under the same name.

### 2.8 KK-18-dot/agentplane (policy and routing)

- **What it does.** "Define project policy once, render it into every agent harness, route work across providers, get auditable results." One `PROJECT.md` is rendered into `CLAUDE.md`, `AGENTS.md` and `.cursor/rules/`. A role table in `agentplane.toml` names the provider, model, effort and fallback. `agentplane run` launches a provider CLI (`claude`, `codex`, `cursor-agent`, `gemini`, `ollama`) and writes a `HANDOFF.md` and a JSONL ledger.
- **Install path.** `pipx install agentplane`. Python 3.11+, no runtime dependencies, MIT. 0 stars; first commit September 2026; versions 0.1.0 and 0.2.0 on PyPI.
- **Gaps against our scope.** No messaging, gates, tickets or wake-ups. It launches agents, which we do not (N1).
- **Why it matters.** It holds the PyPI name `agentplane`, which our onboarding plan uses (section 4).

### 2.9 TheAgentPlane (TokenOps, Chronicle, control plane)

- **What it does.** An organisation that builds infrastructure for agents written against LLM APIs. TokenOps (85 stars) enforces one token budget per agent run before each model call. Chronicle (26 stars) records each LLM and tool call and replays a request without live calls. A shared HTTP "control plane" stores traces and spend.
- **Install path.** PyPI packages `agent-tokenops`, `agent-chronicle`, `agentplane-control-plane` and `agentplane-primitives`. MIT.
- **Gaps against our scope.** It does not coordinate coding-agent chats. Low feature overlap.
- **Why it matters.** It uses "AgentPlane" as its brand and "control plane" for its server, so searches for either term find it first (section 4).

### 2.10 ghmeier/agent-plan (plan documents in git)

- **What it does.** A CLI (`apl`, npm `@ghmeier/agent-plan`) that stores plan, research and handoff documents on a separate git branch, symlinks them into every worktree, links them to code branches, and syncs them with the team. Document types have statuses (for example `plan`: draft, active, completed, archived).
- **Gaps against our scope.** Document storage only. No agents, messaging or gates. 1 star.
- **Where it touches us.** Our SDLC tasks store plans in the database. Its branch-linked plan documents and append-only notes are an idea worth noting for plan history.

### 2.11 agentplan.app (niklas-schmidt-dev/agentplan)

- **What it does.** A hosted service (self-hostable on Vercel) that turns an HTML plan, report, image or video into a private, versioned share link. Agents upload through a CLI (`agentplan-cli`) or an agent skill.
- **Gaps against our scope.** No overlap. It publishes agent output; it does not coordinate agents. 6 stars, MIT.

## 3. Our differentiation (summary)

1. **Cross-runtime.** One team made of Claude Code, Cursor and Antigravity chats, plus subagents as workers. Native features and most orchestrators stop at their own tool.
2. **Process, not just mail.** Ack-first with ETA and nudges; QA-only tickets with evidence; triage with root cause; SDLC tasks with two human gates; escalation on missed deadlines.
3. **Wake-ups.** Idle chats are woken by a listener or hook when an ask, order or ticket arrives.
4. **Activity monitoring.** Stuck rules (planned for v0.1 as Should; see the PRD) and presence.
5. **Local-first and zero-dependency.** Standard library plus SQLite. Nothing leaves the machine without a human decision.
6. **Explicit project (M6).** A multi-project product with the project always shown and never silently defaulted. None of the sources we reviewed states this as a design rule. We treat it as a must because of our 7 Dec incident.

## 4. The name `agentplane` is taken

Checked on 2026-12-12 (re-confirmed later the same day against PyPI JSON and GitHub). This answers PRD open question 3 ([prd.md](prd.md) §7): the name is not available. Our GitHub repo `MustafaGondalwala/agentplane` exists; the conflicts are the PyPI/npm package names and the TheAgentPlane organisation brand.

| Where | Holder | What it is |
|---|---|---|
| PyPI `agentplane` | KK-18-dot/agentplane (2.8) | Policy rendering and provider routing, version 0.2.0 |
| npm `agentplane`, agentplane.org | basilisk-labs/agentplane (2.7) | Git-native control plane for coding agents, version 0.7.13 |
| GitHub organisation and brand "AgentPlane" | TheAgentPlane (2.9) | TokenOps, Chronicle, `agentplane-*` PyPI packages |
| Other GitHub repositories | About 10 more, including a Rust agent runtime and a "control plane for AI agent fleets" | Mostly small or inactive |

Consequences:

- `uv tool install agentplane` and `pipx install agentplane`, step 1 of the onboarding journey, install another project's package.
- basilisk-labs/agentplane also uses `agentplane init` and a `.agentplane/` folder at the repository root. A user who tries both gets two tools writing to the same folder.
- Search results for our name lead to the competitor with the closest pitch (2.7).

A rename is cheap before the first release and expensive after it. The decision belongs to the human; it needs a new ADR because it changes K1 (import name and CLI name).

## 5. What this means for the roadmap

- Decide the name (section 4) before any release work.
- MCP Agent Mail is the reference for install and identity. Copy the install pattern. Do not copy its scope.
- basilisk-labs/agentplane is the reference for gates and evidence. Read its Agent Change Record and approval provenance before M4 and M13 ship. Lead our positioning with what it lacks: messaging between running agents, acknowledgement and ETA, wake-ups, QA tickets and monitoring.
- Orchestrators are not competitors for v0.1. Keep N1 (no launching) to stay out of their lane. Say so in the README.
- Native features will get better every release. Our defence is the process layer (gates, QA, ack and ETA) plus cross-runtime wake-ups, not parallel execution.
- Re-check this page before each release. Cutoff of this research: 2026-12-07; entries 2.7–2.11 and section 4: 2026-12-12.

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
- basilisk-labs/agentplane: [GitHub](https://github.com/basilisk-labs/agentplane) · [How Agentplane compares](https://github.com/basilisk-labs/agentplane/blob/main/docs/compare.mdx) · [Task lifecycle](https://github.com/basilisk-labs/agentplane/blob/main/docs/user/task-lifecycle.mdx) · [npm, agentplane](https://www.npmjs.com/package/agentplane) · [agentplane.org](https://agentplane.org) (installed and run, v0.7.13)
- KK-18-dot/agentplane: [GitHub](https://github.com/KK-18-dot/agentplane) · [PyPI, agentplane](https://pypi.org/project/agentplane/)
- TheAgentPlane: [GitHub organisation](https://github.com/theagentplane) · [TokenOps](https://github.com/theagentplane/tokenops) · [Chronicle](https://github.com/theagentplane/chronicle) · [control plane](https://github.com/theagentplane/control-plane)
- ghmeier/agent-plan: [GitHub](https://github.com/ghmeier/agent-plan) · [npm, @ghmeier/agent-plan](https://www.npmjs.com/package/@ghmeier/agent-plan)
- agentplan.app: [GitHub, niklas-schmidt-dev/agentplan](https://github.com/niklas-schmidt-dev/agentplan) · [agentplan.app](https://agentplan.app)

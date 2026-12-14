# agentplane v0.2 roadmap: context, knowledge, orchestration

Status: proposed · Owner: ap-product · Date: 2026-12-12
Related: [roadmap-v1.0.0.md](roadmap-v1.0.0.md) · [prd.md](prd.md) · [competition.md](competition.md) · [ADR-0005](../adr/0005-context-and-knowledge-store.md) · [ADR-0006](../adr/0006-semantic-repo-index.md)

## 1. Goal

**A new chat in any repository is useful in its first turn, and a master chat can run a team of chats and subagents through agentplane.**

Today agentplane coordinates agents that already know what to do. It does not tell them what to do, what the repository is, or what the team has learned. The origin build (`demon`) solved this with scripts outside the plane (`scripts/context_hub.py`, `scripts/knowledge_hub.py`, about 4,100 lines). This roadmap brings that into the product and adds a repository scan and semantic search.

## 2. Why a second user failed (evidence)

A fresh run on 2026-12-12 in an empty repository, as a new user:

| Step | What happened | What the user needed |
|---|---|---|
| `agentplane init` | Wrote one file: `.agentplane/plane.db` | MCP config and hooks for their client, an `AGENTS.md` block, a running daemon, a join prompt |
| `agentplane doctor` | Reported the database and token only | A check of client config, hooks, daemon and listeners, with the next command to run |
| `agentplane agent register --id backend-1` | Returned a database row | The module the agent owns, the rules, the open work and what others learned |
| `agentplane sync --as backend-1` | Failed: `--as` is accepted only before the subcommand | The same flag accepted in either position |
| `agentplane status` | `backend-1 offline listener=down` | A hint that the listener is not running and how to start it |

Every step worked as coded. The chat still started with no protocol and no context, so the user had to explain both by hand. That is the problem this roadmap fixes first.

## 3. Decisions (human, 2026-12-12)

| # | Decision | Consequence |
|---|---|---|
| D1 | **Orchestrator means dispatch, not launch.** The master splits work and assigns it to running chats, and to subagents that each client starts with its own subagent tool | N1 stays in force. No process spawning |
| D2 | **The goal for knowledge is that a new chat has context.** Storage is chosen to serve that | Git-tracked files plus a database index ([ADR-0005](../adr/0005-context-and-knowledge-store.md)) |
| D3 | **Repository scan uses embeddings from the start** | Local embedding provider over HTTP, keyword fallback ([ADR-0006](../adr/0006-semantic-repo-index.md)) |
| D4 | **All workstreams run in parallel** | Seven lanes below, each with its own owner role and acceptance tests |
| D5 | The product name is out of scope for now | [competition.md](competition.md) §4 stays open |

## 4. Workstreams

Each lane lists what it delivers, how we know it is done, and what it depends on. Lanes share only the interfaces named in section 5.

### A. Onboarding and client wiring (owner: ap-core)

Make the five-minute journey in [prd.md](prd.md) §4 real.

- `agentplane init` detects Claude Code, Cursor and Antigravity and, after showing a diff and asking, writes:
  - an MCP entry that points to the daemon over HTTP (`http://127.0.0.1:<port>/mcp` with the bearer token) (HTTP only; the stdio shim was removed by ADR-0009);
  - the session-start, prompt and stop hooks that already exist in `runtimes/hook_events.py`;
  - a short `AGENTS.md` block: register, listen, acknowledge first, where context comes from.
- `init` starts the daemon (`serve --detach`) and offers a login item (launchd on macOS, a systemd user unit on Linux) so the daemon is up after a reboot.
- `agentplane join --role <role> [--module <m>]` prints the one prompt a user pastes into a new chat.
- `doctor` checks client config, hook versions, daemon, port, token, listeners and schema, and prints the next command for each failure.
- Global flags (`--as`, `--project`, `--json`) are accepted before or after the subcommand.
- `uninstall` removes exactly what `init` wrote.

**Done when:** on a clean Mac, a person who has never seen the project gets two chats to answer each other in under five minutes using the README only (PRD success metric), and the run is recorded as a test script in `tests/e2e/`.

### B. Context engine (owner: ap-context, new role)

Give every chat the right context without anyone pasting it.

- **Module map** `.agentplane/modules.toml`: for each module, the paths, docs, tests, outputs, lead agent and knowledge scopes. Format ported from `demon:knowledge/modules.toml`. The scan writes a draft at `.agentplane/modules.proposed.toml` and does not overwrite an approved map. The human promotes that draft to `modules.toml`.
- **Context pack.** One function `context.pack(agent, module | role | task)` returns a brief inside a token budget (default 4,000 tokens):
  1. the rules in force (from `AGENTS.md` and the plane settings);
  2. the module: summary, owned paths, entry points, tests, the symbol map of its key files;
  3. knowledge entries for the module's scopes and for evidence files inside the module;
  4. open work: tasks, tickets and asks for this agent or module;
  5. the last handoffs (checkpoints) for the module;
  6. who else is active and what they own.
- **Delivered automatically:**
  - `agent register` and `bind` return the pack in their response;
  - the session-start hook injects it into a new chat;
  - a dispatch packet (lane F) carries it to a subagent;
  - `agentplane context --module <m>` and the MCP tool `context_pack` fetch it on demand.
- **Checkpoints.** `agentplane checkpoint` writes a handoff (what changed, what failed, what is next) when a chat stops or is unregistered. The stop hook reminds the chat to write one. `resume --module <m>` returns the latest checkpoints. Ported from `demon:scripts/context_hub.py` (`checkpoint`, `resume`, `sessions export`).
- **Budget rule.** A pack never exceeds its budget. Anything cut is listed by reference so the chat can fetch it (`search`, `context --section`).

**Done when:**
- a new chat registered with `--module X` can name the module's owner, entry points, test command and its two most important rules without reading any file;
- 9 of 10 questions in a fixed onboarding quiz per module are answered correctly from the pack alone;
- pack size is within budget on the origin repository and on one outside repository.

### C. Knowledge bank (owner: ap-context)

Keep what the team learns, and keep it true.

- **Entries** with kind (`gotcha`, `invariant`, `decision`, `contract`, `benchmark`), scopes, a one-line title, a summary of at most 600 characters, evidence, author, `verified_at` and status (`proposed`, `active`, `needs_review`, `superseded`). Each evidence item is a `path` or `path:start-end` plus a hash of those lines when the entry was verified. Format ported from `demon:knowledge/entries.jsonl` and extended.
- **Storage** per [ADR-0005](../adr/0005-context-and-knowledge-store.md): `.agentplane/knowledge/entries.jsonl` is tracked in git; the database keeps an index for search; `KNOWLEDGE.md` is generated for people.
- **Subject keys.** A contract has a dotted key (for example `api.v1.threads`). Publishing a new version supersedes the old one, so readers see only the current answer. This is the `knowledge publish` flow from `demon`.
- **Use.** Entries appear in context packs (lane B), in `search` results (lane D), and in the dashboard Knowledge page. Only `active` entries appear in packs; `needs_review` entries appear in search with a warning.

#### C1. A knowledge report at the end of every task

Every unit of work ends with a **knowledge report**: either up to three candidate entries, or `none` with a one-line reason. The report is how chats and subagents feed the knowledge bank without anyone asking.

| Where work ends | How the report is required |
|---|---|
| Task `submit-work`, ticket `fixed`, work item close (lane F) | The service refuses the call without a `knowledge` field. Setting `knowledge.require_report` (default `on`; `warn` or `off` per project) |
| Subagent finishes | The dispatch packet's stop rules make the report its last output; the subagent stop hook (where the client has one) records it against the subagent's id |
| Chat stops or unregisters | The stop hook blocks once if the chat closed work since its last report, and names a report command that is planned, not yet built |
| Checkpoint (lane B) | `checkpoint` asks for the report in the same call, so a handoff and its lessons are written together |

A report also confirms knowledge, not only adds it. It lists the entries the agent **used** and whether each one held (`held`, `wrong`, `outdated`). `wrong` or `outdated` moves the entry to `needs_review` at once and wakes the curator.

#### C2. Automatic capture (no agent action)

The sweep turns events the plane already records into candidates:

- a thread closed with a decision (`answered` or a chosen option);
- a ticket verified by QA: its root cause and fix;
- a Gate 2 approval: the accepted plan and the files changed;
- a change to a contract path (`docs/design/api.md`, schema files, settings listed in `knowledge.contract_paths`): a publish reminder to the author;
- a controller alert that repeats (the same tool failing for two agents, the same ETA missed three times): a `gotcha` candidate;
- a checkpoint with a "what failed" section.

For lessons that live only in the conversation, the stop hook offers a **distill step**. The chat hands its transcript path to a cheap subagent that it starts itself (N1). The subagent proposes up to three entries through the same report call. This is `demon`'s `distill-prompt` flow.

Candidates are deduplicated by subject key and by text similarity (lane D search) before the curator sees them.

#### C3. Keeping knowledge fresh

| Trigger | Check | Result |
|---|---|---|
| A commit lands or `HEAD` moves (scheduler checks every minute) | For entries whose evidence files changed: does the file exist, and does the hash of the cited lines still match? | Changed lines: `needs_review`. Missing file: `needs_review`, and a candidate to supersede |
| An entry is older than its kind's review age (`benchmark` 14 days, `gotcha` 60 days; `decision`, `invariant` and `contract` only on evidence change) | Is the module active (commits or tasks in that time)? | Active module: `needs_review`. Quiet module: kept, with age shown |
| A report marks an entry `wrong` or `outdated` | None | `needs_review` at once; curator woken |
| A ticket's root cause contradicts an entry's evidence | Same files, opposite claim (curator's judgement) | The curator supersedes or keeps it |

The daemon only flags. It never rewrites an entry, because judging whether knowledge is still true needs a model or a person. The **curator** (an agent role) works the queue. It reviews `needs_review` entries and candidates, then re-verifies (new `verified_at` and evidence hashes), supersedes or retires each one. The curator is woken by the listener like any agent.

**Done when:**
- the 75 entries in `demon:knowledge/entries.jsonl` import without loss;
- `submit-work` without a knowledge report is refused when the setting is `on`;
- a subagent's report is recorded under its own id and its parent;
- a closed decision thread produces a candidate within one sweep;
- editing the cited lines of an entry moves it to `needs_review` within two minutes of the commit;
- an entry marked `wrong` in a report never appears in the next context pack;
- the staleness sweep finds a deliberately broken evidence link.

### D. Repository scan and semantic index (owner: ap-index, new role)

Know the repository the way Cursor does: a map of the code, and search by meaning.

- **`agentplane scan`** (structure; standard library only):
  - file inventory from `git ls-files`, languages, sizes, generated and vendored folders skipped;
  - modules from manifests and layout (`pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, top-level packages, test folders);
  - symbol map: Python through `ast` (classes, functions, signatures, docstrings, argparse commands); other languages by pattern rules first, with tree-sitter as a later optional extra;
  - docs index (title, kind, links, broken links) and test-to-source mapping;
  - output: `.agentplane/scan.json`, `.agentplane/scan.md`, and a draft `.agentplane/modules.proposed.toml`. The human copies that draft to `modules.toml` to approve it. D1 does not emit a team blueprint (`team.toml`); that stays later.
- D1 is the inventory, layout modules, the symbol map, and the docs and test mapping. The import graph, git co-change, and domain clustering are not in D1.
- **Semantic index** per [ADR-0006](../adr/0006-semantic-repo-index.md):
  - chunks follow the symbol map (one function or class per chunk; long files in windows of about 60 lines);
  - embeddings come from a local provider over HTTP (Ollama with `nomic-embed-text` by default); a remote provider is opt-in only (N6);
  - vectors live in `.agentplane/index.db` (rebuildable, not in git);
  - only changed chunks are re-embedded, found by content hashes per file and per chunk (the same idea as Cursor's Merkle-tree sync);
  - search is hybrid: keyword (BM25) and vector results merged by reciprocal rank fusion. With no provider, keyword search still works.
- **Surfaces:** `agentplane search "<question>"`, MCP tools `search_code`, `repo_map` and `explain_module`, REST `/v1/projects/{p}/search`, and pack sections in lane B.
- **Host safety:** indexing runs as one throttled background job. On the origin Mac it takes the `local-ml` lock like any other model job (24 GB memory rule).

**Done when:**
- recall@10 is at least 0.8 on a retrieval set of 50 questions with known answer files, ported from `demon:knowledge/retrieval_eval.jsonl` and extended;
- a re-index after editing one file re-embeds only that file's chunks;
- a cold index of the origin repository finishes in under 10 minutes on the M-series Mac;
- `search` answers in under 500 ms at 20,000 chunks.

### E. API-first daemon and master controller (owner: ap-core with ap-qa)

Make HTTP the normal path and keep the team healthy.

- **HTTP by default.** Clients use MCP over HTTP and REST `/v1` (both exist). Direct SQLite stays only as the CLI fallback when the daemon is down (K4); the stdio MCP shim was removed (ADR-0009). `doctor` reports when a chat uses the fallback.
- **New REST groups:**
  - `/context` (packs, checkpoints);
  - `/knowledge` (entries, candidates, publish, supersede);
  - `/scan` and `/search`;
  - `/dispatch` (lane F);
  - `/health` (the controller table).

  Each group gets an MCP tool with the same schema. The contract snapshot tests (`tests/fixtures/contract/`) grow with them.
- **Where the controller runs.** Inside the daemon, as part of our own API. It is not a separate service and it does not call other services. Its parts are:
  - inputs: hook events posted to the daemon (activity), listener heartbeats, and the plane's own tables (threads, tickets, tasks);
  - logic: the scheduler, which runs `services/controller.py` and `services/monitor.py`;
  - outputs: REST `GET /v1/projects/{p}/controller` and `/health` (the first exists), the MCP tools `controller_status` and `health` with the same data, the event stream, and the dashboard Health page.

  The master chat reads it through MCP; the dashboard and scripts use REST. Both go through the same service layer, so they always agree.
- **Master controller** (exists as `services/controller.py` and the scheduler; PRD M14). Every 10 to 20 seconds, for each agent, it checks:
  - listener up, last activity, current tool;
  - declared status against observed activity;
  - inbox age and overdue ETAs;
  - right project, own worktree, owned paths only;
  - no self-merge, drafts, acknowledge-first.

  It records a health table, raises one alert per incident, nudges the agent, then escalates to the master chat and the human. It stays deterministic code; the LLM master is a chat that reads the table.
- **Activity tracking** (exists through hooks: tool name and timing per event, never content). It feeds the health table and also the knowledge checks below.
- **Knowledge health** (lane C) is part of the same table:
  - per agent, work closed without a knowledge report, and reports that said `none` for every task;
  - the curator queue: number of candidates and `needs_review` entries, and the age of the oldest;
  - per module, entries that are `needs_review` or past their review age.

  Thresholds raise the same kind of alert: a nudge to the agent with no reports, and an order to the curator when the oldest item is older than a setting (default 24 hours). The master sees knowledge debt next to listener and ETA problems.
- **Ticket tracking.** The ticket flow stays as it is (raise concern, QA accepts, triage, start with ETA, fixed, verify, close). What changes is that tickets become easy to follow:
  - **Every ticket has a module.** Today `module` is optional free text. It becomes required and must be a module from `modules.toml`, or `general` when none fits. If the reporter leaves it out, it is filled from the evidence paths (the module that owns the cited files), else `general`.
  - **Short ids per project** (`T-12`) beside the internal id, so people and chats can say which ticket they mean.
  - **Links.** A ticket shows its task, work items, pull requests and the knowledge entries its fix produced. A task shows its tickets.
  - **Views.** `agentplane ticket list --module X`, `--mine`, `--stale`, and a dashboard Tickets page grouped by module, then by state, with the age and owner of each ticket.
  - **Alerts.** The controller flags a ticket with no update for longer than its severity allows (settings, for example 4 hours for high), an owner who started without an ETA, a missed ETA, and a ticket `fixed` but not verified for more than a day.
- **Dashboard:** Health page (the table, alerts, history), Tickets page by module, Knowledge page, Search page, Modules page.

**Done when:** with the daemon up, no chat in a test session uses stdio or direct SQLite; each injected fault (listener killed, ETA missed, wrong worktree, task closed without a knowledge report, curator queue over its age limit, ticket stale past its severity limit) raises exactly one alert within 20 seconds; every ticket in the test session has a module; the REST and MCP contract snapshots cover every new route.

### F. Orchestrator: dispatch for agents and subagents (owner: ap-core, master as first user)

Let the master turn a goal into assigned, tracked work, without launching anything (D1).

- **Goal to work items.** The master submits a goal with a plan (existing SDLC task, Gate 1). The plan's steps become work items with dependencies, an owner module and acceptance criteria.
- **Assignment.** The orchestrator proposes an owner for each ready item from module ownership (`modules.toml`), the agent's role and tier, and current load and health (lane E). The master confirms or changes it. An assignment is an order (existing talk service), so acknowledge-first and ETAs apply.
- **Dispatch packet for subagents.** For work a chat should hand to a subagent, `dispatch` returns one packet to paste into the client's subagent tool (Claude Code Task, Cursor Task, Antigravity `invoke_subagent`):
  - the objective, the files it may write, the output format and the stop rules;
  - its context pack (lane B);
  - the `plane-id` line the hooks already use to register the subagent as a worker under its parent.

  The subagent reports through a checkpoint with its knowledge report (lane C1) and, for problems, `raise_concern`, so the QA ticket flow and the knowledge bank cover subagents too.
- **Ready work.** `agentplane work ready` lists items whose dependencies are done, by module and role, the same idea as Beads' ready queue.
- **Closure.** An item closes when its acceptance check passes and QA verifies it; the parent task moves to Gate 2 when all items close (M13 review records per PR).

**Done when:** in a test session, the master turns one goal into at least 4 work items across 2 modules; each is assigned, acknowledged with an ETA and closed with QA verification; one item is done by a subagent that was registered automatically under its parent; no step required the human to type into a worker chat.

### G. Work specs: exact instructions that small agents can follow (owner: ap-core with ap-qa)

Small, cheap models make poor decisions but follow precise instructions well. So the decisions are made once, by a strong model, and written into a **work spec**. Small agents only carry it out.

| Role | Model | Does |
|---|---|---|
| Planner (master or lead) | Strong | Reads the context pack and the code; writes the work spec; answers questions |
| Executor (worker or subagent) | Small and cheap | Does one step at a time, exactly as written; asks when a step does not match the code |
| Reviewer (QA) | Strong or medium | Checks the diff against the spec and the standards; verifies |

**The work spec.** A plan's `steps` change from free text to structured steps. A ticket that is assigned to a small agent gets the same kind of spec as its fix plan. Each step says:

| Field | Meaning | Example |
|---|---|---|
| `file` | The one file this step changes | `src/agentplane/services/tickets.py` |
| `action` | `create`, `modify`, `delete` or `test` | `modify` |
| `where` | An anchor that exists in the code: a symbol, or "after symbol X" | `after TicketService.triage` |
| `what` | What to add or change, in plain words | "Add `resolve_module(evidence)` that returns the module owning the first evidence path, else `general`" |
| `how` | The pattern to copy: a file and line range in this repository | `src/agentplane/services/talk.py:120-148` |
| `sketch` | Optional: the signature or a short code skeleton | `def resolve_module(self, evidence: list[str]) -> str:` |
| `standards` | The rules that apply, by reference | `docs/standards/python-style.md#typing`, `errors-and-logging.md#no-silent-except` |
| `check` | The command that proves the step is done | `uv run pytest tests/services/test_tickets_service.py -k resolve_module` |
| `depends_on` | Steps that must be done first | `[1]` |

**The spec is checked before anyone runs it** (extends `validate_plan` in `domain/gates.py`):
- every `file` is in `files_to_touch` and inside the executor's owned paths;
- every `where` anchor exists in the symbol map (lane D), and every `how` reference points to lines that exist;
- every step has a `check`, and at least one step adds or updates a test;
- a step is small: one file, and a target size (setting, default about 80 changed lines);
- `standards` references resolve to real sections in `docs/standards/`.

A spec that fails is sent back to the planner with the list of problems. The human still approves the plan at Gate 1.

**How the executor works.** The work-item packet (lane F) carries the context pack, the standards sections the spec cites, and **one step at a time**. For each step the executor:
1. edits only the step's file;
2. runs the step's `check`;
3. reports the diff and the check output.

If the anchor is missing, the pattern does not fit, or the check fails twice, it does not improvise. It sends an `ask` to the planner with status `blocked`. The controller already flags writes outside owned paths. It also flags a step whose diff touches a file the step did not name.

**How the result is checked.** The reviewer checks the diff against the spec and the standards. QA verifies the acceptance checks. The executor's knowledge report (lane C1) records which steps did not match the code, so the planner writes better specs next time.

**Done when:**
- when a plan sets `require_spec`, `validate_plan` refuses steps that are not work-spec objects, steps with no check, and steps over the size limit. Free-text steps stay valid when `require_spec` is off (a strong agent may still take plain steps). Anchor, `how` range, and standards-heading checks wait on the symbol map;
- on a set of 10 real tasks from this repository with specs written by a strong model, a small model (for example `composer-2.5-fast`) completes at least 8 with no human edits and no file touched outside its spec;
- every blocked step reaches the planner as an `ask`, never as an improvised change.

## 5. Shared interfaces (agree these first)

| Interface | Producer | Consumers | Where |
|---|---|---|---|
| `modules.toml` schema | D (proposes), human (approves) | B, F, E | ADR-0005 |
| Knowledge entry schema and subject keys | C | B, D, E | ADR-0005 |
| Knowledge report shape (candidates, `none` reason, used entries with `held`/`wrong`/`outdated`) | C | A (hooks), E, F | ADR-0005 |
| `context.pack(...)` signature and budget | B | A, E, F | `services/context.py` |
| Search result shape (chunk, path, lines, score, source) | D | B, E | ADR-0006 |
| Dispatch packet JSON | F | clients, hooks | `docs/design/api.md` |
| Work spec step schema and `validate_plan` rules | G | F, E, QA | `domain/gates.py`, `docs/design/api.md` |
| Ticket module rule (required, from `modules.toml`, else `general`) | E | C, F, dashboard | `services/tickets.py` |

## 6. Order of work

All lanes start now (D4). Within each lane, the order is:

| Week | A Onboarding | B Context | C Knowledge | D Scan and index | E API and controller | F Orchestrator | G Work specs |
|---|---|---|---|---|---|---|---|
| 1 | init writes client config; flag fix; doctor | module map schema; pack v1 (rules, module, open work) | entry schema; import from `demon` | `scan` structure and symbol map | `/health`, Health page; ticket module rule and short ids | work-item model from plan steps | step schema; `validate_plan` rules |
| 2 | daemon autostart; join prompt | pack on register and session start; checkpoints | knowledge report on submit-work, ticket fixed and stop hook; curator flow; candidates from threads and tickets | chunking; Ollama provider; `index.db` | `/context`, `/knowledge` routes and tools; ticket views and links | assignment proposals; orders | anchor and pattern checks against the symbol map |
| 3 | uninstall; e2e five-minute test | resume; budget tuning on two repos | evidence-hash check on commit; review ages; distill step; Knowledge page | hybrid search; incremental re-index; eval set | `/search`, `/dispatch` routes and tools; stale-ticket alerts | dispatch packet; subagent closure | one-step-at-a-time packets; blocked-step asks |
| 4 | release candidate | quiz eval | publish and supersede | recall target; Search page | fault-injection tests | end-to-end goal test | 10-task small-model benchmark |

## 7. Changes to the PRD this implies (for human approval)

- M7 (scan and blueprint) grows to include the semantic index.
- S2 (knowledge capture hooks) becomes Must and gains the knowledge store, which PRD §1 listed as out of scope.
- T3 (knowledge-agent intake) moves from v0.2-later into lane C.
- New Must items: context packs on register (B), dispatch for agents and subagents (F), structured work specs checked before execution (G).
- M3 and feature F7 (tickets): `module` becomes required (a module from `modules.toml`, else `general`), with short ids and stale-ticket alerts (E).
- N2 gains one clarification: the daemon may call a **local embedding model**. It still never calls a generating LLM and needs no API key ([ADR-0006](../adr/0006-semantic-repo-index.md)).

## 8. Risks

| Risk | Mitigation |
|---|---|
| Context packs grow until they hurt the chat | Hard token budget, reference-only overflow, quiz eval on every change |
| Knowledge goes stale and misleads agents | Evidence line hashes re-checked on every commit, review age per kind, `held`/`wrong` feedback in every knowledge report, only `active` entries in packs, curator queue watched by the controller (lane C3, E) |
| Knowledge reports become noise ("none" every time, or trivia) | At most three candidates per report, dedup before the curator, the controller flags agents whose reports are always `none`, the curator declines with a reason that the author sees |
| Indexing competes with other model jobs for memory | One throttled job, `local-ml` lock on the origin Mac, pause when the host guard reports pressure |
| No embedding provider on a user's machine | Keyword search and the symbol map work without one; `doctor` explains how to add Ollama |
| Seven lanes in parallel drift apart | Section 5 interfaces are agreed and merged before lane code; one owner per interface |
| Writing specs costs the planner more time than doing the work | Specs are required only for work given to small agents; a strong agent may take a task with plain steps (setting per task). The benchmark in lane G measures whether the trade pays |
| Dispatch turns into launching | D1 and N1: the orchestrator returns packets and orders; it never starts a process |

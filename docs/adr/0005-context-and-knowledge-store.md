# ADR-0005: context and knowledge store

Status: accepted (2026-12-12, with the 1.0.0 roadmap). Owner: ap-architect. · Date: 2026-12-12

Related: [roadmap-v0.2.md](../product/roadmap-v0.2.md) lanes B and C, PRD M7 and S2, `demon:docs/context-management.md`.

## Context

The human's goal (2026-12-12): **a new chat should have context.** Today a chat that registers gets a database row and nothing else. The origin build kept context in git-tracked files (`knowledge/modules.toml`, `entries.jsonl`, `goals.jsonl`, `sessions/`) read by two scripts outside the plane. That worked for one repository and one person but was never part of the product.

Three kinds of context need a home:

1. **Module map:** which paths, docs, tests and owners make up each part of the repository.
2. **Knowledge entries:** gotchas, invariants, decisions, contracts and benchmarks, each with evidence.
3. **Checkpoints:** handoffs that one chat leaves for the next.

The plane database (`.agentplane/plane.db`) is local to one machine and is not in git. If knowledge lives only there, a teammate's chats never see it, and a lost database loses it.

## Decision

**Curated context is stored as files in git. The database indexes it. Raw material stays out of git.**

| Store | Path | In git | Written by |
|---|---|---|---|
| Module map | `.agentplane/modules.toml` | yes | `scan` writes `.agentplane/modules.proposed.toml`; the human promotes it (`scan --accept`, or the yes given to `init`) |
| Knowledge entries | `.agentplane/knowledge/entries.jsonl` | yes | `knowledge` service after curator acceptance |
| Knowledge candidates | `.agentplane/knowledge/candidates.jsonl` | yes | agents and automatic capture |
| Checkpoints | `.agentplane/knowledge/checkpoints/<date>-<module>-<agent>.md` | yes | `checkpoint` |
| Generated views | `.agentplane/knowledge/KNOWLEDGE.md`, `MODULES.md` | yes, generated | `knowledge render` |
| Plane state | `.agentplane/plane.db` | no | services |
| Search index | `.agentplane/index.db` | no | indexer ([ADR-0006](0006-semantic-repo-index.md)) |
| Raw chat exports | `.agentplane/local/sessions/` | no | `sessions export` |

Rules:

- `init` writes a `.agentplane/.gitignore` that ignores what is local to one machine: `plane.db*`, `index.db*`, `local/`, `backups/`, `activity/`, `listeners/`, `artifacts/`, `client.json`, `scan.json`, `scan.md` and `knowledge/.lock`. `backups/` matters most: it holds copies of client config files, which can contain secrets. Everything else under `.agentplane/` is meant to be committed.
- The database holds an index of entries and checkpoints (ids, scopes, evidence paths, status, content hash) for fast queries and for the dashboard. It is rebuilt from the files when the hash differs, so the files win in any conflict.
- Entries are **never edited in place**. A change appends a new entry that supersedes the old one. Superseded entries stay in the file and are excluded from packs and search.
- Every entry has at least one evidence reference (`path` or `path:start-end`) with a hash of the cited lines taken when the entry was verified, and a `verified_at` time. The freshness check compares those hashes after every commit.
- Status is `proposed`, `active`, `needs_review` or `superseded`. Only the curator (or the human) moves an entry to `active` or `superseded`. The daemon may move an entry only to `needs_review`, and it records why (evidence changed, file missing, review age passed, reported `wrong`). The status change is appended as an event line, not written over the entry.
- Writes go through the service layer and are appended with a file lock, so two chats cannot interleave lines.

### Knowledge reports

Work that closes (a task's `submit-work`, a ticket's `fixed`, a work item, a subagent's result, a chat's stop) carries a knowledge report:

```json
{
  "candidates": [{"kind": "gotcha", "scopes": ["api"], "title": "…", "summary": "…", "evidence": ["src/x.py:40-52"]}],
  "none_reason": null,
  "used": [{"id": "entry-id", "verdict": "held"}]
}
```

- `candidates` holds at most three entries; when it is empty, `none_reason` is required.
- `open` is optional: at most ten lines saying what is still to do. After an accepted `submit-work`, review or QA verdict, and when a bound session ends with work open, `services/signoff.py` writes a checkpoint from these lines and the board. A runtime with no session-end hook writes only the first kind. These automatic checkpoints go to `knowledge/checkpoints/auto/`, which holds its own `.gitignore`: they stay on one machine, and only checkpoints an agent writes itself can be committed.
- `used` lists entries the agent relied on, each `held`, `wrong` or `outdated`. `wrong` and `outdated` move the entry to `needs_review` at once.
- Amendment (task_2dcc68f773): every verdict in `used` is written to `local/knowledge-use.jsonl`, which is git-ignored. `held` changes no entry; `entries.jsonl` stays tracked.
- `candidates.jsonl` can hold text copied from messages, so `init` ignores `knowledge/candidates.jsonl`. `init` adds the line to older projects on rerun. If git already tracks the file, `init` prints the one `git rm --cached` command for the human and does not change git.
- MCP `plane_knowledge` `propose` saves a candidate (source `mcp`) and keeps the bus event. It needs a title, a summary and at least one evidence path that looks like a repository file (such as `src/x.py:10-12`); `kind` is optional. The result field `candidate` is `saved`, `known` or `not_saved`; `not_saved` is an error. `propose` on the services side keeps no outcome; `suggest` reports it.
- The project setting `knowledge.require_report` is `on` (refuse the call), `warn` (accept and alert) or `off`. Default `on`.
- Closing a thread, verifying a ticket and approving Gate 2 copy nothing into `candidates.jsonl`; old automatic copies stay in the file and are not shown.
- Candidates go to `candidates.jsonl` with the reporting agent, its parent (for subagents) and the task or ticket id.
- Context packs (`services/context.py`) read knowledge entries straight from `entries.jsonl` and modules from the module map. They do not go through the database index, which holds no title or summary, so a pack is never behind the file and building one never writes the database. They never read raw chat exports.
- A pack shows the three newest checkpoints of its module. A pack with no module (a chat that joins by role) shows the three newest of any module.

## Consequences

Positive:

- A teammate who pulls the repository gets the module map, knowledge and handoffs, so their chats start with the same context.
- Knowledge changes are reviewed in pull requests like code, and `git blame` shows who added what.
- Losing the database loses no knowledge: the index is rebuilt from the entry files the next time knowledge is read.
- Import from `demon` is a format conversion, not a migration of live state.

Negative or accepted:

- Agents writing knowledge create diffs in the working tree. Agents must commit them with their change or in a separate `docs(knowledge)` commit. The curator role keeps the volume down.
- A required report adds one step to closing work. The `none` reason keeps it cheap when nothing was learned.
- Freshness depends on a curator working the `needs_review` queue. The controller alerts when the queue is older than its limit, but a team without a curator role will accumulate flagged entries; packs then shrink rather than mislead.
- Two branches can both append entries. JSONL with one entry per line merges cleanly in most cases; a conflict is resolved by keeping both lines.
- This repository's own `.gitignore` ignores `.agentplane/*` except `modules.toml`, because the folder also holds the team's working instance. Knowledge files are added to that allow-list when the team starts to share them.

## Alternatives rejected

- **Database only:** simplest to build, but context does not travel with the repository and is lost with the machine.
- **Files only, no index:** packs and search would re-read and parse every file on every request; the dashboard could not query by scope or status.
- **A separate knowledge repository:** an extra thing to clone and keep in step; knowledge would drift from the code it describes.
- **The daemon rewrites stale entries itself:** deciding whether a claim is still true needs judgement, and N2 keeps generating models out of the daemon. The daemon flags; the curator decides.
- **Optional knowledge reports:** the origin build started with agents remembering to run `knowledge add` and later added publish reminders and a distill step. Optional capture depends on the agent's memory at the end of a long chat, which is when context is weakest.

## Owners

- `ap-architect`: this ADR and the schemas for `modules.toml` and entries.
- `ap-context`: knowledge and context services, import from `demon`.
- `ap-qa`: reindex round-trip tests, supersede rules, staleness sweep.

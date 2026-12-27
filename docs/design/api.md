# API design: REST /v1 and the event stream

Status: proposed (owner: ap-architect) · Data needs: [docs/ux/data-contract.md](../ux/data-contract.md) (ap-ux) · Decisions: K4, K5, K14, [ADR-0002](../adr/0002-browser-authentication.md)

The daemon serves a REST API under `/v1`, an event stream, and the dashboard's static files, all on `127.0.0.1`.

## 1. Scope and resources

Every resource lives under a project: `/v1/projects/{project}/…`. The project registry is the only resource outside a project.

| Resource | Path | Notes |
|---|---|---|
| Projects | `/v1/projects` | Registry: list, register (`project.registered`), show `GET /v1/projects` also carries the Home lists (`attention`, `not_for_you`, `in_progress`, `stuck`, `not_started`); see docs/ux/data-contract.md §3.1. |
| Health | `/v1/health` | Daemon version, uptime, database status per project. A project whose state folder or database cannot be read, or whose folder link loops, is named unreadable; the other projects still report |
| Agents | `/v1/projects/{p}/agents` | Registry, declared status, observed activity (ADR-0004). Re-registering without `tier` keeps it. Giving or removing tier `master` needs a browser session: `POST …/agents/{agent}/actions/grant` with `{"tier": …}` (ADR-0008). Every row carries `hidden`: not seen for 7 days, no open work and no listener up. A master or the human removes such agents with `POST …/agents/{agent}/actions/remove` or `POST …/agents/actions/remove-old`, body `{actor?}`; the answer is `removal`. Only a browser session removes a master or a quarantined agent. Tasks, threads and events are kept. An agent that only speaks HTTP reads what is new for it with `POST …/agents/{agent}/actions/sync`, body `{advance?}`: the fields of `sync --json` without its `next` hints. Nothing is marked read unless `advance` is `true` |
| Threads (asks) | `/v1/projects/{p}/threads` | Ask, reply, close, extend; `/threads/{id}/replies` |
| Tickets | `/v1/projects/{p}/tickets` | QA-gated states; every ticket has `module` and `short_id` `T-<n>` |
| Goals | `/v1/projects/{p}/goals` | `GET` (optional `?status=`) returns `{goals, next}` with task progress per goal; `POST` `{title, description, priority, acceptance, parent_id, owner, created_by}` returns `{goal}`; a field of the wrong JSON type is refused. `owner` is who the goal is for and defaults to `human`; `created_by` is the caller, and a bearer call must send it. A task joins a goal through its `goal_id` |
| Tasks | `/v1/projects/{p}/tasks` | SDLC states; plans, work, reviews, QA verdicts as sub-resources. A new task needs `for_you` (at most three sentences and 400 characters for the human, no file names or ids); `description` is for the agent. The list also gives each task its `size`, newest pull request (`pr`) and `files` count |
| Gates | `/v1/projects/{p}/gates` | Gate 1 and Gate 2; decided by the human, or by the master through `task master-approve` when the project's permission is on (there is no HTTP route for that). There is no HTTP route for merge: `task merge` is a command. `POST …/gates/{gate}/actions/send-back` `{note}` takes back a master approval and needs a browser session. On merged work it opens a revert pull request and does not rewrite main. If the merge commit cannot be found with certainty, the answer includes `revert_note` (`No revert pull request was opened.`) and the send back is still recorded. If main cannot be checked, the send back is still recorded and `revert_note` says so. If the work is in main but the revert cannot be opened, the call is refused, nothing is recorded, and Send back can be pressed again. Home keeps the could-not-check note after a reload. `decide` needs a browser session with CSRF token; a bearer token gets `403 forbidden`, and `decided_by` is set by the daemon. A Gate 2 approval may send `expected_head_sha`, the head the human was shown; it gets `409` if the linked head has changed. On every route only a browser session is `human`: a bearer call that names `human` as the caller, or leaves out a caller the route would otherwise take to be the human or a moderator, gets `403 forbidden`. These are HTTP rules, not a boundary between processes of the same operating-system user |
| Knowledge | `/v1/projects/{p}/knowledge` | `GET` only (`?limit=`, default 50, max 200): `entries` with their status and the waiting `candidates`, newest first, with `total_entries`, `total_candidates` and `warnings` for a file or line that cannot be read. Writes nothing |
| Lessons | `/v1/projects/{p}/lessons` | `GET`: `master` (`on`/`off`), `waiting` (with `yours` when only the human may decide), `done` (last 7 days), `kept` and `drop_rules`. `POST …/lessons/actions/keep` and `drop` `{id, rule, reason}`, `undo` `{action_id, reason}`: dashboard session only, recorded as the human |
| Events | `/v1/projects/{p}/events` | Event stream (§4) |
| Settings | `/v1/projects/{p}/settings` | Project settings; secrets are never returned. `qa_agent`, `master_address`, `index.allow_remote`, `knowledge.require_report` and `knowledge.master_lessons` change only from a browser session (ADR-0008); a bearer token gets `403 forbidden` |
| Health | `/v1/projects/{p}/health` | Same payload as the controller status, under `health`. `GET /v1/health` stays daemon liveness |
| Usage | `/v1/projects/{p}/usage?days=` | Tokens per day, agent, client and model, and per task, under `usage`; numbers only, with `not_measured_reasons` per agent. `GET …/tasks/{id}` carries the same per-task numbers as `task.usage` |
| Controller | `/v1/projects/{p}/controller` | Health table, last reconcile, nudges and escalations (M14) |

State changes are **actions** (`POST …/tickets/{id}/actions/start`), not generic PATCH, so each transition has one validation rule and one event.

`POST …/tasks/{id}/actions/assign` takes `{assignee, reviewer?, qa_agent?, assigned_by}`. `assigned_by` must name the human or a master-tier agent; any other value, or none, is `403 forbidden`.

`POST …/tasks/{id}/actions/submit-review` takes `{reviewer, kind, verdict, summary}`, and with a passing `code_review` the optional pair `lesson` and `at`, which adds one proposed lesson (`lesson_proposed` in the result); the master keeps it later. For `qa_test` the reviewer must be the task's `qa_agent`, or the project's `qa_agent` when the task names none. For `code_review` it must be the task's `reviewer` when one is set. Either way it must be a registered agent and not the assignee, or the human from a browser session; anything else is `403 forbidden`.

`GET …/tasks/{id}` carries `task.delivered`: `hand_in` (summary, who, when, changed files, test lines, commit, or `null`), and `review` and `test`, each the newest verdict with who has to give it. `older` marks a pass of work that changed afterwards.

## 2. Authentication

- **CLI, hooks and the MCP shim** send `Authorization: Bearer <token>`. The token is read from the user config file (mode `0600`).
- **The browser** sends a session cookie: name `ap_session_<port>` (one per daemon, since a browser shares the cookies of 127.0.0.1 over all ports), `HttpOnly`, `SameSite=Strict`, 12 hours. Changing requests also send the CSRF header `X-AgentPlane-CSRF`, issued with the session (ADR-0002).
- **Pairing** uses `POST /v1/auth/pair` with the one-time code from the link fragment. It succeeds once.
- The CSRF token is returned by `POST /v1/auth/pair` only; no route gives it out for a cookie. The pair page keeps it in `localStorage` (`ap_csrf`), which is scoped to the origin including the port, so a second tab of the dashboard can write (ADR-0002).
- Requests without valid credentials get `401`. Requests with a bad `Host` or `Origin` get `403` (ADR-0002 §7).

## 3. Errors

Every error uses one shape:

```json
{
  "error": {
    "code": "invalid_status",
    "message": "declared status must be idle, busy or blocked",
    "details": { "allowed": ["idle", "busy", "blocked"] }
  },
  "project": { "id": "demon", "name": "demon", "source": "path" }
}
```

`project` is always present when a project resolved; it is `null` only for `project_required`.

| Code | HTTP | When |
|---|---|---|
| `unauthorized` | 401 | Missing or wrong credentials |
| `forbidden` | 403 | Bad host or origin, missing CSRF, action not allowed for this identity |
| `project_required` | 400 | No project in the request path or resolution |
| `project_mismatch` | 409 | Identity or tool call names another project (ADR-0003) |
| `not_found` | 404 | Unknown id in this project |
| `invalid_status` | 422 | Status value outside the vocabulary (ADR-0004) |
| `ack_required` | 422 | `working` reply without `eta_minutes` |
| `invalid_transition` | 409 | Action not allowed from the current state |
| `gate_required` | 409 | Action needs a decided gate |
| `conflict` | 409 | Stale write; the response carries the current version |
| `rate_limited` | 429 | A second controller nudge of the same agent within 10 minutes |
| `internal` | 500 | Unexpected error; logged with a correlation id, no details leaked |

Each code maps to one typed domain exception (`docs/standards/errors-and-logging.md`). A new code is a breaking change for clients that switch on codes, so it needs a version note.

## 4. Event stream

`GET /v1/projects/{p}/events?since_seq=<n>` returns Server-Sent Events. Each event:

| Field | Type | Use |
|---|---|---|
| `seq` | int, monotonic per project | ordering, resume, gap detection |
| `ts` | RFC 3339 time | timestamps |
| `channel` | enum from `bus.py` (`chat`, `task`, `plan`, `review`, `qa`, `gate`, `alert`, `goal`, `system`, `ask`, `order`, `ticket`, `knowledge`) | filters |
| `kind` | string, for example `task.assigned` | which view to refresh |
| `from_agent`, `to_agent` | agent id, `all` or `human` | feed routing |
| `task_id`, `thread_id`, `ticket_id` | optional id | row to refresh |
| `summary` | short text | feed line |
| `payload` | object, kind-specific | details |

The kinds listed in the data contract (§2) are the contract. A client that receives an unknown kind ignores it.

Resume rule: the client keeps the last `seq` it applied. After a reconnect it asks with `since_seq`. A gap (the first `seq` is greater than the requested value plus one) means the client reloads the affected views.

## 5. Pagination

`GET` on threads, tickets, concerns and tasks accepts `limit` (default 50, clamped to 1–200). The goals and `work/ready` lists take no `limit`.

Paging is not implemented. No route reads `after`, and a list response that has `next` always sets it to `null`. A client cannot page past the limit, and `next: null` does not mean that there are no more rows. The order of each list is set by its repository query.

## 6. Versioning and compatibility

- The version is in the path (`/v1`). A breaking change creates `/v2`; the daemon serves both for one release.
- Additive changes are allowed in `/v1`: new optional fields, new endpoints, new event kinds, new error details.
- Removing or renaming a field, changing a type, or changing a status vocabulary is breaking.
- The PR that changes the API carries the snapshot update (`tests/fixtures/contract/api_v1.json`) and states whether the change is breaking (`docs/testing.md` section 7).

## 7. Tests

- Contract tests against the committed snapshot.
- Every error code has at least one test that produces it.
- The event stream test replays a sequence and checks resume and gap detection.
- The CLI fallback path and the daemon path return identical results for the same scenario (`docs/testing.md` section 6).

## Dashboard actions

- `GET /v1/projects/{id}/tickets/concerns?status=` lists concerns, newest first.
- `POST /v1/projects/{id}/tickets/concerns` adds `notified` (the QA agent told, or null) and `notice` to the concern it returns, as the CLI and MCP do.
- `POST /v1/projects/{id}/controller/actions/{nudge|alert|escalate|quarantine|release}` body `{agent_id, note?, to?, actor?}`; `actor` defaults to `human` for a browser session only; a bearer call must name itself. A quarantine is lifted by the human or another registered moderator, and registering again or a heartbeat does not lift it. A second nudge within 10 minutes is `429 rate_limited`; `escalate` needs `to` (`master` or `human`) and a note. `release` returns the agent to `idle` and does not give back the tasks or tickets quarantine took.

## Pull request records (M13)

- `GET /v1/projects/{id}/tasks/{t}/pulls` returns `{prs, gate2_ready, gate2_blockers}`. A record also has `url`, its page on GitHub, when the `origin` remote of the project is on github.com. The address is worked out from the remote; GitHub is not asked.
- `POST .../pulls` body `{number, title?, head_sha?, state?, ci?, actor?}` links or updates one; `actor` defaults to `human` for a browser session only, and a bearer call must name itself. A field left out keeps its value, and a new link without a state is a draft. A new `head_sha` without `ci` resets CI to `pending`. A QA pass that named the linked head is applied to it; when QA passed but the head has no verdict, the answer also has `notice`.
- `POST .../pulls/{number}/actions/verdict` body `{verdict, head_sha, actor}`; only the task's QA agent, on the linked head.
- Approving Gate 2 is refused (`invalid_transition`) while a linked PR is not cleared. A task with no linked PR reads `gate2_ready: true` and can be approved from the dashboard or the API.

## Task files

- `GET /v1/projects/{id}/tasks/{t}/files` returns `{files: [{name, size, modified, kind}], links: [{url, title, by, at, snapshot}]}`; `kind` is `text`, `image` or `other`.
- `GET .../files/{name}` returns `{file}` as data for a preview: `text` (the first 200,000 bytes, with `truncated`), or `base64` for a picture, or neither. A file is never served as a page.
- `POST .../files` body `{author?, name, content_base64}` adds a file, or `{author?, url, title, name?, content_base64?}` adds a link with an optional snapshot. `author` defaults to `human` for a browser session only. This route takes a body of 8 MB; nothing is overwritten.

## 8. Dispatch packet

Lane F returns one packet for a chat to paste into its client's subagent tool. The daemon does not start that process. The shape is `domain/work_spec.py` and [ADR-0007](../adr/0007-work-spec-and-dispatch-packet.md). `DispatchService.packet` and `DispatchService.block` implement the service side.

Routes (also `agentplane work …`):

- `POST /v1/projects/{id}/work` — body `{task_id}`: create the items of the approved plan (idempotent; `work materialize`)
- `GET /v1/projects/{id}/work/ready?module=` — ready work items
- `POST /v1/projects/{id}/work/{item_id}/assign` — body `{}` returns a proposal; `{owner, actor}` confirms it and sends one order
- `POST /v1/projects/{id}/work/{item_id}/packet` — body `{plane_id, objective?, context_pack?}`
- `POST /v1/projects/{id}/work/{item_id}/block` — body `{actor, reason, planner?}` asks the planner; does not launch
- `POST /v1/projects/{id}/work/{item_id}/close` — body `{actor, knowledge}` marks a ready item done and returns the task's items. `actor` is the owner, the owner's parent, a master or a human. A missing report is refused while `knowledge.require_report` is `on`

```json
{
  "plane_id": "worker-1",
  "objective": "Resolve the module that owns an evidence path.",
  "files": ["src/agentplane/services/tickets.py"],
  "output_format": "diff plus check output",
  "stop_rules": ["Run the step check.", "Send a knowledge report."],
  "context_pack": null,
  "standards": [{"ref": "docs/standards/python-style.md#typing", "text": ""}],
  "step": {
    "file": "src/agentplane/services/tickets.py",
    "action": "modify",
    "where": "after TicketService.triage",
    "what": "Add resolve_module.",
    "how": "src/agentplane/services/talk.py:120-148",
    "standards": ["docs/standards/python-style.md#typing"],
    "check": "uv run pytest -q",
    "depends_on": []
  }
}
```

`action` is `create`, `modify`, `delete`, or `test`. `sketch` is optional. `context_pack` is null or an object; the context lane defines its fields. `step.file` is one of `files`.

## 9. Search hit

Lane D returns hits from hybrid search. The same shape is what a context pack cites. The shape is `domain/search.py` (ADR-0006 §5). No route serves it yet.

```json
{
  "path": "src/agentplane/domain/search.py",
  "start_line": 1,
  "end_line": 12,
  "symbol": "validate_hit",
  "module": "domain",
  "score": 0.83,
  "source": "both"
}
```

`source` is `vector`, `keyword`, or `both`. `start_line` is at least 1. `end_line` is at least `start_line`. `score` is a finite number; a higher score ranks first. `symbol` and `module` are strings or null.

## 10. Plan submission

`POST /v1/projects/{p}/tasks/{id}/actions/submit-plan` takes `author`, `summary`, `parts` (the five plain parts, see the CLI), `steps`, `inputs`, `outputs`, `test_plan`, `files_to_touch`, `risks`, `no_code_changes` and `require_spec`. The two flags default to `false` and must be JSON booleans.

With `require_spec`, each step must be a work step ([ADR-0007](../adr/0007-work-spec-and-dispatch-packet.md)), and the daemon reads the registered repository: standards refs must exist, `how` must be a line range of a file in it, a symbol named in `where` must be in the step's Python file, and `modify` and `delete` need an existing file or an earlier step that creates it. A symbol is named by one identifier in backticks, or by a snake_case, two-hump CamelCase or dotted name. A path that leaves the repository is refused and not read.

A refused plan answers `422` with code `plan_refused`; the plan is stored with status `validation_failed`, and `details` carries its `plan_id` and the `errors`.

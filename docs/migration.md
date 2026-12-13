# Migration: control-plane core from `demon` into `agentplane`

Status: v0.1 layers are in the tree (domain, storage, services, api, mcp, cli, scheduler, runtimes). This file remains the mapping record. v0.2 context, knowledge entries, scan and dispatch are outside this mapping.
Owner: ap-core. Reviewers: ap-qa (tests and gates), ap-architect (layers).
Decisions referenced as K1–K13 come from the kickoff brief (`.agentplane/KICKOFF.md`, not in git).

Notation: `demon:` means the source tree of the `demon` project. Paths are relative to that tree. The source is never modified (K9); this document only records it.

## 1. Source snapshot

Taken once, read-only, at 2026-12-06T19:35:06Z. The `demon` checkout was at git HEAD `a90ff17` on branch `vlm-layer`. None of the files below had uncommitted changes at that moment.

Files are listed in the order `shasum -a 256` produced them.

```
251869d891240ea6bf3c2165efbef0239a76d14037ae1cb72acce4ae0f933a4d  demon:src/agent_plane/__init__.py
d3fb7504c39a5d13201354b24946472bbff4d428784b28311ced671c38aee5d9  demon:src/agent_plane/adapters.py
8e171366c2453381002c8290bcdfb8a4177887de8475eb0c4a693f716494f3dc  demon:src/agent_plane/agy_hooks.py
a627f1824e0b583cc16c10506233e44787d4033aa8f2f77f8d3dbedcc0d524d8  demon:src/agent_plane/bus.py
e624486626828e58dcd489f75f003e988428a878e353a05d80b8f0feed8bec0e  demon:src/agent_plane/cli.py
22fb7d334b28494184cec25c5c91a082585e525c0590feb30a381ed4aec63176  demon:src/agent_plane/controller.py
1db0558a5c3b7f644abe816c8afa9ab7924628442e09301242682142dbcab644  demon:src/agent_plane/cursor_hooks.py
8626908e81b4bbf1b713c2524f225d0e3a66275bf4a8ea45ce3d03154cd70051  demon:src/agent_plane/daemon.py
a87cd9919a7684528069c3b910ddb4cd83407450e3705fe42a35584b222901f9  demon:src/agent_plane/gates.py
9ff7089fa3ee47b4860adcccf00e67ba6be3d3ed46e6799f5fbc407ebbcef707  demon:src/agent_plane/grok_brief.py
26f3482ba759ce597f1fb8a5edd06692c0b7f9bd25266ff0b5e4fc3491074c33  demon:src/agent_plane/improver.py
fd2b095a9602595c50cc2426e953ea26ab3c8089a44af85e720276f2a814dd20  demon:src/agent_plane/knowledge.py
50c19e18bd4308eb42327e62f18a5d8f97870860b783bdc978303e929db09cac  demon:src/agent_plane/master.py
c028043f7b395c459fec52d2874da8faab427fe72aaaca817b5a4c5d5c342988  demon:src/agent_plane/monitor.py
1737901c4dfbc21b438031ef51afdc813185496e319ab2db3f6b990d2e517737  demon:src/agent_plane/store.py
624afbe303e05f661c8f2f49848aa0932780edb73454c69fd74a725ca3f9fa38  demon:src/agent_plane/talk.py
4de0f15f627988d03e1c82a2e17243b90d09abecd0107f39cff20c921bacf451  demon:src/agent_plane/tickets.py
705bc9b89af6715660fa1c3b1d0601cec617476f34e079962ce328ac25a00bab  demon:src/agent_plane/workflow.py
590ab8d69913c474545eaf685dd29a72a6d7ea5592e7dc1e4fea60cdaebd7418  demon:scripts/mcp_server.py
eea4faf492f8beb67cae2bc1d408e5e57111031f270e441f85cd4dce09dde5f9  demon:tests/test_agent_plane.py
062260f0fe62357213f25aec00f3f1cc5bcf0420c2ad26c187aa87e8e2ad816f  demon:tests/test_agent_plane_controller.py
b52f699ac8d308a9d915d98f1733c517ad491cbd6efc40b0891885bacb1e1dd9  demon:tests/test_agent_plane_monitor.py
5e203cbb187f4838d91bfe12ec952cefb86eabf635ef6916617a299221837b96  demon:tests/test_mcp.py
```

Total: 14,096 lines across the 23 files (`src/agent_plane` 9,283 in 18 modules; `scripts/mcp_server.py` 2,346; the four test files 2,467).

## 2. Target layout

Follows the architect's skeleton (PR #2, merged as `4edf9c4`). Dependencies point inward only (K3).

```
src/agentplane/
  domain/       pure models and rules, no I/O
  storage/      SQLite WAL, versioned migrations (migrations.py, schema.py), repositories
  services/     use cases, among them talk, tickets, workflow, bus, monitor, knowledge, controller.
                ports.py holds the ports: listener health, background jobs, embedding provider, knowledge sink
  api/          REST /v1 and events (not in this migration)
  mcp/          tools.py (tool schemas), http.py (JSON-RPC and tool calls), stdio.py (stdio shim, removed by ADR-0009)
  cli/          main.py (argparse and dispatch; identity from --as or AGENT_PLANE_AGENT_ID), *_verbs.py
                (some command groups), listen.py (listener and its pidfile), project.py (the state-dir
                resolver), compose.py (daemon wiring)
  scheduler/    loop.py: the daemon's sweep loop
  runtimes/     client_config.py (client config writer), hook_events.py (hook events of Claude Code,
                Cursor, Antigravity)
  web/          prebuilt static UI (ap-ux; not in this migration)
```

Note: `plan_v1` (gate `gate_133c580b3c`, approved) named `interfaces/mcp` and `interfaces/cli`. The architect's skeleton puts `mcp` and `cli` as top-level siblings. This document follows the skeleton; the difference is a layout change only and does not change behaviour.

## 3. Mapping table

Rule for this table: every SQL statement, read or write, lives in `storage/repositories`. Services call repository functions and never run SQL themselves (K3, architect fix 6). Where a row names a function that runs SQL inline, the row says where that SQL moves. Every public (non-underscore) top-level name, and every module-level constant or dispatch table, has its own row or is named in a row. Private helpers (leading `_`) move with the public symbol that owns them unless their row says otherwise. "Dropped" means deliberately not carried into agentplane; see section 5. "**Not ported**" means agentplane has no counterpart under that name; the notes say what, if anything, does the job instead.

### 3.1 `src/agent_plane/`

| demon module | symbol(s) | agentplane target | notes |
|---|---|---|---|
| `__init__.py` | re-exports | `agentplane/__init__.py` | public names only |
| `gates.py` | `validate_plan`, `_paths_overlap`, `_matches_any_glob`, `_as_nonempty_items`, `_norm_path`, `render_plan_markdown`, `render_review_markdown`, `_fmt_list` | `domain/gates.py` | pure |
| `gates.py` | `write_artifact` | `services/workflow.py` (`_write_artifact`) | file I/O, so not domain |
| `workflow.py` | `TASK_STATES`, `GOAL_STATUSES`, `GATE_DECISIONS`, `REVIEW_KINDS`, `REVIEW_VERDICTS` | `domain/workflow.py` | constants |
| `workflow.py` | `_row_to_goal`, `_row_to_task`, `_row_to_plan`, `_row_to_review`, `_row_to_gate`, `_loads`, `_parse_iso` | `storage/repositories/workflow.py` | row mapping (`row_to_goal` and so on, `_loads`); `_parse_iso` is `parse_iso` in `services/clock.py` |
| `workflow.py` | `MASTER_IDS` | **not ported** | a moderator is the human or a tier `master` agent (`services/roles.py`), see 5 |
| `workflow.py` | `WorkflowEngine` | `services/workflow.py` | 9-stage SDLC and HITL gates |
| `tickets.py` | `TICKET_STATES`, `TERMINAL_STATES`, `SEVERITIES`, `CONCERN_STATUSES`, `_norm_list` | `domain/tickets.py` | constants; `_norm_list` is in `services/tickets.py` |
| `tickets.py` | `_row_to_ticket`, `_row_to_concern` | `storage/repositories/tickets.py` | `row_to_ticket`, `row_to_concern` |
| `tickets.py` | `TicketDesk` | `services/tickets.py` | QA-gated tickets |
| `tickets.py` | `inbox_in_conn`, `waiting_in_conn` | `inbox_items`, `waiting_items` in `services/tickets.py`; queries in `storage/repositories/tickets.py` (fix 6) | read models |
| `talk.py` | `THREAD_KINDS`, `THREAD_STATUSES`, `REPLY_STATUSES`, `SETTLING_STATUSES`, `HUMAN`, `turn_for`, `_last_message_in_conn` | `domain/talk.py` | `_last_message_in_conn` is `last_message` in `storage/repositories/talk.py`; see ticket `tkt_9c8485d4b6` (settling replies) |
| `talk.py` | `current_session_id`, `detect_runtime`, `resolve_identity` | `cli/main.py` (`_identity`) for `resolve_identity`; the others **not ported** | the CLI takes `--as` or `AGENT_PLANE_AGENT_ID`; a session id comes from the hook payload or `bind` |
| `talk.py` | `SESSION_ENV_VARS`, `RUNTIME_ENV_VARS`, `ENV_AGENT_ID` | **not ported** | `cli/main.py` reads `AGENT_PLANE_AGENT_ID` directly (see 5). No service reads it (QA item b) |
| `talk.py` | `is_moderator_in_conn`, `_master_address`, `_row_to_thread`, `_thread_in_conn`, `_messages_in_conn`, `_last_author_in_conn`, `_clip`, `_hhmm`, `_parse_iso`, `_iso`, `_now` | `storage/repositories/talk.py`, `services/roles.py`, `services/clock.py` | split by I/O: moderator and master address in `roles.py`, row and message queries in the repository, time and text helpers in `clock.py` |
| `talk.py` | `Talk` | `services/talk.py` | ask / reply / wait / inbox; takes the resolved identity as an argument (fix 4) |
| `talk.py` | `waiting_in_conn`, `inbox_in_conn` | `waiting_items`, `inbox_items` in `services/talk.py`; queries in `storage/repositories/talk.py` (fix 6) | read models |
| `talk.py` | `format_wake`, `LISTENER_BEAT_S`, `LISTENER_HUNG_S` | **not ported** | `cli/listen.py` builds the wake report itself |
| `talk.py` | `listen`, `listener_state`, `_listener_file`, `_pid_alive`, `_listen_cursor_key` | `cli/listen.py` | now `run_listener`, `FileListenerHealth.state`, `listener_pid_path`, `_pid_alive`; `_listen_cursor_key` **not ported**. The pidfile is read only by the interface; services see it through the `ListenerHealth` port (fix 7, QA item c) |
| `talk.py` | `_wake_events_in_conn` | **not ported** | the listener calls `poll` in `services/bus.py` |
| `bus.py` | `VALID_CHANNELS`, `WAKE_CHANNELS` | `domain/bus.py` | |
| `bus.py` | `publish_in_tx`, `poll_in_conn`, `get_cursor`, `set_cursor`, `_row_to_event` | `storage/repositories/events.py` | `insert_event`, `poll_events`, `get_cursor`, `set_cursor`, `row_to_event` |
| `bus.py` | `EventBus`, `format_delta_banner` | `services/bus.py` | functions `publish`, `poll`, `stats` (no class); `format_delta_banner` **not ported** |
| `store.py` | `init_schema` | `storage/migrations.py` (SQL in `storage/schema.py`) | becomes versioned migration 1, same schema |
| `store.py` | `_ensure_columns` | `storage/migrations.py` | ad-hoc column adds |
| `store.py` | `connect`, `connect_ro`, `db_path`, `db_exists` | `storage/db.py` | `write_connection`, `read_connection`, `database_file`; `db_exists` **not ported**. WAL and row factory kept; explicit path only, refuses a missing or implicit state dir (fix 8, K14) |
| `store.py` | `resolve_state_dir`, `ENV_STATE_DIR` | `cli/project.py` | the one project resolver (`resolve_project`): reads `AGENT_PLANE_DIR` or cwd, refuses when no project resolves (fix 8, K14) |
| `store.py` | `register_agent`, `heartbeat_agent`, `get_agent_in_conn`, `list_agents`, `row_to_agent`, `addresses_in_conn` | `storage/repositories/agents.py`; registration rules in `services/roles.py` | `upsert_agent`, `touch_agent`, `get_agent`, `list_agents`, `addresses` |
| `store.py` | `get_setting`, `set_setting`, `all_settings`, `get_setting_in_conn` | `storage/repositories/settings.py` | |
| `store.py` | `bind_session`, `resolve_session`, `sessions_for_agent` | `storage/repositories/sessions.py` | |
| `store.py` | `DEFAULT_SETTINGS` | `storage/repositories/settings.py` (defaults) | demon-specific keys and defaults: section 5 |
| `store.py` | `utc_now_iso`, `new_id` | `services/clock.py` | `utc_now`, `iso`, `new_id` |
| `knowledge.py` | `CHANNEL`, `SUMMARY_MAX` | `domain/knowledge.py` | constants |
| `knowledge.py` | `due_in_conn`, `inbox_in_conn`, `contract_patterns_in_conn`, `knowledge_agent_in_conn` | **not ported** | the knowledge store was rebuilt for v0.2 ([ADR-0005](adr/0005-context-and-knowledge-store.md)) |
| `knowledge.py` | `propose_in_tx`, `propose`, `note_changed_in_tx`, `note_changed`, `record_published`, `sweep_stale`, `maybe_sweep`, `clear_due_in_tx`, `_clip`, `_last_change_ts`, `_last_published_ts` | **not ported**, except `propose` and `note_changed` | those two are new methods of `KnowledgeStore` in `services/knowledge.py`; `match_contract` and `rel_path` are in `domain/knowledge.py` |
| `knowledge.py` | `transcript_paths` | **not ported** | no transcript port or per-runtime globs |
| `monitor.py` | `EVENT_MAP` | per-runtime table in `runtimes/hook_events.py`, passed into services as config (fix 3) | the state mapping stays in domain |
| `monitor.py` | `FIELDS`, `RULES`, `INBOX_RULES`, `STATE_FOR`, `RAW_RETENTION_DAYS`, `ROLLUP_RETENTION_DAYS`, `FYI_RETENTION_DAYS` | `domain/monitor.py` | constants |
| `monitor.py` | `_conditions`, `_evaluate`, `_personal`, `_age_min`, `_minutes` | `services/monitor.py`, `domain/monitor.py` | `_personal` is `personal_items` in domain; `_conditions`, `_evaluate`, `_age_min` are in the service; `_minutes` is `_setting_minutes` |
| `monitor.py` | `record`, `record_hook`, `_agent_for`, `format_status` | `services/monitor.py` | |
| `monitor.py` | `_read_new`, `_apply`, `_tokens`, `_retention`, `sweep`, `status`, `inbox_in_conn` | `services/monitor.py` calls them. The SQL moves to `storage/repositories/monitor.py` (fix 6) | SQL is in `storage/repositories/monitor.py` (fix 6); `inbox_in_conn` is `inbox_items`; `_tokens` **not ported** (`sweep` takes an optional `token_counter`) |
| `monitor.py` | `activity_dir`, `_tool_of` | `services/monitor.py` | |
| `monitor.py` | `_listener_health` | port `ListenerHealth` in `services/ports.py`, implemented by `cli/listen.py`, the only reader of the listener pidfile (QA items a and c) | |
| `monitor.py` | `_bg_crashed` | port `BackgroundJobs` in `services/ports.py`; no implementation (**not ported**) | external signal, see 5 (QA item a) |
| `controller.py` | `_collect_items`, `_maybe_dispatch_actions`, `_item`, `_is_agent_offline`, `reconcile`, `quarantine_agent`, `status`, `format_status` | `services/controller.py`: deterministic policy loop, not an LLM (K4). The SQL inside `reconcile`, `quarantine_agent` and `status` moves to `storage/repositories/controller.py` (fix 6) | `_maybe_dispatch_actions` is `_dispatch_nudges`; `_is_agent_offline` **not ported**. SQL is in `storage/repositories/controller.py` (fix 6) |
| `controller.py` | `_active_eta_agents_in_conn`, `current_lease`, `acquire_lease` | `storage/repositories/controller.py`; `services/controller.py` calls them (fix 6) | queries and lease rows (`active_eta_agents`, `current_lease`, `acquire_lease`) |
| `controller.py` | `_load_bg_jobs_state`, `_knowledge_backlog`, `_KB_CACHE` (mtime cache of the knowledge backlog) | **not ported** | see 5 |
| `controller.py` | `build_bootstrap_prompt` | **not ported** | `agentplane join` (`cli/join.py`) prints a new paste prompt |
| `controller.py` | `_now`, `_iso`, `_parse`, `_pid_alive`, `_setting_float` | `services/clock.py`, `services/controller.py`, `cli/listen.py` | helpers |
| `master.py` | `MasterOrchestrator` | **not ported** | `agentplane master intake\|scope-check\|tick\|controller` in `cli/main.py` calls the workflow and controller services |
| `improver.py` | `BackgroundImprover` | **not ported** |  |
| `improver.py` | `register_context_curation_check` | dropped | demon context-hub only, see 5 |
| `daemon.py` | `PlaneWatcher` | **not ported** | `DaemonScheduler` in `scheduler/loop.py` runs the periodic sweeps (K4) |
| `adapters.py` | `DispatchResult`, `WorkerAdapter`, `AdapterRegistry` | **not ported** | agentplane does not launch workers |
| `adapters.py` | `default_registry` | **not ported** | agentplane does not launch workers |
| `adapters.py` | `ClaudeAdapter` | **not ported** | agentplane does not launch workers |
| `adapters.py` | `AntigravityAdapter` | **not ported** | agentplane does not launch workers |
| `adapters.py` | `ProcessAdapter`, `CallableAdapter`, `ExternalAdapter` | **not ported** | agentplane does not launch workers |
| `cursor_hooks.py` | constants `RUNTIME`, `CURSOR_KEY_SUFFIX`, `SUBAGENT_TAG_RE`, `MAX_ITEMS`, `HANDLERS`; public `handle`, `register_subagent`, `bind_subagent_conversation`, `finish_subagent`, `new_wake_context`, `stop_followup`; private `_session_id`, `_cli_hint`, `_inbox_in_conn`, `_format_items`, `_string`, `_subagent_tags`, `_next_worker_id_in_conn`, `_worker_by_tool_call_in_conn`, `_model_allowed`, `_stop_state_path`, `_starting_worker`, `_on_*` (7 event handlers) | **not ported** | `runtimes/hook_events.py` records activity events and `cli/main.py` adds the context pack and stop reminder; no subagent register, bind, follow-up or model allow-list |
| `agy_hooks.py` | constants `RUNTIME`, `CURSOR_KEY_SUFFIX`, `SUBAGENT_TAG_RE`, `MAX_ITEMS`, `HANDLERS`; public `handle`, `register_subagent`, `bind_subagent_if_child`, `new_wake_context`, `stop_followup`; private `_session_id`, `_inject_system`, `_cli_hint`, `_inbox_in_conn`, `_format_items`, `_string`, `_subagent_tags`, `_model_allowed`, `_source_root_conversation_id`, `_next_worker_id_in_conn`, `_worker_by_tool_call_in_conn`, `_stop_state_path`, `_on_*` (4 event handlers) | **not ported** | `runtimes/hook_events.py` records activity events and `cli/main.py` adds the context pack and stop reminder; no subagent register, bind, follow-up or model allow-list |
| `cli.py` | `build_parser`, `main`, `_print_json`, `_parse_json_arg`, `_resolve_agent`, `_read_hook_stdin`, `_read_hook_json` | `cli/main.py`, `cli/*_verbs.py` | `build_parser` and `main`; the private helpers are **not ported** under those names |
| `cli.py` | `self_test` | `agentplane self-test` in `cli/main.py`; `tests/` |  |
| `cli.py` | `_self_cmd` | dropped | demon script path builder |
| `grok_brief.py` | all | **not ported** | demon-only "grok-bot" brief, see 5 |

### 3.2 `scripts/mcp_server.py` (plane parts only)

Only the plane-related parts are in scope. The demon pipeline tools (`demon_status`, `demon_run_tests`, `demon_inspect_*`, `demon_bridge`, `demon_mail`, `demon_knowledge`, `demon_locks`, `demon_bg_activity`, `demon_system_health`, `demon_context`, `demon_dispatch`, `demon_agent`, `demon_audit_log`, `demon_preflight`, `demon_check_invariants`, `demon_llm_usage`, `demon_stage_metrics`) are not ported.

| demon symbol | agentplane target | notes |
|---|---|---|
| `TOOLS` entries `demon_plane_bus`, `demon_plane_task`, `demon_plane_master`, `demon_plane_improve`, `demon_plane_ask`, `demon_plane_ticket`, `demon_plane_knowledge` (schemas) | `mcp/tools.py` as `plane_bus`, `plane_task`, `plane_master`, `plane_ask`, `plane_ticket`, `plane_knowledge` | renamed (see 5); `plane_master` has only `status` and `plane_knowledge` only `propose`. `plane_improve` **not ported** |
| `_handle_plane_bus`, `_handle_plane_task`, `_handle_plane_master`, `_handle_plane_improve`, `_handle_plane_ask`, `_handle_plane_ticket`, `_handle_plane_knowledge` | `mcp/http.py` (`_dispatch_tool`) | one method; `_handle_plane_improve` **not ported** |
| `_actor`, `_bound_identity` | `mcp/http.py` (`_handle_tool_call`) | the `agent_id` argument or the session agent; no environment variable is read |
| `_maybe_attach_plane_delta` | `mcp/http.py` (`_plane_delta`) |  |
| `handle_request`, `call_tool`, `read_resource`, `_SafeStringIO`, `SUPPORTED_PROTOCOLS`, `DEFAULT_PROTOCOL` | `mcp/http.py` (`McpHttpHandler`) | `read_resource`, `_SafeStringIO` and the protocol constants **not ported** |
| `serve_stdio` | `mcp/stdio.py` | stdio shim for `agentplane mcp` (K4). **Removed 2026-12-13** (ADR-0009); this row is kept as provenance |
| `_record_mcp_activity` | **not ported** | MCP calls record no activity |
| `PLANE_TIERS` | `domain/agents.py` | registration tiers |
| `TOOL_MAP`, `RESOURCES`, `read_resource` | **not ported** | no MCP resources |
| `ROOT`, `SCRIPTS_DIR`, `SRC_DIR` | dropped | demon script layout |
| `_plane_state_dir`, `_hub_plane_dir` | `cli/project.py` (the one resolver, fix 8) | refuses when no project resolves, see 5 |
| `_mirror_plane_registration`, `_sync_plane_from_hub` | dropped | mirror into the demon agent hub, see 5 |
| `_onboard_for_master`, `_context_check_for_improver` | dropped | demon context hub, see 5 |
| `_preflight_check_for_improver`, `_bridge_check_for_improver` | dropped | demon-specific checks |
| `_make_master` | **not ported** | there is no `MasterOrchestrator` |
| `self_test` | `tests/mcp/` | |

### 3.3 Tests

| demon file | lines | agentplane target |
|---|---|---|
| `tests/test_agent_plane.py` | 1,453 | split into `tests/domain/`, `tests/storage/`, `tests/services/` |
| `tests/test_agent_plane_controller.py` | 282 | `tests/services/test_controller_service.py` |
| `tests/test_agent_plane_monitor.py` | 250 | `tests/services/test_monitor_service.py` |
| `tests/test_mcp.py` (plane parts only) | 482 total, plane subset TBD | `tests/mcp/test_mcp_tools.py`, `test_mcp_http.py`, `test_mcp_stdio.py` (removed with the shim, ADR-0009) |

Demon fixtures that point at `work/_dev/plane` are rewritten to `tmp_path` fixtures.

## 4. Golden parity

Only the database schema is compared with a recorded golden: `tests/storage/test_schema_parity.py` checks migration 1 against `tests/storage/golden_schema_v1.json`.

The end-to-end output parity test planned here (register, ask and reply, ticket raise and accept, task plan and gate, sync, compared with demon outputs after normalising ids and timestamps) was not built. No demon outputs were recorded, so behavioural parity with the demon plane is not verified by comparison.

## 5. Demon-specific items and how they are generalised

| item (demon) | location | agentplane treatment |
|---|---|---|
| default state dir `work/_dev/plane` | `cli.py`, `store.resolve_state_dir` | `<repo>/.agentplane` per project (K5) |
| `AGENT_PLANE_DIR` env var | `store.ENV_STATE_DIR` | kept unchanged. Renaming would break every existing hook, so it stays until a deliberate, versioned change |
| `AGENT_PLANE_AGENT_ID` env var | `adapters.py:151, :312`; `talk.ENV_AGENT_ID` | kept unchanged (the identity variable the runtimes already set) |
| `DEMON_AGENT_ID` env var | `adapters.py:152`; `mcp_server.py:964` (extra identity env var) | dropped, not renamed. Nothing new reads it |
| master ids `{"human", "master", "dev-mcp-agent"}` | `workflow.MASTER_IDS` | no id list: the human or a tier `master` agent (`services/roles.py`) |
| tool names `demon_plane_*` | `mcp_server.py` schemas and dispatch | renamed `plane_*` |
| server name `demon-dev`, version `1.2.0` | `mcp_server.py` | `agentplane`, version from package |
| `monitor_bg_jobs_file` setting and `_load_bg_jobs_state` | `controller.py`, `monitor.py` | `BackgroundJobs` port in `services/ports.py` (fix 9), with no implementation; nothing reads the setting |
| `controller_locks_file`, `controller_knowledge_dir` settings | `store.DEFAULT_SETTINGS` | setting names kept with an empty default; nothing reads them (**not ported**) |
| `qa_agent` default `qa-agent`, `knowledge_agent` default `knowledge-agent` | `store.DEFAULT_SETTINGS` | built-in agent ids removed: agentplane sets a value per project, no default |
| `cursor_subagent_models`, `agy_subagent_models` | `store.DEFAULT_SETTINGS` | setting names kept; nothing reads them |
| bootstrap prompt text mentioning `scripts/agent_hub.py`, `scripts/knowledge_hub.py`, `scripts/agent_plane_cli.py` | `controller.py` (`build_bootstrap_prompt`) | **not ported**; `agentplane join` prints a new prompt with `agentplane` commands |
| `.mcp.json` root path | `mcp_server.py` `_make_master` | `runtimes/client_config.py` writes it in each repository |
| transcript globs `.cursor/…`, `.claude/projects/…`, `.gemini/antigravity/…` | `knowledge.transcript_paths` | **not ported** |
| `grok-bot` default agent id, `nori` brief format | `cli.py`, `grok_brief.py` | not ported |
| `context_hub` curation check | `improver.register_context_curation_check`, `mcp_server._context_check_for_improver` | not ported |
| agent hub mirror | `mcp_server._mirror_plane_registration`, `_sync_plane_from_hub` | not ported |
| broad `except` clauses: 14 in the ported code (11 in `src/agent_plane`, 3 in `scripts/mcp_server.py`), 8 of them `pass`-only | throughout | not ported as-is (K7). Each `except` names its exception type and logs; no silent `pass`. Each site is listed and re-checked in the PR that ports its module |
| "demon" in docstrings and help text | throughout | removed |

## 6. Behaviour changes (planned; each is confirmed in its PR)

1. Tool names `demon_plane_*` become `plane_*`. Clients must update their tool names.
2. The default state directory moves from `work/_dev/plane` to `<repo>/.agentplane`.
3. Storage uses versioned migrations. Migration 1 is the exact current schema. An existing database must open without changes.
4. `DEMON_AGENT_ID` is no longer read or set. `AGENT_PLANE_AGENT_ID` and `AGENT_PLANE_DIR` are unchanged.
5. The agent-hub mirror, the context-hub checks and the Grok brief are not present in agentplane.
6. Ticket `tkt_9c8485d4b6` fixes a bug in the source: an asker's settling reply (answered, done or declined) must close the thread. The source behaviour (reopen) is not reproduced.
7. Ticket `tkt_11df7bb9a9` fixes a bug in the source: the `deaf` rule measures listener-down time instead of agent quiet time, and never alerts an agent about itself.
8. `qa_agent` and `knowledge_agent` have no built-in default ids. `controller_locks_file`, `controller_knowledge_dir` and `monitor_bg_jobs_file` default to empty (disabled).
9. Broad `except` clauses are narrowed and logged, so some errors that the source swallowed will now surface.
10. Storage repositories do not validate input. Validation of agent ids and tiers, setting values, and session ids moves to the services layer (PR-3), so the storage layer stays a plain data layer. Storage also never reads the environment: the state directory is passed in explicitly (K14).

## 7. Risks (from plan_v1)

- The live demon plane keeps running on the agentplane state directory, so the new code must not open or migrate `plane.db` until the switch after v0.1.
- Versioned migrations can drift from the current schema. Mitigation: migration 1 is checked against a schema diff of a database made by the demon code.
- `mypy --strict` on dict-heavy payloads needs TypedDicts or dataclasses at the domain boundary.
- IDE hooks (Cursor, Antigravity, Claude Code) can only be exercised live in those IDEs. Tests use recorded payloads.
- SQLite WAL plus listener processes plus cursors: locking and transaction boundaries must stay the same.

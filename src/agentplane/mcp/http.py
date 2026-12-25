"""MCP over HTTP JSON-RPC 2.0 handler (``POST /mcp/{project}``, docs/design/mcp.md)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from agentplane import __version__
from agentplane.api.errors import (
    AckRequiredError,
    ApiError,
    ForbiddenError,
    ProjectMismatchError,
    ProjectRequiredError,
    UnauthorizedError,
)
from agentplane.api.goal_body import goal_arguments, goal_status
from agentplane.api.plan_body import plan_arguments
from agentplane.cli.project import (
    ResolvedProject,
    default_config_path,
    get_project,
    knowledge_store,
    resolve_project,
)
from agentplane.domain.bus import is_reserved_event
from agentplane.domain.talk import HUMAN
from agentplane.embeddings import query_provider
from agentplane.embeddings.host import LOCK_NAME, loads_local_model, model_slot
from agentplane.mcp.tools import MCP_TOOLS
from agentplane.services import bus, controller, monitor
from agentplane.services import index as index_service
from agentplane.services.activity import record_activity
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.services.context import pack
from agentplane.services.knowledge import suggestion_error
from agentplane.services.ports import (
    BackgroundJobs,
    KnowledgeSink,
    ListenerHealth,
    ListenerHealthFactory,
    SuggestionSink,
)
from agentplane.services.roles import is_moderator
from agentplane.services.talk import Talk
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import read_connection, write_connection
from agentplane.storage.migrations import MigrationCopyError, NewerDatabaseError, OlderDatabaseError
from agentplane.storage.repositories import agents as agents_repo

__all__ = ["MCP_TOOLS", "McpHttpHandler"]

_SEARCH_DEFAULT = 10
_SEARCH_MAX = 50
_NO_INDEX = (
    "No search index for this repository: run `agentplane index` to build one. "
    "Until then, find code with grep and by reading files."
)
_NO_HITS = "No match. Try the words the code uses, or run `agentplane index` to refresh the index."


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_err(
    req_id: Any, code: int, message: str, *, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


class McpHttpHandler:
    """Handles ``POST /mcp/{project}`` JSON-RPC 2.0 requests with strict project binding."""

    def __init__(
        self,
        *,
        config_path: Path | None = None,
        clock: Clock | None = None,
        knowledge: KnowledgeSink | None = None,
        listeners: ListenerHealthFactory | None = None,
        background_jobs: BackgroundJobs | None = None,
        version: str = __version__,
    ) -> None:
        self._config_path = config_path
        self._clock = clock or utc_now
        self._knowledge = knowledge
        self._listeners = listeners
        self._background_jobs = background_jobs
        self._version = version

    def _listener_health(self, state_dir: Path) -> ListenerHealth | None:
        return None if self._listeners is None else self._listeners(state_dir)

    def _sink(self, resolved: ResolvedProject) -> KnowledgeSink:
        if self._knowledge is not None:
            return self._knowledge
        return knowledge_store(resolved.repo_path, resolved.state_dir, clock=self._clock)

    def handle_http(
        self,
        project_id: str | None,
        payload: Mapping[str, Any],
        *,
        agent_id: str | None = None,
    ) -> tuple[int, dict[str, Any] | None]:
        """Process one JSON-RPC 2.0 request or notification for ``/mcp/{project_id}``."""
        if not project_id:
            raise ProjectRequiredError(
                "project is required in the MCP path: use /mcp/{project}",
                details={"expected_path": "/mcp/{project}"},
            )
        rec = get_project(project_id, self._config_path)
        resolved = resolve_project(project_arg=rec.id, env={}, config_path=self._config_path)

        raw_method = payload.get("method")
        if "id" not in payload and isinstance(raw_method, str) and raw_method:
            return 202, None

        req_id = payload.get("id")
        method = str(raw_method or "")
        params = payload.get("params")
        params_map = params if isinstance(params, Mapping) else {}

        if method == "initialize":
            return 200, _jsonrpc_ok(
                req_id,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agentplane", "version": self._version},
                    "project": resolved.to_meta(),
                },
            )
        if method == "tools/list":
            return 200, _jsonrpc_ok(req_id, {"tools": list(MCP_TOOLS)})

        if method == "tools/call":
            try:
                return self._handle_tool_call(req_id, resolved, params_map, header_agent=agent_id)
            except (NewerDatabaseError, OlderDatabaseError) as exc:
                # Refused before the tool writes anything.
                return 200, _jsonrpc_err(req_id, -32602, str(exc))
            except MigrationCopyError as exc:
                return 200, _jsonrpc_err(req_id, -32602, f"upgrade_failed: {exc}")

        return 200, _jsonrpc_err(req_id, -32601, f"method not found: {method}")

    def _handle_tool_call(
        self,
        req_id: Any,
        resolved: ResolvedProject,
        params: Mapping[str, Any],
        *,
        header_agent: str | None,
    ) -> tuple[int, dict[str, Any]]:
        name = str(params.get("name") or "")
        args = params.get("arguments")
        args_map = dict(args) if isinstance(args, Mapping) else {}

        explicit_project = args_map.get("project_id")
        if explicit_project and str(explicit_project) != resolved.id:
            raise ProjectMismatchError(
                f"tool call project_id {explicit_project!r} mismatches bound {resolved.id!r}",
                details={"bound_project": resolved.id, "requested_project": str(explicit_project)},
            )

        declared = str(args_map.get("agent_id") or "").strip()
        bound = str(header_agent or "").strip()
        if declared and bound and declared != bound:
            raise ForbiddenError(f"agent_id {declared!r} contradicts the session agent {bound!r}")
        actor = declared or bound
        if not actor:
            raise UnauthorizedError("agent identity is required for MCP tool calls")

        if actor == HUMAN:
            raise ForbiddenError("an MCP call cannot act as 'human'; use the dashboard")

        with read_connection(resolved.state_dir, allow_older=True) as conn:
            if agents_repo.get_agent(conn, actor) is None:
                raise UnauthorizedError(
                    f"agent {actor!r} is not registered in project {resolved.id!r}"
                )

        try:
            result = self._dispatch_tool(name, args_map, resolved, actor)
        except ApiError:
            raise
        except (NewerDatabaseError, OlderDatabaseError) as exc:
            return 200, _jsonrpc_err(req_id, -32602, str(exc))
        except MigrationCopyError as exc:
            # Same JSON-RPC error as the CLI and REST: the upgrade did not start, nothing changed.
            return 200, _jsonrpc_err(req_id, -32602, f"upgrade_failed: {exc}")
        except (KeyError, PermissionError, ValueError) as exc:
            return 200, _jsonrpc_err(req_id, -32602, str(exc))
        record_activity(resolved.state_dir, actor, clock=self._clock)

        delta = WorkflowEngine(
            resolved.state_dir, clock=self._clock, knowledge=self._sink(resolved)
        ).sync_agent(actor, advance_cursor=False, limit=10)

        envelope = {
            "project": resolved.to_meta(),
            "result": result,
            "_plane_delta": {
                "agent_id": actor,
                "unread_count": delta["unread_count"],
                "events": delta["events"],
                "actionable_tasks": delta["actionable_tasks"],
                "pending_gates": delta["pending_gates"],
            },
        }
        return 200, _jsonrpc_ok(
            req_id,
            {"content": [{"type": "text", "text": json.dumps(envelope, ensure_ascii=False)}]},
        )

    def _dispatch_tool(
        self,
        name: str,
        args: dict[str, Any],
        resolved: ResolvedProject,
        actor: str,
    ) -> Any:
        sdir = resolved.state_dir
        action = str(args.get("action") or "")
        sink = self._sink(resolved)
        talk_svc = Talk(sdir, knowledge=sink, clock=self._clock)
        ticket_svc = TicketDesk(
            sdir,
            knowledge=sink,
            clock=self._clock,
            repo_path=resolved.repo_path,
        )
        wf_svc = WorkflowEngine(sdir, clock=self._clock, knowledge=sink)

        if name == "plane_ask":
            if action == "ask":
                return talk_svc.ask(
                    actor,
                    str(args.get("to_agent") or ""),
                    str(args.get("question") or ""),
                    options=list(args["options"]) if args.get("options") else None,
                    kind="order" if args.get("order") else "ask",
                )
            if action == "reply":
                if not args.get("status") or not str(args.get("body") or "").strip():
                    raise AckRequiredError("reply requires both status and body")
                if args.get("status") == "working" and args.get("eta_minutes") is None:
                    raise AckRequiredError("working reply requires eta_minutes")
                return talk_svc.reply(
                    str(args.get("thread_id") or ""),
                    actor,
                    status=str(args["status"]),
                    body=str(args["body"]),
                    eta_minutes=float(args["eta_minutes"])
                    if args.get("eta_minutes") is not None
                    else None,
                    choice=args.get("choice"),
                )
            if action == "list":
                return talk_svc.list(agent_id=args.get("target_agent") or actor)
            if action == "close":
                return talk_svc.close(
                    str(args.get("thread_id") or ""), actor, note=str(args.get("note") or "")
                )

        if name == "plane_ticket":
            if action == "list":
                return ticket_svc.list(state=args.get("state"), owner=args.get("owner"))
            if action == "raise_concern":
                return ticket_svc.raise_concern(
                    actor,
                    str(args.get("title") or ""),
                    body=str(args.get("body") or ""),
                    module=args.get("module"),
                    evidence=list(args.get("evidence") or []),
                )
            if action == "unassign":
                return ticket_svc.unassign(
                    str(args.get("ticket_id") or ""), actor, note=str(args.get("note") or "")
                )
            if action == "defer":
                return ticket_svc.defer(
                    str(args.get("ticket_id") or ""), actor, reason=str(args.get("reason") or "")
                )

        if name == "plane_task":
            if action == "create_goal":
                return wf_svc.create_goal(created_by=actor, **goal_arguments(args))
            if action == "list_goals":
                return wf_svc.list_goals(status=goal_status(args.get("status")))
            if action == "list":
                return wf_svc.list_tasks(state=args.get("state"), assignee=args.get("assignee"))
            if action == "board":
                return wf_svc.board_snapshot()
            if action == "submit_plan":
                return wf_svc.submit_plan(
                    str(args.get("task_id") or ""),
                    actor,
                    repo_root=resolved.repo_path,
                    **plan_arguments(args),
                )

        if name == "plane_bus":
            if action == "sync":
                return wf_svc.sync_agent(actor, advance_cursor=bool(args.get("advance", False)))
            if action == "publish":
                now = iso(self._clock())
                channel = str(args.get("channel") or "chat")
                kind = str(args.get("kind") or "chat.note")
                to_agent = str(args.get("to_agent") or "all")
                wake = bool(args.get("wake", False))
                if is_reserved_event(channel, kind):
                    raise ForbiddenError(
                        "gate, system and task events are emitted by the plane only"
                    )
                with write_connection(sdir) as conn:
                    if (
                        wake
                        and to_agent == "all"
                        and actor != "human"
                        and not is_moderator(conn, actor)
                    ):
                        raise ForbiddenError(
                            "only a human or a master can mark a broadcast to wake"
                        )
                    return bus.publish(
                        conn,
                        channel=channel,
                        from_agent=actor,
                        to_agent=to_agent,
                        kind=kind,
                        summary=str(args.get("summary") or ""),
                        now=now,
                        payload={"wake": True} if wake else None,
                    )

        if name == "plane_health":
            return controller.status(
                sdir,
                clock=self._clock,
                listener_health=self._listener_health(sdir),
                background_jobs=self._background_jobs,
            )
        if name == "plane_master" and action == "status":
            return monitor.status(
                state_dir=sdir,
                clock=self._clock,
                listener_health=self._listener_health(sdir),
                background_jobs=self._background_jobs,
            )

        if name == "plane_knowledge" and action == "propose":
            # Refuse a suggestion that cannot be saved, and say which field is missing.
            missing = suggestion_error(args)
            if missing is not None:
                raise ValueError(missing)
            now = iso(self._clock())
            outcome: str = "not_saved"
            with write_connection(sdir) as conn:
                event = bus.publish(
                    conn,
                    channel="knowledge",
                    from_agent=actor,
                    to_agent="all",
                    kind="knowledge.proposed",
                    summary=str(args.get("title") or ""),
                    now=now,
                    payload={"summary": str(args.get("summary") or "")},
                )
                sink = self._sink(resolved)
                if isinstance(sink, SuggestionSink):
                    outcome = sink.suggest(
                        conn,
                        source="mcp",
                        ref_id=f"event-{event['seq']}",
                        author=actor,
                        title=str(args["title"]),
                        summary=str(args["summary"]),
                        kind_hint=str(args.get("kind") or "gotcha"),
                        evidence=[str(item) for item in args["evidence"]],
                        now=now,
                    )
            if outcome == "not_saved":
                # The bus event above is kept; the caller hears that the candidate was not.
                raise ValueError("candidate not_saved: the suggestion could not be written")
            return {**event, "candidate": outcome}

        if name == "plane_search":
            limit = args.get("limit")
            return self._search(
                resolved.repo_path,
                str(args.get("query") or ""),
                module=str(args.get("module") or ""),
                limit=max(1, min(limit, _SEARCH_MAX)) if type(limit) is int else _SEARCH_DEFAULT,
            )

        if name == "plane_context":
            budget_raw = args.get("budget", 4000)
            budget = int(budget_raw) if isinstance(budget_raw, int) else 4000
            built = pack(
                actor,
                module=str(args["module"]) if args.get("module") else None,
                role=str(args["role"]) if args.get("role") else None,
                task=str(args["task"]) if args.get("task") else None,
                budget=budget,
                root=resolved.repo_path,
                state_dir=sdir,
            )
            return {"text": built.text, "tokens": built.tokens, "omitted": list(built.omitted)}

        raise ValueError(f"unsupported tool/action: {name}.{action}")

    def _search(self, repo: Path, query: str, *, module: str, limit: int) -> dict[str, Any]:
        """Hits from the repository index. Without an index nothing is created; a note says so.

        Only a loopback model is ever asked to embed the query: a remote endpoint is
        configured by command line flags, which an MCP call does not have.
        """
        if not query.strip():
            raise ValueError("plane_search requires query")
        state_dir = repo / ".agentplane"
        found: dict[str, Any] = {"query": query, "hits": [], "indexed": False, "provider": "none"}
        if not (state_dir / "index.db").is_file():
            return {**found, "note": _NO_INDEX}
        try:
            provider = query_provider(index_service.stored_providers(state_dir))
            local = provider is not None and loads_local_model(provider.name)
            lock_path = (self._config_path or default_config_path()).parent / LOCK_NAME
            with model_slot(lock_path) if local else nullcontext(True) as free:
                if not free:
                    provider = None
                hits = index_service.search(
                    state_dir, query, provider=provider, module=module, limit=limit
                )
        except sqlite3.Error as exc:
            raise ValueError(
                f"the search index could not be read: {exc}; run `agentplane index`"
            ) from exc
        found.update(indexed=True, hits=[hit.as_dict() for hit in hits])
        if provider is not None:
            found["provider"] = provider.name
        if not hits:
            found["note"] = _NO_HITS
        return found

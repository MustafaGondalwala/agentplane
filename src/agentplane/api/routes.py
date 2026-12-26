"""REST /v1 router mapping HTTP endpoints to agentplane services (docs/design/api.md)."""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentplane import __version__
from agentplane.api.errors import (
    AckRequiredError,
    ApiError,
    ConflictError,
    ForbiddenError,
    InvalidStatusError,
    InvalidTransitionError,
    NotFoundError,
    RateLimitedError,
    SchemaNewerError,
    SchemaOlderError,
    UpgradeFailedError,
)
from agentplane.api.goal_body import goal_arguments, goal_status
from agentplane.api.plan_body import plan_arguments
from agentplane.cli.join import join_payload
from agentplane.cli.project import (
    ProjectIdInUseError,
    ProjectRecord,
    ResolvedProject,
    add_project,
    get_project,
    knowledge_store,
    list_projects,
    modules_toml_text,
    resolve_project,
)
from agentplane.domain.protected import BUILT_IN_KINDS
from agentplane.domain.talk import HUMAN
from agentplane.services import attachments, bus, controller, master_gate, monitor, roster, usage
from agentplane.services.activity import record_activity
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.services.context import pack as context_pack
from agentplane.services.dispatch import DispatchService
from agentplane.services.home import home_overview
from agentplane.services.knowledge import read_bank
from agentplane.services.lesson_page import lesson_page
from agentplane.services.lesson_queue import LessonQueue
from agentplane.services.ports import (
    BackgroundJobs,
    KnowledgeSink,
    ListenerHealth,
    ListenerHealthFactory,
)
from agentplane.services.pulls import PullService
from agentplane.services.roles import (
    HumanVia,
    change_setting,
    grant_tier,
    register_agent,
)
from agentplane.services.session_binding import recent_name_clash
from agentplane.services.talk import Talk
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import database_file, read_connection, write_connection
from agentplane.storage.migrations import MigrationCopyError, NewerDatabaseError, OlderDatabaseError
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import settings as settings_repo

__all__ = ["ApiRouter", "RouteResponse"]

log = logging.getLogger(__name__)
_SECRET_KEY_PARTS = ("token", "secret", "password", "api_key")
_DECLARED_AGENT_STATUSES = ("idle", "busy", "blocked")
# Body fields that name the caller. Only a dashboard session may put ``human`` in them.
_CALLER_KEYS = ("actor", "author", "from_agent", "reviewer", "created_by", "assigned_by", "by")
# Routes whose ``reviewer`` names the reviewer being set, not the caller.
_REVIEWER_IS_NOT_CALLER = (["actions", "assign"], ["actions", "reassign"])


@dataclass(frozen=True, slots=True)
class RouteResponse:
    """Structured JSON response returned by ``ApiRouter.handle``."""

    status: int
    body: dict[str, Any]
    headers: dict[str, str] | None = None


def _health_project(rec: ProjectRecord) -> dict[str, Any]:
    """One health row. An unreadable state folder is named and does not fail the answer."""
    row: dict[str, Any] = {
        "id": rec.id,
        "name": rec.name,
        "db_exists": False,
        "unreadable": False,
    }
    try:
        next(rec.state_dir.iterdir(), None)
        row["db_exists"] = database_file(rec.state_dir).is_file()
    except FileNotFoundError:
        return row
    except OSError:
        row["unreadable"] = True
    return row


def _translate_service_error(exc: Exception) -> ApiError:
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, NewerDatabaseError):
        return SchemaNewerError(str(exc), details={"found": exc.found, "program": exc.program})
    if isinstance(exc, OlderDatabaseError):
        return SchemaOlderError(str(exc), details={"found": exc.found, "program": exc.program})
    if isinstance(exc, MigrationCopyError):
        return UpgradeFailedError(str(exc))
    if isinstance(exc, KeyError):
        return NotFoundError(str(exc.args[0] if exc.args else exc))
    if isinstance(exc, PermissionError):
        return ForbiddenError(str(exc))
    if isinstance(exc, controller.RateLimitedError):
        return RateLimitedError(str(exc))
    if isinstance(exc, ValueError):
        msg = str(exc)
        lowered = msg.lower()
        if "eta_minutes" in lowered or ("status" in lowered and "body" in lowered):
            return AckRequiredError(msg)
        if "status" in lowered:
            return InvalidStatusError(msg, details={"allowed": list(_DECLARED_AGENT_STATUSES)})
        return InvalidTransitionError(msg)
    return ApiError("internal server error")


# The task list shows every match up to this many rows, then says it was cut (T-66).
TASK_LIST_LIMIT = 1000


def _clamp_limit(query: Mapping[str, list[str]], default: int = 50, cap: int = 200) -> int:
    raw = (query.get("limit") or [str(default)])[0]
    try:
        return max(1, min(cap, int(raw)))
    except ValueError:
        return default


def _first_qs(query: Mapping[str, list[str]], key: str) -> str | None:
    vals = query.get(key)
    return vals[0] if vals else None


class ApiRouter:
    """Dispatches authenticated ``/v1/...`` requests to the layered services."""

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
        self._started_at = self._clock()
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

    def resolve_project_for_route(self, project_id: str) -> ResolvedProject:
        """Resolve a project id from the registry for a ``/v1/projects/{id}/...`` route."""
        rec = get_project(project_id, self._config_path)
        return resolve_project(project_arg=rec.id, env={}, config_path=self._config_path)

    def handle(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, list[str]] | None = None,
        body: Mapping[str, Any] | None = None,
        auth: str | None = None,
    ) -> RouteResponse:
        """Route one ``/v1/...`` request and wrap service exceptions into ``ApiError``.

        ``auth`` is how ``AuthManager.authenticate`` let the caller in. Only
        ``"session"`` is the human: any other caller is refused human-only routes
        and the ``human`` identity.
        """
        qs = query or {}
        payload = dict(body or {})
        parts = [p for p in path.split("/") if p]
        upper = method.upper()

        if auth != "session":
            _refuse_human_claim(parts, payload)

        if parts == ["v1", "health"] and upper == "GET":
            return self._health()
        if parts == ["v1", "projects"]:
            if upper == "GET":
                records = list_projects(self._config_path)
                overview = home_overview(
                    [(rec.id, rec.name, rec.state_dir) for rec in records],
                    listener_health_for=self._listener_health,
                    background_jobs=self._background_jobs,
                    clock=self._clock,
                )
                # Each project keeps its summary and its counts; the lists are top-level.
                projects = [
                    {**rec.to_summary(), **row}
                    for rec, row in zip(records, overview["projects"], strict=True)
                ]
                return RouteResponse(
                    200,
                    {
                        "projects": projects,
                        "project": None,
                        "attention": overview["attention"],
                        "not_for_you": overview["not_for_you"],
                        "in_progress": overview["in_progress"],
                        "stuck": overview["stuck"],
                        "not_started": overview["not_started"],
                        "coordination": overview["coordination"],
                        "as_of": overview["as_of"],
                    },
                )
            if upper == "POST":
                return self._register_project(payload)

        if len(parts) >= 3 and parts[0] == "v1" and parts[1] == "projects":
            pid = parts[2]
            resolved = self.resolve_project_for_route(pid)
            tail = parts[3:]
            if not tail and upper == "GET":
                rec = get_project(pid, self._config_path)
                return RouteResponse(
                    200, {"project": resolved.to_meta(), "record": rec.to_summary()}
                )
            try:
                result = self._dispatch_project(resolved, upper, tail, qs, payload, auth)
                if auth != "session":
                    for caller in _callers(tail, payload):
                        record_activity(resolved.state_dir, caller, clock=self._clock)
                return RouteResponse(200, {"project": resolved.to_meta(), **result})
            except Exception as exc:
                err = _translate_service_error(exc)
                if err.http_status == 500:
                    log.exception("unhandled error in %s %s", upper, path)
                raise err from exc

        raise NotFoundError(f"unknown route: {upper} {path}")

    def _health(self) -> RouteResponse:
        uptime_s = max(0.0, (self._clock() - self._started_at).total_seconds())
        projects = [_health_project(rec) for rec in list_projects(self._config_path)]
        return RouteResponse(
            200,
            {
                "status": "ok",
                "version": self._version,
                "uptime_seconds": round(uptime_s, 1),
                "projects": projects,
                "project": None,
            },
        )

    def _register_project(self, payload: Mapping[str, Any]) -> RouteResponse:
        repo_path = str(payload.get("repo_path") or "").strip()
        if not repo_path:
            raise InvalidTransitionError("repo_path is required")
        try:
            rec = add_project(
                repo_path,
                project_id=str(payload["project_id"]) if payload.get("project_id") else None,
                name=str(payload["name"]) if payload.get("name") else None,
                config_path=self._config_path,
            )
        except ProjectIdInUseError as exc:
            raise ConflictError(str(exc)) from exc
        except ValueError as exc:
            raise InvalidTransitionError(str(exc)) from exc
        if database_file(rec.state_dir).exists():
            now = iso(self._clock())
            with write_connection(rec.state_dir) as conn:
                bus.publish(
                    conn,
                    channel="system",
                    from_agent=str(payload.get("actor") or "daemon"),
                    to_agent="all",
                    kind="project.registered",
                    summary=f"Project registered: {rec.name} ({rec.id})",
                    now=now,
                    payload=rec.to_summary(),
                )
        return RouteResponse(
            201,
            {
                "record": rec.to_summary(),
                "project": {"id": rec.id, "name": rec.name, "source": "registry"},
            },
        )

    def _dispatch_project(
        self,
        resolved: ResolvedProject,
        method: str,
        tail: list[str],
        qs: Mapping[str, list[str]],
        body: dict[str, Any],
        auth: str | None,
    ) -> dict[str, Any]:
        sdir = resolved.state_dir
        sink = self._sink(resolved)
        talk_svc = Talk(sdir, knowledge=sink, clock=self._clock)
        ticket_svc = TicketDesk(
            sdir, knowledge=sink, clock=self._clock, repo_path=resolved.repo_path
        )
        wf_svc = WorkflowEngine(sdir, clock=self._clock, knowledge=sink)

        routes: list[tuple[str, int, Callable[[], dict[str, Any]]]] = []
        del routes

        if tail == ["join"] and method == "GET":
            return self._join(resolved, qs)
        if tail == ["agents"]:
            return self._handle_agents(resolved, method, body, auth)
        if tail == ["agents", "actions", "remove-old"] and method == "POST":
            return {
                "removal": roster.remove_old_agents(
                    sdir,
                    actor=_caller(body, "actor", auth),
                    human_via=_human_via(auth),
                    listener_health=self._listener_health(sdir),
                    clock=self._clock,
                )
            }
        if (
            len(tail) == 4
            and tail[0] == "agents"
            and tail[2:] == ["actions", "remove"]
            and method == "POST"
        ):
            return {
                "removal": roster.remove_agent(
                    sdir,
                    tail[1],
                    actor=_caller(body, "actor", auth),
                    human_via=_human_via(auth),
                    listener_health=self._listener_health(sdir),
                    clock=self._clock,
                )
            }
        if (
            len(tail) == 4
            and tail[0] == "agents"
            and tail[2:] == ["actions", "heartbeat"]
            and method == "POST"
        ):
            status_val = str(body.get("status") or "")
            if status_val not in _DECLARED_AGENT_STATUSES:
                raise InvalidStatusError(
                    f"declared status must be one of {_DECLARED_AGENT_STATUSES}",
                    details={"allowed": list(_DECLARED_AGENT_STATUSES)},
                )
            return {
                "agent": talk_svc.post_status(tail[1], status_val, note=str(body.get("note") or ""))
            }

        if (
            len(tail) == 4
            and tail[0] == "agents"
            and tail[2:] == ["actions", "sync"]
            and method == "POST"
        ):
            advance = body.get("advance", False)
            if not isinstance(advance, bool):
                raise InvalidTransitionError("advance must be true or false")
            _require_agent(sdir, tail[1])
            return wf_svc.sync_agent(tail[1], advance_cursor=advance)

        if (
            len(tail) == 4
            and tail[0] == "agents"
            and tail[2:] == ["actions", "grant"]
            and method == "POST"
        ):
            with write_connection(sdir) as conn:
                return {
                    "agent": grant_tier(
                        conn,
                        tail[1],
                        str(body.get("tier") or ""),
                        human_via=_human_via(auth),
                        now=iso(self._clock()),
                    )
                }

        if tail == ["threads"]:
            if method == "GET":
                limit = _clamp_limit(qs)
                items = talk_svc.list(
                    agent_id=_first_qs(qs, "agent"), status=_first_qs(qs, "status"), limit=limit
                )
                return {"threads": items, "next": None}
            if method == "POST":
                th = talk_svc.ask(
                    str(body.get("from_agent") or ""),
                    str(body.get("to_agent") or ""),
                    str(body.get("question") or ""),
                    options=list(body["options"]) if body.get("options") else None,
                    kind="order" if body.get("order") else str(body.get("kind") or "ask"),
                    deadline_minutes=float(body.get("deadline_minutes") or 30),
                    ref_id=body.get("ref_id"),
                )
                return {"thread": th}

        if len(tail) >= 2 and tail[0] == "threads":
            tid = tail[1]
            if len(tail) == 2 and method == "GET":
                return {"thread": talk_svc.show(tid)}
            if len(tail) == 3 and tail[2] == "replies" and method == "POST":
                if not body.get("status") or not str(body.get("body") or "").strip():
                    raise AckRequiredError("reply requires both status and body")
                if body.get("status") == "working" and body.get("eta_minutes") is None:
                    raise AckRequiredError("working reply requires eta_minutes")
                return {
                    "thread": talk_svc.reply(
                        tid,
                        str(body.get("author") or ""),
                        status=str(body.get("status")),
                        body=str(body.get("body")),
                        eta_minutes=float(body["eta_minutes"])
                        if body.get("eta_minutes") is not None
                        else None,
                        choice=body.get("choice"),
                    )
                }
            if len(tail) == 4 and tail[2] == "actions" and method == "POST":
                if tail[3] == "close":
                    return {
                        "thread": talk_svc.close(
                            tid, str(body.get("actor") or ""), note=str(body.get("note") or "")
                        )
                    }
                if tail[3] == "extend":
                    return {
                        "thread": talk_svc.extend(
                            tid,
                            str(body.get("actor") or ""),
                            extra_minutes=float(body.get("extra_minutes") or 30),
                            note=str(body.get("note") or ""),
                        )
                    }

        if tail == ["knowledge"] and method == "GET":
            return read_bank(resolved.repo_path, limit=_clamp_limit(qs))
        if tail[0] == "lessons":
            return self._handle_lessons(resolved, method, tail, body, auth)
        if tail[0] == "tickets":
            return self._handle_tickets(ticket_svc, method, tail, qs, body)
        if tail[0] == "work":
            return self._handle_work(resolved, method, tail, qs, body)
        if tail == ["goals"]:
            return self._handle_goals(wf_svc, method, qs, body, auth)
        if tail[0] == "tasks":
            return self._handle_tasks(wf_svc, resolved.repo_path, method, tail, qs, body, auth)
        if tail[0] == "gates":
            return self._handle_gates(wf_svc, method, tail, qs, body, auth)
        if tail == ["settings"]:
            return self._handle_settings(sdir, method, body, auth)
        if tail == ["usage"] and method == "GET":
            raw = _first_qs(qs, "days") or "7"
            days = int(raw) if raw.isdigit() else 7
            return {"usage": usage.report(sdir, days=days, clock=self._clock)}
        if tail == ["health"] and method == "GET":
            return {
                "health": controller.status(
                    sdir,
                    clock=self._clock,
                    listener_health=self._listener_health(sdir),
                    background_jobs=self._background_jobs,
                )
            }
        if tail == ["controller"] and method == "GET":
            found = controller.status(
                sdir,
                clock=self._clock,
                listener_health=self._listener_health(sdir),
                background_jobs=self._background_jobs,
            )
            return {"controller": {**found, "agents": self._with_clashes(sdir, found["agents"])}}
        if len(tail) == 3 and tail[:2] == ["controller", "actions"] and method == "POST":
            if tail[2] != "quarantine":
                return self._handle_agent_action(sdir, tail[2], body, auth)
            agent_id = str(body.get("agent_id") or "").strip()
            reason = str(body.get("reason") or "").strip()
            if not agent_id:
                raise InvalidTransitionError("agent_id is required")
            if not reason:
                raise InvalidTransitionError("reason is required")
            actor = _caller(body, "actor", auth)
            return {
                "quarantine": controller.quarantine_agent(
                    sdir, agent_id, reason=reason, actor=actor, clock=self._clock
                )
            }

        raise NotFoundError(f"unknown project route: {method} /{'/'.join(tail)}")

    def _join(self, resolved: ResolvedProject, qs: Mapping[str, list[str]]) -> dict[str, Any]:
        """The text ``agentplane join`` prints for a role, plus that role's context pack.

        The page and a running chat both read this route, so they get the same text as the CLI.
        """
        role = (_first_qs(qs, "role") or "worker").strip()
        module = _first_qs(qs, "module") or None
        payload = join_payload(
            project_id=resolved.id,
            role=role,
            agent_id=_first_qs(qs, "agent") or None,
            module=module,
            state_dir=resolved.state_dir,
        )
        # The pack takes exactly one of module or role: the module when one is given.
        built = context_pack(
            str(payload["agent_id"]),
            module=module,
            role=None if module else role,
            budget=4000,
            root=resolved.repo_path,
            state_dir=resolved.state_dir,
            listener_health=self._listener_health(resolved.state_dir),
        )
        return {
            **payload,
            "context": {
                "text": built.text,
                "tokens": built.tokens,
                "omitted": list(built.omitted),
            },
        }

    def _handle_agent_action(
        self, sdir: Path, action: str, body: dict[str, Any], auth: str | None
    ) -> dict[str, Any]:
        agent_id = str(body.get("agent_id") or "").strip()
        if not agent_id:
            raise InvalidTransitionError("agent_id is required")
        actor = _caller(body, "actor", auth)
        note = str(body.get("note") or body.get("reason") or "").strip()
        if action == "nudge":
            return controller.nudge_agent(sdir, agent_id, actor=actor, clock=self._clock)
        if action == "alert":
            return controller.alert_agent(sdir, agent_id, actor=actor, note=note, clock=self._clock)
        if action == "escalate":
            return controller.escalate_agent(
                sdir,
                agent_id,
                to=str(body.get("to") or ""),
                note=note,
                actor=actor,
                clock=self._clock,
            )
        if action == "release":
            return controller.release_agent(sdir, agent_id, actor=actor, clock=self._clock)
        raise NotFoundError(f"unknown controller action: {action}")

    def _with_clashes(self, sdir: Path, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Mark each listening agent whose name a second chat took in the last day."""
        if not database_file(sdir).exists():
            return rows
        with read_connection(sdir) as conn:
            return [
                {
                    **row,
                    "name_clash_at": recent_name_clash(conn, row["agent_id"], now=self._clock()),
                }
                if row.get("listener") == "up"
                else row
                for row in rows
            ]

    def _handle_agents(
        self, resolved: ResolvedProject, method: str, body: dict[str, Any], auth: str | None
    ) -> dict[str, Any]:
        sdir = resolved.state_dir
        if method == "GET":
            st = monitor.status(
                state_dir=sdir,
                clock=self._clock,
                listener_health=self._listener_health(sdir),
                background_jobs=self._background_jobs,
            )
            return {"agents": self._with_clashes(sdir, st["agents"]), "alerts": st["alerts"]}
        if method == "POST":
            aid = str(body.get("agent_id") or "").strip()
            if not aid:
                raise InvalidTransitionError("agent_id is required")
            now = iso(self._clock())
            with write_connection(sdir) as conn:
                register_agent(
                    conn,
                    agent_id=aid,
                    role=str(body.get("role") or "coding"),
                    tier=str(body.get("tier") or "") or None,
                    parent_agent=body.get("parent_agent") or None,
                    runtime=str(body.get("runtime") or "cli"),
                    session_ref=body.get("session_ref"),
                    status=str(body.get("status") or "idle"),
                    owned_paths=list(body.get("owned_paths") or []),
                    metadata=dict(body.get("metadata") or {}),
                    human_via=_human_via(auth),
                    now=now,
                )
                row = agents_repo.get_agent(conn, aid)
            return {"agent": row}
        raise NotFoundError(f"unsupported method {method} for agents")

    def _handle_work(
        self,
        resolved: ResolvedProject,
        method: str,
        tail: list[str],
        qs: Mapping[str, list[str]],
        body: dict[str, Any],
    ) -> dict[str, Any]:
        svc = DispatchService(
            resolved.state_dir,
            clock=self._clock,
            modules_toml=modules_toml_text(resolved),
            listener_health=self._listener_health(resolved.state_dir),
            knowledge=self._sink(resolved),
        )
        if tail == ["work", "ready"] and method == "GET":
            return {"items": svc.ready(module=_first_qs(qs, "module")), "next": None}
        if tail == ["work"] and method == "POST":
            task_id = str(body.get("task_id") or "").strip()
            if not task_id:
                raise InvalidTransitionError("task_id is required")
            return {"items": svc.materialize(task_id)}
        if len(tail) == 3 and tail[2] == "assign" and method == "POST":
            owner = str(body.get("owner") or "").strip()
            if not owner:
                return {"proposal": svc.propose(tail[1])}
            return {"item": svc.confirm(tail[1], owner, by=str(body.get("actor") or ""))}
        if len(tail) == 3 and tail[2] == "packet" and method == "POST":
            return {
                "packet": svc.packet(
                    tail[1],
                    plane_id=str(body.get("plane_id") or ""),
                    objective=None if body.get("objective") is None else str(body.get("objective")),
                    context_pack=body.get("context_pack")
                    if isinstance(body.get("context_pack"), dict)
                    else None,
                )
            }
        if len(tail) == 3 and tail[2] == "block" and method == "POST":
            return svc.block(
                tail[1],
                by=str(body.get("actor") or body.get("by") or ""),
                reason=str(body.get("reason") or ""),
                planner=None if body.get("planner") is None else str(body.get("planner")),
            )
        if len(tail) == 3 and tail[2] == "close" and method == "POST":
            knowledge = body.get("knowledge")
            if knowledge is not None and not isinstance(knowledge, dict):
                raise InvalidTransitionError("knowledge must be an object")
            return {
                "items": svc.complete(
                    tail[1],
                    by=str(body.get("actor") or body.get("by") or ""),
                    knowledge=knowledge,
                )
            }
        raise NotFoundError(f"unknown work route: {'/'.join(tail)}")

    def _handle_lessons(
        self,
        resolved: ResolvedProject,
        method: str,
        tail: list[str],
        body: dict[str, Any],
        auth: str | None,
    ) -> dict[str, Any]:
        store = knowledge_store(resolved.repo_path, resolved.state_dir, clock=self._clock)
        if tail == ["lessons"] and method == "GET":
            return lesson_page(resolved.state_dir, resolved.repo_path, store, now=self._clock())
        if len(tail) == 3 and tail[1] == "actions" and method == "POST":
            if auth != "session":
                raise ForbiddenError("a lesson decision here needs a dashboard session")
            # A dashboard session is the human, as at a terminal.
            queue = LessonQueue(store, resolved.repo_path, at_terminal=True)
            reason = str(body.get("reason") or "")
            if tail[2] == "undo":
                action_id = str(body.get("action_id") or "")
                return {"action": queue.undo(action_id, by=HUMAN, reason=reason)}
            decide = {"keep": queue.keep, "drop": queue.drop}.get(tail[2])
            if decide is not None:
                target, rule = str(body.get("id") or ""), str(body.get("rule") or "")
                return {"action": decide(target, by=HUMAN, rule=rule, reason=reason)}
        raise NotFoundError(f"unknown lessons route: {method} /{'/'.join(tail)}")

    def _handle_tickets(
        self,
        svc: TicketDesk,
        method: str,
        tail: list[str],
        qs: Mapping[str, list[str]],
        body: dict[str, Any],
    ) -> dict[str, Any]:
        if tail == ["tickets"]:
            if method == "GET":
                return {
                    "tickets": svc.list(
                        state=_first_qs(qs, "state"),
                        owner=_first_qs(qs, "owner"),
                        module=_first_qs(qs, "module"),
                        include_closed=_first_qs(qs, "include_closed") == "true",
                        limit=_clamp_limit(qs),
                    ),
                    "next": None,
                }
            if method == "POST":
                return {
                    "ticket": svc.report(
                        str(body.get("actor") or ""),
                        str(body.get("title") or ""),
                        body=str(body.get("body") or ""),
                        severity=str(body.get("severity") or "minor"),
                        module=body.get("module"),
                        evidence=list(body.get("evidence") or []),
                    )
                }
        if tail == ["tickets", "concerns"] and method == "POST":
            return {
                "concern": svc.raise_concern(
                    str(body.get("actor") or ""),
                    str(body.get("title") or ""),
                    body=str(body.get("body") or ""),
                    module=body.get("module"),
                    evidence=list(body.get("evidence") or []),
                )
            }
        if tail == ["tickets", "concerns"] and method == "GET":
            return {
                "concerns": svc.concerns(status=_first_qs(qs, "status"), limit=_clamp_limit(qs)),
                "next": None,
            }
        if len(tail) == 2 and method == "GET":
            return {"ticket": svc.show(tail[1])}
        if len(tail) == 4 and tail[2] == "actions" and method == "POST":
            tid, action = tail[1], tail[3]
            actor = str(body.get("actor") or "")
            if action == "triage":
                return {
                    "ticket": svc.triage(
                        tid,
                        actor,
                        root_cause=str(body.get("root_cause") or ""),
                        acceptance=list(body.get("acceptance") or []),
                        owner=body.get("owner"),
                        severity=body.get("severity"),
                    )
                }
            if action == "assign":
                return {"ticket": svc.assign(tid, actor, owner=str(body.get("owner") or ""))}
            if action == "start":
                return {
                    "ticket": svc.start(
                        tid,
                        actor,
                        eta_minutes=float(body.get("eta_minutes") or 0),
                        note=str(body.get("note") or ""),
                    )
                }
            if action == "eta":
                return {
                    "ticket": svc.update_eta(
                        tid,
                        actor,
                        eta_minutes=float(body.get("eta_minutes") or 0),
                        note=str(body.get("note") or ""),
                    )
                }
            if action == "fixed":
                knowledge = body.get("knowledge")
                return {
                    "ticket": svc.mark_fixed(
                        tid,
                        actor,
                        note=str(body.get("note") or ""),
                        changed_files=list(body.get("changed_files") or []),
                        knowledge=knowledge if isinstance(knowledge, dict) else None,
                    )
                }
            if action == "verify":
                return {
                    "ticket": svc.verify(
                        tid,
                        actor,
                        passed=bool(body.get("passed")),
                        note=str(body.get("note") or ""),
                    )
                }
            if action == "close":
                return {"ticket": svc.close(tid, actor, note=str(body.get("note") or ""))}
            if action == "reject":
                return {"ticket": svc.reject(tid, actor, reason=str(body.get("reason") or ""))}
            if action == "unassign":
                return {"ticket": svc.unassign(tid, actor, note=str(body.get("note") or ""))}
            if action == "defer":
                return {"ticket": svc.defer(tid, actor, reason=str(body.get("reason") or ""))}
        raise NotFoundError(f"unknown tickets route: {method} /{'/'.join(tail)}")

    def _handle_goals(
        self,
        svc: WorkflowEngine,
        method: str,
        qs: Mapping[str, list[str]],
        body: dict[str, Any],
        auth: str | None,
    ) -> dict[str, Any]:
        if method == "GET":
            status = goal_status(_first_qs(qs, "status"))
            return {"goals": svc.list_goals(status=status), "next": None}
        if method == "POST":
            fields = goal_arguments(body)
            creator = _caller(body, "created_by", auth)
            return {"goal": svc.create_goal(created_by=creator, **fields)}
        raise NotFoundError(f"unknown goals route: {method} /goals")

    def _with_listener_note(self, state_dir: Path, task: dict[str, Any]) -> dict[str, Any]:
        """Append ``(<assignee> is not listening)`` on in-progress tasks when listener is down."""
        if task.get("state") != "in_progress":
            return task
        assignee = str(task.get("assignee") or "").strip()
        if not assignee:
            return task
        health = self._listener_health(state_dir)
        if health is None or str(health.state(assignee).get("health") or "down") == "up":
            return task
        note = f"({assignee} is not listening)"
        next_action = str(task.get("next_action") or "").strip()
        task["next_action"] = f"{next_action} {note}".strip() if next_action else note
        return task

    def _handle_tasks(
        self,
        svc: WorkflowEngine,
        repo_root: Path,
        method: str,
        tail: list[str],
        qs: Mapping[str, list[str]],
        body: dict[str, Any],
        auth: str | None,
    ) -> dict[str, Any]:
        if tail == ["tasks"]:
            if method == "GET":
                limit = _clamp_limit(qs, default=TASK_LIST_LIMIT, cap=TASK_LIST_LIMIT)
                tasks = svc.list_tasks(
                    state=_first_qs(qs, "state"),
                    assignee=_first_qs(qs, "assignee"),
                    goal_id=_first_qs(qs, "goal_id"),
                    limit=limit + 1,
                )
                return {
                    "tasks": [self._with_listener_note(svc.state_dir, t) for t in tasks[:limit]],
                    "next": None,
                    "truncated": len(tasks) > limit,
                }
            if method == "POST":
                return {
                    "task": svc.create_task(
                        str(body.get("title") or ""),
                        str(body.get("description") or ""),
                        for_you=str(body.get("for_you") or ""),
                        role=str(body.get("role") or "coding"),
                        goal_id=body.get("goal_id"),
                        module=body.get("module"),
                        owned_paths=list(body.get("owned_paths") or []),
                        priority=int(body.get("priority") or 2),
                        created_by=_caller(body, "created_by", auth),
                    )
                }
        if len(tail) == 2 and method == "GET":
            task = self._with_listener_note(svc.state_dir, svc.get_task(tail[1]))
            task["usage"] = usage.for_task(svc.state_dir, tail[1], clock=self._clock)
            return {"task": task}
        if len(tail) >= 3 and tail[2] == "files":
            return _handle_files(svc.state_dir, method, tail, body, auth, self._clock)
        if len(tail) >= 3 and tail[2] == "pulls":
            return self._handle_pulls(
                PullService(svc.state_dir, clock=self._clock), method, tail, body, auth
            )
        if len(tail) == 4 and tail[2] == "actions" and method == "POST":
            tid, action = tail[1], tail[3]
            if action == "assign":
                return {
                    "task": svc.assign_task(
                        tid,
                        str(body.get("assignee") or ""),
                        reviewer=body.get("reviewer"),
                        qa_agent=body.get("qa_agent"),
                        assigned_by=body.get("assigned_by"),
                    )
                }
            if action == "submit-plan":
                planned = svc.submit_plan(
                    tid,
                    str(body.get("author") or ""),
                    repo_root=repo_root,
                    **plan_arguments(body),
                )
                if planned.get("gate") is None:
                    errors = planned["validation"]["errors"]
                    raise ApiError(
                        f"plan refused: {'; '.join(errors)}. "
                        "next: fix these, then run task submit-plan again",
                        code="plan_refused",
                        http_status=422,
                        details={"plan_id": planned["plan"]["plan_id"], "errors": errors},
                    )
                return planned
            if action == "submit-work":
                knowledge = body.get("knowledge")
                return svc.submit_work(
                    tid,
                    str(body.get("author") or ""),
                    summary=str(body.get("summary") or ""),
                    changed_files=list(body.get("changed_files") or []),
                    test_summary=str(body.get("test_summary") or ""),
                    knowledge=knowledge if isinstance(knowledge, dict) else None,
                    # Held to the same rules as the folder the command line is run in.
                    folder=Path(str(body["checkout"])) if body.get("checkout") else None,
                )
            if action == "submit-review":
                return svc.submit_review(
                    tid,
                    str(body.get("reviewer") or ""),
                    kind=str(body.get("kind") or "code_review"),
                    verdict=str(body.get("verdict") or ""),
                    summary=str(body.get("summary") or ""),
                    findings=list(body.get("findings") or []),
                    test_results=list(body.get("test_results") or []),
                    head_sha=str(body["head_sha"]) if body.get("head_sha") else None,
                    lesson=None if body.get("lesson") is None else str(body["lesson"]),
                    at=None if body.get("at") is None else str(body["at"]),
                )
            if action == "reassign":
                return {
                    "task": svc.reassign_task(
                        tid,
                        _caller(body, "actor", auth),
                        assignee=body.get("assignee") or None,
                        reviewer=body.get("reviewer") or None,
                        qa_agent=body.get("qa_agent") or None,
                        note=str(body.get("note") or ""),
                    )
                }
            if action == "block":
                return {
                    "task": svc.block_task(
                        tid, str(body.get("reason") or ""), actor=_caller(body, "actor", auth)
                    )
                }
            if action == "unblock":
                return {
                    "task": svc.unblock_task(
                        tid,
                        actor=_caller(body, "actor", auth),
                        target_state=body.get("target_state"),
                    )
                }
            if action == "cancel":
                return {
                    "task": svc.cancel_task(
                        tid, str(body.get("reason") or ""), actor=_caller(body, "actor", auth)
                    )
                }
        raise NotFoundError(f"unknown tasks route: {method} /{'/'.join(tail)}")

    def _handle_pulls(
        self,
        svc: PullService,
        method: str,
        tail: list[str],
        body: dict[str, Any],
        auth: str | None,
    ) -> dict[str, Any]:
        tid = tail[1]
        for key in ("actor", "title", "head_sha", "state", "ci", "verdict"):
            if body.get(key) is not None and not isinstance(body[key], str):
                raise ValueError(f"{key} must be a string")
        if len(tail) == 3 and method == "GET":
            return svc.records(tid)
        if len(tail) == 3 and method == "POST":
            number = body.get("number")
            if type(number) is not int:
                raise ValueError("number must be an integer")
            return svc.link(
                tid,
                number,
                by=_caller(body, "actor", auth),
                title=body.get("title"),
                head_sha=body.get("head_sha"),
                state=body.get("state"),
                ci=body.get("ci"),
            )
        if len(tail) == 6 and tail[4:] == ["actions", "verdict"] and method == "POST":
            return svc.verdict(
                tid,
                int(tail[3]),
                verdict=str(body.get("verdict") or ""),
                head_sha=str(body.get("head_sha") or ""),
                by=str(body.get("actor") or ""),
            )
        raise NotFoundError(f"unknown pulls route: {method} /{'/'.join(tail)}")

    def _handle_gates(
        self,
        svc: WorkflowEngine,
        method: str,
        tail: list[str],
        qs: Mapping[str, list[str]],
        body: dict[str, Any],
        auth: str | None,
    ) -> dict[str, Any]:
        if tail == ["gates"] and method == "GET":
            return {"gates": svc.pending_gates(gate_type=_first_qs(qs, "gate_type"))}
        if len(tail) == 4 and tail[2:] == ["actions", "send-back"] and method == "POST":
            if auth != "session":
                raise ForbiddenError("sending an approval back needs a dashboard session")
            return master_gate.send_back(svc, tail[1], str(body.get("note") or ""))
        if len(tail) == 4 and tail[2:] == ["actions", "decide"] and method == "POST":
            if auth != "session":
                raise ForbiddenError("a gate decision needs a dashboard session")
            return svc.decide_gate(
                tail[1],
                decision=str(body.get("decision") or ""),
                decided_by=HUMAN,
                note=str(body.get("note") or ""),
                expected_head_sha=str(body.get("expected_head_sha") or "") or None,
            )
        raise NotFoundError(f"unknown gates route: {method} /{'/'.join(tail)}")

    def _handle_settings(
        self, state_dir: Path, method: str, body: dict[str, Any], auth: str | None
    ) -> dict[str, Any]:
        if method == "GET":
            if not database_file(state_dir).exists():
                return {"settings": {}}
            with read_connection(state_dir) as conn:
                raw = settings_repo.all_settings(conn)
            safe = {
                k: ("***" if any(p in k.lower() for p in _SECRET_KEY_PARTS) else v)
                for k, v in raw.items()
            }
            return {"settings": safe, "protected_built_in": list(BUILT_IN_KINDS)}
        if method == "POST":
            key = str(body.get("key") or "").strip()
            value = str(body.get("value") or "")
            if not key:
                raise InvalidTransitionError("setting key is required")
            now = iso(self._clock())
            with write_connection(state_dir) as conn:
                change_setting(conn, key, value, human_via=_human_via(auth), now=now)
            return {"key": key, "value": value}
        raise NotFoundError(f"unknown settings method: {method}")


def _human_via(auth: str | None) -> HumanVia | None:
    """Only a dashboard session is the human over HTTP."""
    return "dashboard" if auth == "session" else None


def _refuse_human_claim(parts: list[str], body: Mapping[str, Any]) -> None:
    """Refuse a caller without a dashboard session that names itself ``human``."""
    claimed = [body.get(key) for key in _CALLER_KEYS]
    # On an assignment or reassignment ``reviewer`` names who will review, not who is calling.
    if parts[-2:] in _REVIEWER_IS_NOT_CALLER:
        claimed[_CALLER_KEYS.index("reviewer")] = None
    # On the agents routes the id is the agent being registered or reporting in.
    if parts[3:] == ["agents"]:
        claimed.append(body.get("agent_id"))
    elif parts[3:4] == ["agents"] and len(parts) > 4:
        claimed.append(parts[4])
    if any(str(value or "").strip() == HUMAN for value in claimed):
        raise ForbiddenError("only a dashboard session may act as 'human'")


def _decoded(value: object) -> bytes:
    try:
        return base64.b64decode(str(value or ""), validate=True)
    except ValueError as exc:
        raise ValueError("content_base64 is not base64") from exc


def _handle_files(
    state_dir: Path,
    method: str,
    tail: list[str],
    body: dict[str, Any],
    auth: str | None,
    clock: Clock,
) -> dict[str, Any]:
    """The files and links of one task; a file goes out as data, never as a page."""
    task_id = tail[1]
    if method == "GET" and len(tail) == 3:
        return attachments.list_files(state_dir, task_id)
    if method == "GET" and len(tail) == 4:
        return {"file": attachments.read_file(state_dir, task_id, tail[3])}
    if method == "POST" and len(tail) == 3:
        author = _caller(body, "author", auth)
        name = str(body.get("name") or "")
        data = _decoded(body.get("content_base64"))
        if body.get("url"):
            link = attachments.attach_link(
                state_dir,
                task_id,
                str(body["url"]),
                str(body.get("title") or ""),
                by=author,
                snapshot=(name, data) if name else None,
                clock=clock,
            )
            return {"link": link}
        return {"file": attachments.attach_file(state_dir, task_id, name, data)}
    raise NotFoundError(f"unknown files route: {method} /{'/'.join(tail)}")


def _require_agent(state_dir: Path, agent_id: str) -> None:
    """Refuse an id that no agent of the project holds."""
    if database_file(state_dir).exists():
        with read_connection(state_dir) as conn:
            if agents_repo.get_agent(conn, agent_id) is not None:
                return
    raise KeyError(f"unknown agent: {agent_id}")


def _callers(tail: list[str], body: Mapping[str, Any]) -> set[str]:
    """The agent ids by which a request says who is calling.

    ``agent_id``, the path and the query usually name the target of a call, not its
    caller, so only a heartbeat or a sync, which an agent sends about itself, counts
    the path.
    """
    keys = [
        key for key in _CALLER_KEYS if key != "reviewer" or tail[-2:] not in _REVIEWER_IS_NOT_CALLER
    ]
    named = [body.get(key) for key in keys]
    if tail[:1] == ["agents"] and tail[2:] in (["actions", "heartbeat"], ["actions", "sync"]):
        named.append(tail[1])
    return {str(value).strip() for value in named if str(value or "").strip()}


def _caller(body: Mapping[str, Any], key: str, auth: str | None) -> str:
    """The caller named in ``body[key]``; only a dashboard session may leave it out."""
    named = str(body.get(key) or "").strip()
    if named:
        return named
    if auth == "session":
        return HUMAN
    raise ForbiddenError(f"{key} is required: only a dashboard session acts as 'human'")

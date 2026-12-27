"""HTTP-first CLI client. Direct SQLite is the fallback when the daemon is down."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from agentplane.api.errors import ApiError, DaemonUnreachableError
from agentplane.cli.project import ResolvedProject, is_registered, load_user_config
from agentplane.cli.task_verbs import ADMIN_VERBS, admin_fields, plan_fields
from agentplane.domain.talk import HUMAN

__all__ = ["execute_over_http"]

# Rows the daemon task list asks for; it must match TASK_LIST_LIMIT in api/routes.py.
_TASK_LIST_ROWS = 1000

_DB_COMMANDS = frozenset(
    {
        "agent",
        "sync",
        "listen",
        "status",
        "ask",
        "reply",
        "thread",
        "ticket",
        "task",
        "work",
        "bus",
        "settings",
        "hook",
        "upgrade",
        "master",
        "bind",
    }
)


def _target(config_path: Path | None) -> tuple[int, str] | None:
    daemon = load_user_config(config_path).get("daemon") or {}
    token = daemon.get("bearer_token")
    port = daemon.get("port")
    if not token or port is None:
        return None
    try:
        parsed = int(port)
    except (TypeError, ValueError):
        return None
    if parsed <= 0:
        return None
    return parsed, str(token)


def _request(
    method: str,
    path: str,
    *,
    port: int,
    token: str,
    body: Mapping[str, Any] | None = None,
    timeout: float = 2.0,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
    finally:
        conn.close()
    if not raw:
        return resp.status, {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ApiError(f"daemon returned non-JSON: {exc}") from exc
    return resp.status, parsed if isinstance(parsed, dict) else {"result": parsed}


def _probe(port: int, token: str) -> bool:
    try:
        status, _body = _request("GET", "/v1/health", port=port, token=token, timeout=0.4)
    except OSError:
        return False
    return status == 200


def _raise_for_status(status: int, body: Mapping[str, Any]) -> None:
    if status < 400:
        return
    raw_err = body.get("error")
    err: Mapping[str, Any] = raw_err if isinstance(raw_err, Mapping) else {}
    message = str(err.get("message") or f"daemon returned HTTP {status}")
    raw_details = err.get("details")
    details = dict(raw_details) if isinstance(raw_details, dict) else {}
    code = str(err.get("code") or "internal")
    raise ApiError(message, details=details, code=code, http_status=status)


def _http_command(
    args: Any,
    resolved: ResolvedProject,
    *,
    port: int,
    token: str,
    actor: str | None,
) -> tuple[int, Any] | None:
    pid = resolved.id
    cmd = args.cmd
    if cmd == "ask":
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/threads",
            port=port,
            token=token,
            body={
                "from_agent": actor or "",
                "to_agent": args.to,
                "question": args.question,
                "order": bool(args.order),
                "deadline_minutes": args.deadline,
            },
        )
        _raise_for_status(status, body)
        return 0, body.get("thread", body)
    if cmd == "reply":
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/threads/{args.thread}/replies",
            port=port,
            token=token,
            body={
                "author": actor or "",
                "status": args.status,
                "body": args.body,
                "eta_minutes": args.eta,
            },
        )
        _raise_for_status(status, body)
        return 0, body.get("thread", body)
    if cmd == "thread" and args.th_cmd == "list":
        wanted: dict[str, str] = {"status": args.status} if args.status else {}
        if not args.as_json:
            # The text answer counts what it cuts; the daemon caps this at 200.
            wanted["limit"] = str(_TASK_LIST_ROWS)
        query = urlencode(wanted)
        path = f"/v1/projects/{pid}/threads" + (f"?{query}" if query else "")
        status, body = _request("GET", path, port=port, token=token)
        _raise_for_status(status, body)
        return 0, body.get("threads", body)
    if cmd == "thread" and args.th_cmd == "show":
        status, body = _request(
            "GET", f"/v1/projects/{pid}/threads/{args.id}", port=port, token=token
        )
        _raise_for_status(status, body)
        return 0, body.get("thread", body)
    if cmd == "settings" and args.set_cmd == "show":
        status, body = _request("GET", f"/v1/projects/{pid}/settings", port=port, token=token)
        _raise_for_status(status, body)
        return 0, body.get("settings", body)
    if cmd == "task" and args.ts_cmd == "list":
        params: dict[str, str] = {"limit": str(_TASK_LIST_ROWS)}
        if args.state:
            params["state"] = args.state
        if args.assignee:
            params["assignee"] = args.assignee
        path = f"/v1/projects/{pid}/tasks?{urlencode(params)}"
        status, body = _request("GET", path, port=port, token=token)
        _raise_for_status(status, body)
        if body.get("truncated") and args.as_json:
            sys.stderr.write(
                f"showing the first {_TASK_LIST_ROWS} tasks; more match. "
                "Narrow the list with --state or --assignee.\n"
            )
        return 0, body.get("tasks", body)
    # Without an identity the direct path runs and reports that one is required.
    if cmd == "task" and args.ts_cmd == "submit-plan" and actor:
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/tasks/{args.id}/actions/submit-plan",
            port=port,
            token=token,
            body={"author": actor, **plan_fields(args)},
        )
        _raise_for_status(status, body)
        body.pop("project", None)
        return 0, body
    if cmd == "task" and args.ts_cmd in ADMIN_VERBS and actor:
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/tasks/{args.id}/actions/{args.ts_cmd}",
            port=port,
            token=token,
            body=admin_fields(args, actor),
        )
        _raise_for_status(status, body)
        return 0, body.get("task", body)
    if cmd == "work" and args.work_cmd == "ready":
        query = urlencode({"module": args.module}) if args.module else ""
        path = f"/v1/projects/{pid}/work/ready" + (f"?{query}" if query else "")
        status, body = _request("GET", path, port=port, token=token)
        _raise_for_status(status, body)
        return 0, {"items": body.get("items", [])}
    if cmd == "work" and args.work_cmd == "materialize":
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/work",
            port=port,
            token=token,
            body={"task_id": args.task},
        )
        _raise_for_status(status, body)
        return 0, body
    if cmd == "work" and args.work_cmd == "assign":
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/work/{args.item}/assign",
            port=port,
            token=token,
            body={"owner": args.owner, "actor": actor or ""},
        )
        _raise_for_status(status, body)
        return 0, body
    if cmd == "work" and args.work_cmd == "packet":
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/work/{args.item}/packet",
            port=port,
            token=token,
            body={"plane_id": args.plane_id, "objective": args.objective},
        )
        _raise_for_status(status, body)
        return 0, body
    if cmd == "work" and args.work_cmd == "block":
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/work/{args.item}/block",
            port=port,
            token=token,
            body={"actor": actor or "", "reason": args.reason, "planner": args.planner},
        )
        _raise_for_status(status, body)
        return 0, body
    if cmd == "work" and args.work_cmd == "close":
        status, body = _request(
            "POST",
            f"/v1/projects/{pid}/work/{args.item}/close",
            port=port,
            token=token,
            body={"actor": actor or "", "knowledge": args.knowledge_json},
        )
        _raise_for_status(status, body)
        return 0, body
    if cmd == "agent" and args.ag_cmd == "list":
        status, body = _request("GET", f"/v1/projects/{pid}/agents", port=port, token=token)
        _raise_for_status(status, body)
        return 0, body.get("agents", body)
    if cmd == "master" and args.master_cmd == "controller":
        status, body = _request("GET", f"/v1/projects/{pid}/controller", port=port, token=token)
        _raise_for_status(status, body)
        return 0, body.get("controller", body)
    return None


def execute_over_http(
    args: Any,
    resolved: ResolvedProject,
    config_path: Path | None,
    *,
    actor: str | None = None,
) -> tuple[int, Any] | None:
    """Try the daemon first. ``None`` means the caller should use SQLite.

    The daemon refuses a bearer call that claims to be ``human``, so that identity
    goes to SQLite.

    ``--no-fallback`` exits 67 when the daemon cannot be reached for a database command.
    """
    if args.cmd not in _DB_COMMANDS:
        return None
    if actor == HUMAN and not getattr(args, "no_fallback", False):
        return None
    target = _target(config_path)
    if target is None or not _probe(target[0], target[1]):
        if getattr(args, "no_fallback", False):
            raise DaemonUnreachableError(
                "daemon unreachable and --no-fallback forbids the direct database path"
            )
        return None
    # The daemon addresses projects by registry id, so only send one it maps to this path.
    if not is_registered(resolved, config_path):
        if getattr(args, "no_fallback", False):
            raise DaemonUnreachableError(
                f"{resolved.repo_path} is not registered with the daemon; "
                f"run: agentplane project add {resolved.repo_path}"
            )
        return None
    try:
        return _http_command(args, resolved, port=target[0], token=target[1], actor=actor)
    except OSError as exc:
        if getattr(args, "no_fallback", False):
            raise DaemonUnreachableError(
                "daemon unreachable and --no-fallback forbids the direct database path"
            ) from exc
        return None

"""Unified ``agentplane`` CLI entry point (docs/design/cli.md, ADR-0003)."""

from __future__ import annotations

import argparse
import copy
import io
import json
import logging
import os
import platform
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Mapping, Sequence
from contextlib import nullcontext, suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from agentplane import __version__
from agentplane.api.errors import (
    ApiError,
    ConfigUnreadableError,
    ForbiddenError,
    InvalidStatusError,
    NotFoundError,
    ProjectRequiredError,
)
from agentplane.cli import (
    goal_verbs,
    handover_verbs,
    init_offers,
    lesson_verbs,
    next_step,
    render,
    search_format,
    skill_verbs,
    talk_verbs,
    task_verbs,
    ticket_verbs,
)
from agentplane.cli.autostart import (
    autostart_config,
    autostart_paths,
    install_autostart,
    uninstall_autostart,
)
from agentplane.cli.daemon_client import execute_over_http
from agentplane.cli.join import join_payload
from agentplane.cli.listen import DEFAULT_TIMEOUT_S, FileListenerHealth, hook_wait, run_listener
from agentplane.cli.project import (
    STATE_IGNORES,
    ResolvedProject,
    add_project,
    candidates_git_notice,
    configured_port,
    default_config_path,
    ensure_bearer_token,
    ensure_state_gitignore,
    format_project_banner,
    get_project,
    knowledge_store,
    linked_work_main,
    list_projects,
    load_user_config,
    may_be_folder,
    modules_toml_text,
    preview_project_id,
    read_bearer_token,
    refuse_symlinked_state_dir,
    remove_project,
    resolve_project,
    set_daemon_autostart,
    unreadable_reason,
)
from agentplane.cli.serve import (
    _new_link_hint,
    dashboard_main,
    port_blocked,
    port_busy_detail,
    port_open,
    read_daemon_pid,
    start_detached,
)
from agentplane.cli.serve import main as serve_main
from agentplane.cli.verbs import minutes_value, require_human_terminal, terminal_human
from agentplane.domain.agents import PLANE_TIERS
from agentplane.domain.attachments import MAX_BYTES as MAX_ATTACH_BYTES
from agentplane.domain.bus import is_reserved_event
from agentplane.domain.scan import ScanError, ScanResult
from agentplane.domain.talk import HUMAN
from agentplane.embeddings import get_provider, query_provider
from agentplane.embeddings.host import (
    LOCK_NAME,
    loads_local_model,
    memory_pressure,
    model_slot,
)
from agentplane.runtimes.client_config import (
    AGENTS_BLOCK,
    CLIENT_MANIFEST,
    HEADERS_HELPER,
    MARKER_END,
    MARKER_START,
    ClaudeCodeWriter,
    ClientConfigError,
    PlannedFile,
    agents_doubt,
    apply_planned,
    has_static_token,
    hook_command,
    render_diff,
    uninstall_client,
)
from agentplane.runtimes.hook_events import EVENT_MAP, handle_hook
from agentplane.services import (
    attachments,
    bus,
    controller,
    delivery,
    finishing,
    git_coordination,
    handover,
    monitor,
    roster,
    search_eval,
    signoff,
    usage,
)
from agentplane.services import index as index_service
from agentplane.services import scan as scan_service
from agentplane.services.activity import record_activity
from agentplane.services.checkpoints import list_checkpoints, write_checkpoint
from agentplane.services.clock import Clock, iso, utc_now
from agentplane.services.context import (
    Pack,
    for_registration,
    for_session_start,
    live_agent_ids,
    pack,
)
from agentplane.services.dispatch import DispatchService
from agentplane.services.knowledge import KnowledgeStore
from agentplane.services.ports import EmbeddingProvider
from agentplane.services.pulls import PullService
from agentplane.services.quiz import load_answers, quiz_prompt, run_quiz
from agentplane.services.roles import (
    HUMAN_ONLY_SETTINGS,
    change_setting,
    grant_tier,
    is_moderator,
    master_address,
    register_agent,
)
from agentplane.services.session_binding import bind_on_register, name_in_use_warning
from agentplane.services.talk import Talk
from agentplane.services.tickets import TicketDesk
from agentplane.services.workflow import WorkflowEngine
from agentplane.storage.db import (
    DatabaseNotFoundError,
    database_file,
    read_connection,
    upgrade_database,
    write_connection,
)
from agentplane.storage.migrations import (
    LATEST_VERSION,
    MigrationCopyError,
    NewerDatabaseError,
    OlderDatabaseError,
    schema_version,
)
from agentplane.storage.repo_paths import is_inside
from agentplane.storage.repositories import agents as agents_repo
from agentplane.storage.repositories import sessions as sessions_repo
from agentplane.storage.repositories import settings as settings_repo

__all__ = ["build_parser", "main"]

_DECLARED_STATUSES = ("idle", "busy", "blocked")
_STOP_REMINDER = (
    "Write a checkpoint before you go idle: "
    "agentplane checkpoint --module <m> --done ... --next ..."
)


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


_REMOTE_NEEDS_HUMAN = (
    "a remote embedding host needs the human: in a terminal, run "
    "agentplane settings set index.allow_remote true (ADR-0008)"
)


def _index_allow_remote(
    repo: Path,
    resolved: ResolvedProject | None,
    *,
    flag: bool | None,
) -> bool:
    """Whether a non-loopback embedding host may be used (N6, ADR-0008).

    Only the human grants it, with the plane setting ``index.allow_remote``. The flag
    (``None`` when not given) and the repository config.toml can only narrow it:
    ``False`` or ``allow_remote = false`` turns it off. Asking for ``True`` without
    the human's setting is refused, and the error says where the human sets it.
    """
    if flag is False:
        return False
    cfg_path = repo / ".agentplane" / "config.toml"
    if cfg_path.is_file():
        with cfg_path.open("rb") as fh:
            data = tomllib.load(fh)
        index_cfg = data.get("index")
        if (
            isinstance(index_cfg, Mapping)
            and "allow_remote" in index_cfg
            and not _truthy(index_cfg["allow_remote"])
        ):
            return False
    granted = False
    if resolved is not None and database_file(resolved.state_dir).is_file():
        with read_connection(resolved.state_dir) as conn:
            granted = _truthy(settings_repo.get_setting(conn, "index.allow_remote"))
    if granted:
        return True
    if flag:
        raise ValueError(_REMOTE_NEEDS_HUMAN)
    return False


def _knowledge(resolved: ResolvedProject, *, clock: Clock) -> KnowledgeStore:
    """Git-tracked knowledge directory under the resolved repository."""
    return knowledge_store(resolved.repo_path, resolved.state_dir, clock=clock)


def _json_object(text: str) -> dict[str, Any]:
    """``argparse`` type for an option that takes one JSON object."""
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f"invalid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return value


def _database_version(state_dir: Path) -> int:
    """The schema version of the project database; 0 when there is none yet."""
    if not database_file(state_dir).is_file():
        return 0
    with read_connection(state_dir, allow_older=True) as conn:
        return schema_version(conn)


def _require_database_to_upgrade(
    state_dir: Path,
    *,
    project_arg: str | None,
    config_path: Path | None,
    repo: Path,
) -> None:
    """Refuse upgrade when there is no database, so a write cannot create one."""
    if database_file(state_dir).is_file():
        return
    raw = (project_arg or "").strip()
    if raw:
        try:
            get_project(raw, config_path)
        except NotFoundError:
            if not Path(raw).expanduser().exists():
                raise NotFoundError(
                    f"unknown project: {raw}",
                    details={"project_id": raw},
                ) from None
    path = database_file(state_dir)
    quoted = shlex.quote(str(repo))
    if quoted == str(repo):
        quoted = "'" + str(repo).replace("'", "'\\''") + "'"
    wanted = bool((load_user_config(config_path).get("daemon") or {}).get("autostart"))
    nxt = f"agentplane init {quoted} --yes" + ("" if wanted else " --no-autostart")
    raise NotFoundError(
        f"no database to upgrade: {path}. next: {nxt}",
        details={"db_path": str(path), "next": nxt},
    )


def _upgrade_if_confirmed(state_dir: Path) -> None:
    """Upgrade an older database after a person types yes at a terminal. Nothing skips this."""
    found = _database_version(state_dir)
    if not 0 < found < LATEST_VERSION:
        return
    path = database_file(state_dir)
    kept = f"{path} stays at schema {found}."
    if not sys.stdin.isatty():
        raise ForbiddenError(
            f"upgrade asks a person and this is not a terminal. {kept} "
            "next: run agentplane upgrade in a terminal"
        )
    if _answer(f"Upgrade {path} from schema {found} to {LATEST_VERSION}? Type yes: ") != "yes":
        raise ForbiddenError(f"not upgraded: the answer was not yes. {kept}")
    upgrade_database(state_dir)


def _agent_role(state_dir: Path, agent_id: str) -> str:
    """Return the registered role of ``agent_id``, or ``coding``."""
    if not database_file(state_dir).exists():
        return "coding"
    with read_connection(state_dir) as conn:
        row = agents_repo.get_agent(conn, agent_id)
    return str((row or {}).get("role") or "coding")


def _pack_dict(pack: Pack) -> dict[str, Any]:
    return {"text": pack.text, "tokens": pack.tokens, "omitted": list(pack.omitted)}


def _session_id(payload: Mapping[str, Any]) -> str:
    raw = (
        payload.get("session_id")
        or payload.get("conversation_id")
        or payload.get("conversationId")
        or ""
    )
    return str(raw).strip()


def _bind_hint(runtime: str, session_id: str, state_dir: Path) -> str | None:
    """How to bind a chat that has no session id variable, so that nothing else can.

    The id goes into the model's context, so only one that looks like an id is repeated.
    """
    if runtime not in ("cursor", "antigravity") or not _PLAIN_ID.fullmatch(session_id):
        return None
    try:
        with read_connection(state_dir) as conn:
            if sessions_repo.resolve_session(conn, session_id) is not None:
                return None
    except (DatabaseNotFoundError, sqlite3.OperationalError):
        return None
    return (
        "This chat is not bound to an agentplane agent. Once registered, bind it: agentplane "
        f"bind --agent <your-agent-id> --session {session_id} --runtime {runtime}"
    )


def _attach(
    args: argparse.Namespace, state_dir: Path, cwd: Path, *, actor: str, clock: Clock
) -> dict[str, Any]:
    def read(given: str) -> tuple[str, bytes]:
        path = cwd / given
        if not path.is_file():
            raise ValueError(f"not a file: {given}")
        if path.stat().st_size > MAX_ATTACH_BYTES:
            raise ValueError(f"{path.name} is larger than 5 MB")
        return path.name, path.read_bytes()

    if args.file:
        return attachments.attach_file(state_dir, args.id, *read(args.file))
    return attachments.attach_link(
        state_dir,
        args.id,
        args.link,
        args.title,
        by=actor,
        snapshot=read(args.snapshot) if args.snapshot else None,
        clock=clock,
    )


def _identity(args: argparse.Namespace, env: Mapping[str, str]) -> str:
    actor = getattr(args, "as_agent", None) or env.get("AGENT_PLANE_AGENT_ID") or ""
    actor = actor.strip()
    if not actor:
        raise ValueError(
            "agent identity required: pass --as <agent-id> or set AGENT_PLANE_AGENT_ID"
        )
    return actor


def _emit_ok(
    result: Any,
    *,
    resolved: ResolvedProject | None,
    as_json: bool,
) -> None:
    meta = resolved.to_meta() if resolved is not None else None
    if as_json:
        sys.stdout.write(
            json.dumps({"project": meta, "ok": True, "result": result}, ensure_ascii=False) + "\n"
        )
        return
    if resolved is not None:
        sys.stdout.write(format_project_banner(resolved) + "\n")
    sys.stdout.write(_readable(result) + "\n")


def _readable(result: Any) -> str:
    """Text for a person: a dict becomes ``key: value`` lines, a nested value one line of JSON.

    ``--json`` keeps the whole structure; this only changes what a terminal shows.
    """
    if isinstance(result, str):
        # Line by line, so the line breaks of a text result stay and nothing else prints raw.
        return "\n".join(render.visible(line) for line in result.split("\n"))
    if isinstance(result, Mapping):
        return "\n".join(f"{key}: {_plain(value)}" for key, value in result.items())
    if isinstance(result, list):
        return "\n".join(_plain(item) for item in result)
    return _plain(result)


def _plain(value: Any) -> str:
    # A value keeps its key on one line: a newline inside it would start a line of its own,
    # which an agent could read as a next: line (as JSON escapes it too).
    if value is None or isinstance(value, bool | int | float):
        return str(value)
    if isinstance(value, str):
        return render.visible(value.replace("\r", "\\r").replace("\n", "\\n"))
    return render.visible(json.dumps(value, ensure_ascii=False, sort_keys=True))


log = logging.getLogger(__name__)
_PLAIN_ID = re.compile(r"[A-Za-z0-9-]{1,128}")


def _with_statuses(args: argparse.Namespace, result: Any, sdir: Path) -> Any:
    """``agent list`` rows with the one status, unless the database may not be read."""
    if args.no_fallback:
        return result
    try:
        seen = monitor.status(state_dir=sdir, listener_health=FileListenerHealth(sdir))["agents"]
    except (sqlite3.Error, OSError, DatabaseNotFoundError) as exc:
        log.debug("agent list without statuses, the database could not be read: %s", exc)
        return result
    words = {str(row["agent_id"]): row["agent_status"] for row in seen}
    return [{**row, "agent_status": words.get(str(row["agent_id"]))} for row in result]


def _short_agent_list(args: argparse.Namespace, result: Any, sdir: Path) -> str:
    """The registry with the context pack's rule, else what the answer itself says.

    ``--no-fallback`` promises not to open the database, and a sandbox may refuse it
    after the daemon has answered.
    """
    if not args.no_fallback:
        try:
            with read_connection(sdir) as conn:
                rows = agents_repo.list_agents(conn)
            health = FileListenerHealth(sdir)
            seen = monitor.status(state_dir=sdir, listener_health=health)["agents"]
            statuses = {str(row["agent_id"]): str(row["agent_status"]) for row in seen}
            live = live_agent_ids(rows, sdir, health)
            return render.agent_list(rows, live, statuses, show_all=args.all)
        except (sqlite3.Error, OSError, DatabaseNotFoundError) as exc:
            log.debug("agent list from the answer, the database could not be read: %s", exc)
    live = {
        str(row["agent_id"])
        for row in result
        if row.get("listener") == "up"
        or row.get("observed_activity") == "active"
        or (row.get("tier") == "master" and row.get("observed_activity") == "quiet")
    }
    return render.agent_list(result, live, show_all=args.all)


def _short_text(
    args: argparse.Namespace, result: Any, resolved: ResolvedProject | None
) -> str | None:
    """The short form of a command read often, or None for every other command."""
    if args.cmd == "search":
        repo = resolved.repo_path if resolved is not None else Path(args.path or ".").expanduser()
        return search_format.text(result, repo.resolve())
    if resolved is None:
        return None
    if args.cmd == "sync":
        return render.sync(result, advanced=bool(args.advance))
    if args.cmd == "task" and args.ts_cmd == "board":
        return render.task_board(result)
    if args.cmd == "task" and args.ts_cmd == "list":
        return render.task_list(result)
    if args.cmd == "thread" and args.th_cmd == "list":
        return render.thread_list(result)
    if args.cmd == "thread" and args.th_cmd == "show":
        return render.thread_show(result)
    if args.cmd == "ticket" and args.tk_cmd == "concerns":
        return render.concern_list(result)
    if args.cmd == "knowledge" and args.know_cmd == "queue":
        return render.lesson_queue(result)
    if args.cmd == "knowledge" and args.know_cmd == "log":
        return render.lesson_log(result)
    if args.cmd == "ticket" and args.tk_cmd == "list":
        return render.ticket_list(result)
    if args.cmd == "agent" and args.ag_cmd == "list":
        return _short_agent_list(args, result, resolved.state_dir)
    return None


def _emit_hook(runtime: str, result: Mapping[str, Any]) -> None:
    """Write only what the client should read from a hook. There is no project banner.

    Claude Code adds the stdout of ``SessionStart`` and ``UserPromptSubmit`` to the
    model context, so it gets the pack as plain text, once, and otherwise nothing.
    Cursor and Antigravity get one JSON object, empty when there is nothing to say.
    """
    native = {
        key: value
        for key in ("additional_context", "followup_message")
        if isinstance(value := result.get(key), str) and value
    }
    after_tool = result.get("post_tool_context")
    if runtime == "claude" and isinstance(after_tool, str):
        wrapped = {"hookEventName": "PostToolUse", "additionalContext": after_tool}
        sys.stdout.write(json.dumps({"hookSpecificOutput": wrapped}) + "\n")
    elif runtime != "claude":
        sys.stdout.write(json.dumps(native, ensure_ascii=False) + "\n")
    elif "additional_context" in native:
        sys.stdout.write(native["additional_context"])


def _emit_err(
    code: str,
    message: str,
    *,
    details: dict[str, Any] | None = None,
    resolved: ResolvedProject | None = None,
    as_json: bool,
) -> None:
    meta = resolved.to_meta() if resolved is not None else None
    if as_json:
        sys.stderr.write(
            json.dumps(
                {
                    "project": meta,
                    "ok": False,
                    "error": {"code": code, "message": message, "details": details or {}},
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    else:
        if resolved is not None:
            sys.stderr.write(format_project_banner(resolved) + "\n")
        sys.stderr.write(f"error [{code}]: {message}\n")


def _global_parent() -> argparse.ArgumentParser:
    """Options accepted before or after the subcommand.

    Defaults are ``SUPPRESS`` so a subparser does not wipe a flag that was set
    on the parent. ``_apply_global_defaults`` fills anything the user omitted.
    """
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--project", dest="project", default=argparse.SUPPRESS, help="Project id or path"
    )
    parent.add_argument("--as", dest="as_agent", default=argparse.SUPPRESS, help="Acting agent id")
    parent.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit JSON output",
    )
    parent.add_argument(
        "--no-fallback",
        dest="no_fallback",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Exit 67 when the daemon is unreachable instead of opening the database",
    )
    parent.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Verbose logging",
    )
    parent.add_argument(
        "--config",
        type=Path,
        default=argparse.SUPPRESS,
        help="Override user config TOML path",
    )
    return parent


def _apply_global_defaults(args: argparse.Namespace) -> None:
    """Fill global options the user did not pass."""
    defaults: dict[str, Any] = {
        "project": None,
        "as_agent": None,
        "as_json": False,
        "no_fallback": False,
        "verbose": False,
        "config": None,
    }
    for key, value in defaults.items():
        if not hasattr(args, key):
            setattr(args, key, value)


def _port_number(text: str) -> int:
    port = int(text)
    if not 0 < port < 65536:
        raise argparse.ArgumentTypeError(f"port must be 1-65535, got {port}")
    return port


def _show_as_required(parser: argparse.ArgumentParser) -> None:
    """Show ``--as`` as required in usage and help.

    The flag stays optional because AGENT_PLANE_AGENT_ID may supply the id.
    """
    for index, action in enumerate(parser._actions):
        if "--as" not in action.option_strings:
            continue
        owned = copy.copy(action)
        owned.help = "Acting agent id; required unless AGENT_PLANE_AGENT_ID is set"
        parser._actions[index] = owned
        for option in owned.option_strings:
            parser._option_string_actions[option] = owned
        for group in parser._action_groups:
            group._group_actions = [
                owned if item is action else item for item in group._group_actions
            ]
        break
    usage = parser.format_usage()
    if usage.startswith("usage: "):
        usage = usage[len("usage: ") :]
    parser.usage = usage.replace("[--as AS_AGENT]", "--as AS_AGENT", 1)


def _mark_as_required(parser: argparse.ArgumentParser, *names: str) -> None:
    """Mark ``--as`` required on the named subcommands of ``parser``."""
    for action in parser._actions:
        choices = getattr(action, "choices", None)
        if not isinstance(choices, dict):
            continue
        for name in names:
            child = choices.get(name)
            if isinstance(child, argparse.ArgumentParser):
                _show_as_required(child)


class _TypedTimeout(argparse.Action):
    """Keep that a time limit was typed: the hook wait has none unless one was."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        namespace.timeout = namespace.typed_timeout = values


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``agentplane`` argument parser."""
    shared = _global_parent()
    p = argparse.ArgumentParser(
        prog="agentplane",
        description="AgentPlane coordination CLI.",
        parents=[shared],
    )
    p.add_argument("--version", action="version", version=f"agentplane {__version__}")

    def add(sub: Any, name: str, **kwargs: Any) -> argparse.ArgumentParser:
        extra = list(kwargs.pop("parents", []))
        parser = cast(
            argparse.ArgumentParser,
            sub.add_parser(name, parents=[shared, *extra], **kwargs),
        )
        return parser

    sub = p.add_subparsers(dest="cmd", required=True)

    # init
    sp = add(sub, "init", help="Initialize .agentplane/ and register project")
    sp.add_argument("path", nargs="?", default=".", help="Repository path")
    sp.add_argument("--id", dest="project_id", default=None)
    sp.add_argument("--name", default=None)
    sp.add_argument(
        "--port",
        type=_port_number,
        help="Daemon port, saved in the user config (default: the saved port, else 8766)",
    )
    sp.add_argument(
        "--yes",
        action="store_true",
        help=(
            "Write Claude Code client files and the scanned module map without prompting; at a "
            "terminal also install a login item that starts the daemon (skip it with "
            "--no-autostart)"
        ),
    )
    sp.add_argument(
        "--no-scan",
        action="store_true",
        help="Skip the repository scan and the module map (run agentplane scan --accept later)",
    )
    sp.add_argument(
        "--autostart",
        action="store_true",
        help="At a terminal, install a login/user service so the daemon starts after reboot",
    )
    sp.add_argument(
        "--no-autostart",
        action="store_true",
        help="Skip the login/user service even with --yes",
    )
    sp.add_argument(
        "--index",
        action="store_true",
        help="Also build search by meaning into the index, with a local model",
    )
    sp.add_argument(
        "--lessons",
        metavar="FILE",
        help=(
            "Offer to import this lessons file (default: <repo>/knowledge/entries.jsonl); "
            "needs a terminal and a typed yes"
        ),
    )

    # scan (lane D1): local filesystem only; does not require the daemon
    sp_scan = add(
        sub,
        "scan",
        help="Scan the repository into .agentplane/scan.json, scan.md, modules.proposed.toml",
    )
    sp_scan.add_argument(
        "path",
        nargs="?",
        default=None,
        help="Repository root (default: resolved project or cwd)",
    )
    sp_scan.add_argument(
        "--accept",
        action="store_true",
        help="Also write modules.toml from the proposal when there is none (human terminal only)",
    )

    # index (lane D2-D4): local; stub/none by default for CI
    sp_index = add(
        sub,
        "index",
        help="Build or refresh .agentplane/index.db from a scan (embeddings + FTS)",
    )
    sp_index.add_argument(
        "path",
        nargs="?",
        default=None,
        help="Repository root (default: resolved project or cwd)",
    )
    sp_index.add_argument(
        "--provider",
        default="auto",
        choices=("auto", "none", "ollama", "openai-compatible", "stub"),
        help="Embedding provider (default auto: ollama when ready, else none)",
    )
    sp_index.add_argument(
        "--force",
        action="store_true",
        help="Re-embed every chunk even when content hashes match",
    )
    sp_index.add_argument(
        "--allow-remote",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Use a non-loopback openai-compatible endpoint; only if the human set "
        "index.allow_remote. --no-allow-remote turns it off for this run",
    )
    sp_index.add_argument(
        "--openai-base-url", default="", help="Required for openai-compatible: the endpoint URL"
    )
    sp_index.add_argument("--openai-api-key", default="", help="For openai-compatible")

    sp_search = add(sub, "search", help="Hybrid search over .agentplane/index.db")
    sp_search.add_argument("query", help="Search query")
    sp_search.add_argument(
        "path",
        nargs="?",
        default=None,
        help="Repository root (default: resolved project or cwd)",
    )
    sp_search.add_argument("--limit", type=int, default=20)
    sp_search.add_argument("--module", default="", help="Boost chunks of this module")
    sp_search.add_argument(
        "--allow-remote",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Use a non-loopback openai-compatible endpoint; only if the human set "
        "index.allow_remote. --no-allow-remote turns it off for this run",
    )
    sp_search.add_argument("--openai-base-url", default="", help="For openai-compatible")
    sp_search.add_argument("--openai-api-key", default="", help="For openai-compatible")

    sp_eval = add(sub, "search-eval", help="Measure recall@10 of search on a query set")
    sp_eval.add_argument("queries", help='JSONL lines of {"q": ..., "expect": [paths]}')
    sp_eval.add_argument(
        "path",
        nargs="?",
        default=None,
        help="Repository root (default: resolved project or cwd)",
    )
    sp_eval.add_argument(
        "--state-dir",
        dest="eval_state_dir",
        default=None,
        help="Write index.db here instead of <repo>/.agentplane (a temporary dir for a fixture)",
    )
    sp_eval.add_argument("--provider", default="auto", choices=("auto", "none", "stub"))

    # project
    sp_proj = add(sub, "project", help="Manage project registry")
    proj_sub = sp_proj.add_subparsers(dest="proj_cmd", required=True)
    add(proj_sub, "list")
    sp_padd = add(proj_sub, "add")
    sp_padd.add_argument("path")
    sp_padd.add_argument("--id", dest="project_id", default=None)
    sp_padd.add_argument("--name", default=None)
    sp_prem = add(proj_sub, "remove")
    sp_prem.add_argument("project_id")

    add(sub, "whoami", help="Show resolved project, source, and identity")

    sp_join = add(sub, "join", help="Print a paste prompt for a new chat")
    sp_join.add_argument("--role", required=True, help="Role the chat will take")
    sp_join.add_argument("--module", default=None, help="Optional module the chat owns")
    sp_join.add_argument(
        "--id",
        dest="join_agent_id",
        default=None,
        help="Agent id (default: <role>-1)",
    )

    sp_skill = add(sub, "skill", help="List or show the team skills (read-only)")
    skill_sub = sp_skill.add_subparsers(dest="skill_cmd", required=True)
    add(skill_sub, "list", help="One line per skill: name and when to use it")
    sp_skill_show = add(skill_sub, "show", help="Print one skill")
    sp_skill_show.add_argument("name")

    sp_serve = add(sub, "serve", help="Run the local daemon")
    sp_serve.add_argument("--port", type=int)
    sp_serve.add_argument("--rotate", action="store_true")
    sp_serve.add_argument("--interval", type=float, default=10.0)
    sp_serve.add_argument(
        "--detach",
        action="store_true",
        help="Start the daemon in the background and return",
    )
    sp_serve.add_argument(
        "--restart",
        action="store_true",
        help="With --detach, from a terminal: restart the daemon and print a new dashboard link",
    )

    sp_dashboard = add(
        sub,
        "dashboard",
        help="From a terminal: restart the daemon, print a new dashboard link, and open it",
    )
    sp_dashboard.add_argument("--port", type=int)

    add(sub, "upgrade", help="Apply database migrations")
    sp_un = add(sub, "uninstall", help="Remove hook and MCP config written by init")
    sp_un.add_argument("--purge", action="store_true", help="Also delete the project state files")
    add(sub, "self-test", help="Isolated smoke run on a temporary database")

    sp_master = add(sub, "master", help="Master intake, scope check, and controller")
    master_sub = sp_master.add_subparsers(dest="master_cmd", required=True)
    add(master_sub, "intake")
    add(master_sub, "scope-check")
    add(master_sub, "tick")
    add(master_sub, "controller")

    sp_bind = add(sub, "bind", help="Bind session id to agent id")
    sp_bind.add_argument("--agent", required=True)
    sp_bind.add_argument("--session", required=True)
    sp_bind.add_argument("--runtime", default="cli")

    # agent
    sp_ag = add(sub, "agent", help="Agent registry and heartbeat")
    ag_sub = sp_ag.add_subparsers(dest="ag_cmd", required=True)
    sp_ag_reg = add(ag_sub, "register")
    sp_ag_reg.add_argument("--id", required=True)
    sp_ag_reg.add_argument("--role", default="coding")
    sp_ag_reg.add_argument(
        "--tier", default=None, help="Kept when omitted (new agent: worker); master needs the human"
    )
    sp_ag_reg.add_argument("--parent", default=None)
    sp_ag_reg.add_argument("--runtime", default="cli")
    sp_ag_reg.add_argument("--module", default=None, help="Module for the returned context pack")
    sp_ag_list = add(ag_sub, "list")
    sp_ag_list.add_argument("--all", action="store_true", help="Also list agents not at work")
    sp_ag_rm = add(ag_sub, "remove", help="Master or human: remove old agents; history stays")
    which = sp_ag_rm.add_mutually_exclusive_group(required=True)
    which.add_argument("--id", help="One agent not seen for 7 days with no open work")
    which.add_argument("--old", action="store_true", help="Every such agent")
    sp_ag_fin = add(ag_sub, "finish", help="Master or human: say an agent's work is done")
    sp_ag_fin.add_argument("--id", required=True)
    sp_ag_reo = add(ag_sub, "reopen", help="Master or human: undo agent finish")
    sp_ag_reo.add_argument("--id", required=True)
    sp_ag_grant = add(ag_sub, "grant", help="Human only: set a registered agent's tier")
    sp_ag_grant.add_argument("id")
    sp_ag_grant.add_argument("--tier", required=True, choices=PLANE_TIERS)
    sp_ag_hb = add(ag_sub, "heartbeat")
    sp_ag_hb.add_argument("--status", required=True)
    sp_ag_hb.add_argument("--note", default="")

    sp_cp = add(sub, "checkpoint", help="Write a session handoff for a module")
    sp_cp.add_argument("--module", required=True)
    sp_cp.add_argument("--done", nargs="*", default=[])
    sp_cp.add_argument("--state", nargs="*", default=[])
    sp_cp.add_argument("--next", dest="next_steps", nargs="*", default=[])
    sp_cp.add_argument("--blockers", nargs="*", default=[])
    sp_cp.add_argument("--failed", nargs="*", default=[])
    sp_cp.add_argument("--decisions", nargs="*", default=[])
    sp_cp.add_argument("--files", nargs="*", default=[])

    sp_resume = add(sub, "resume", help="Show the latest checkpoints for a module")
    sp_resume.add_argument("--module", default=None)
    sp_resume.add_argument("--agent", default=None)
    sp_resume.add_argument("--limit", type=int, default=3)

    sp_ho = add(sub, "handover", help="Show what the board and git know about a task")
    sp_ho.add_argument("--task", required=True, help="Task id")

    add(sub, "git", help="Show unfinished work in each folder of the project; changes nothing")

    sp_ctx = add(
        sub,
        "context",
        help="Build a context pack for a module, role, or task (needs --as)",
        description="--as <agent-id> or AGENT_PLANE_AGENT_ID is required.",
    )
    sp_ctx.add_argument(
        "--module", default=None, help="One of --module, --role or --task is required"
    )
    sp_ctx.add_argument(
        "--role", default=None, help="One of --module, --role or --task is required"
    )
    sp_ctx.add_argument(
        "--task", default=None, help="One of --module, --role or --task is required"
    )
    sp_ctx.add_argument("--budget", type=int, default=4000)
    sp_ctx.add_argument(
        "--section", default=None, help="Print one section whole, e.g. one the pack omitted"
    )

    sp_quiz = add(sub, "quiz", help="Score a context pack against its onboarding quiz")
    sp_quiz.add_argument("--module", default=None)
    sp_quiz.add_argument("--quiz", default=None, help="Quiz file (.agentplane/quiz.toml)")
    sp_quiz.add_argument("--budget", type=int, default=4000)
    quiz_mode = sp_quiz.add_mutually_exclusive_group()
    quiz_mode.add_argument(
        "--print", action="store_true", dest="show", help="Print pack and questions, no key"
    )
    quiz_mode.add_argument("--answers", default=None, help="Grade a JSON answers file")

    sp_know = add(sub, "knowledge", help="Knowledge queue and evidence sweep")
    know_sub = sp_know.add_subparsers(dest="know_cmd", required=True)
    add(know_sub, "needs-review", help="List entries in needs_review (curator queue)")
    add(know_sub, "sweep-evidence", help="Flag active entries whose evidence hash drifted")
    sp_restore = add(know_sub, "restore", help="Confirm a needs_review entry again")
    sp_restore.add_argument("--id", required=True)
    sp_restore.add_argument("--evidence", nargs="*", default=[], help="path or path:start-end")
    lesson_verbs.add_parsers(know_sub, add)

    # sync & listen & status
    sp_sync = add(sub, "sync", help="Sync unread events, tasks, gates, and inbox")
    sp_sync.add_argument("--advance", action="store_true")
    sp_sync.add_argument("--limit", type=int, default=20)

    sp_listen = add(sub, "listen", help="Block until a wake arrives for --as")
    sp_listen.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        action=_TypedTimeout,
        help="Seconds to wait (default 7200, two hours; a hook wait has no limit unless given)",
    )
    sp_listen.add_argument(
        "--hook",
        choices=["claude"],
        help="Wait as this app's hook for the chat named on stdin: exit 2 with a notice, "
        "otherwise exit 0 and print nothing",
    )
    sp_listen.set_defaults(typed_timeout=None)

    sp_status = add(sub, "status", help="Show agent declared status and observed activity")
    sp_status.add_argument("--all", action="store_true", help="Also list old, hidden agents")

    # ask / reply / thread
    sp_ask = add(sub, "ask", help="Ask or order another agent")
    sp_ask.add_argument("--to", required=True)
    sp_ask.add_argument("--question", required=True)
    sp_ask.add_argument("--order", action="store_true")
    sp_ask.add_argument("--deadline", type=minutes_value, default=30.0)

    sp_rep = add(sub, "reply", help="Reply in a thread")
    sp_rep.add_argument("--thread", "--id", dest="thread", required=True, help="The thread id")
    sp_rep.add_argument("--status", required=True)
    sp_rep.add_argument("--body", required=True)
    sp_rep.add_argument(
        "--eta",
        type=minutes_value,
        default=None,
        help="Minutes (5 or 5m); required with --status working",
    )

    sp_th = add(sub, "thread", help="Thread commands")
    th_sub = sp_th.add_subparsers(dest="th_cmd", required=True)
    sp_th_list = add(th_sub, "list")
    sp_th_list.add_argument("--status", default=None)
    sp_th_show = add(th_sub, "show")
    sp_th_show.add_argument("--id", "--thread", dest="id", required=True, help="The thread id")
    sp_th_close = add(th_sub, "close")
    closing = sp_th_close.add_mutually_exclusive_group(required=True)
    closing.add_argument("--id", "--thread", dest="id", help="The thread id")
    closing.add_argument(
        "--answered", action="store_true", help="Every answered thread you asked, at once"
    )
    sp_th_close.add_argument("--note", default="")

    # ticket
    sp_tk = add(sub, "ticket", help="Ticket commands")
    tk_sub = sp_tk.add_subparsers(dest="tk_cmd", required=True)
    sp_tk_list = add(tk_sub, "list")
    sp_tk_list.add_argument("--state", default=None)
    sp_tk_show = add(tk_sub, "show")
    sp_tk_show.add_argument("--id", required=True)
    sp_tk_rc = add(tk_sub, "raise-concern")
    sp_tk_rc.add_argument("--title", required=True)
    sp_tk_rc.add_argument("--body", default="")
    sp_tk_rc.add_argument("--module", default=None)
    sp_tk_rc.add_argument("--evidence", nargs="*", default=[])

    ticket_verbs.add_parsers(add, tk_sub)

    # work (dispatch: materialize, ready queue, assign, one-step packet, blocked ask)
    sp_work = add(sub, "work", help="Work items from approved plans, owners and dispatch packets")
    work_sub = sp_work.add_subparsers(dest="work_cmd", required=True)
    sp_work_mat = add(work_sub, "materialize", help="Create items from an approved plan")
    sp_work_mat.add_argument("--task", required=True)
    sp_work_assign = add(
        work_sub, "assign", help="Propose an owner; with --owner, confirm and send the order"
    )
    sp_work_assign.add_argument("--item", required=True)
    sp_work_assign.add_argument("--owner", default=None)
    sp_work_ready = add(work_sub, "ready", help="List ready work items")
    sp_work_ready.add_argument("--module", default=None)
    sp_work_packet = add(work_sub, "packet", help="Build one subagent packet (does not launch)")
    sp_work_packet.add_argument("--item", required=True)
    sp_work_packet.add_argument("--plane-id", required=True)
    sp_work_packet.add_argument("--objective", default=None)
    sp_work_block = add(work_sub, "block", help="Ask the planner when a step cannot be followed")
    sp_work_block.add_argument("--item", required=True)
    sp_work_block.add_argument("--reason", required=True)
    sp_work_block.add_argument("--planner", default=None)
    sp_work_close = add(work_sub, "close", help="Close a ready item with its knowledge report")
    sp_work_close.add_argument("--item", required=True)
    sp_work_close.add_argument("--knowledge-json", type=_json_object, default=None)

    # goal
    sp_goal = add(sub, "goal", help="Goal commands")
    goal_verbs.add_parsers(add, sp_goal.add_subparsers(dest="goal_cmd", required=True))

    # task
    sp_ts = add(sub, "task", help="Task & gate commands")
    ts_sub = sp_ts.add_subparsers(dest="ts_cmd", required=True)
    sp_ts_list = add(ts_sub, "list")
    sp_ts_list.add_argument("--state", default=None)
    sp_ts_list.add_argument("--assignee", default=None)
    sp_ts_show = add(ts_sub, "show")
    sp_ts_show.add_argument("--id", required=True)
    add(ts_sub, "pending-gates")
    add(ts_sub, "board")
    sp_ts_attach = add(ts_sub, "attach", help="Attach a file or a link to a task")
    sp_ts_attach.add_argument("--id", required=True)
    attached = sp_ts_attach.add_mutually_exclusive_group(required=True)
    attached.add_argument("--file", default=None, help="md, txt, png, jpg, pdf, csv or json")
    attached.add_argument("--link", default=None, help="An http or https address")
    sp_ts_attach.add_argument("--title", default="", help="What the link is")
    sp_ts_attach.add_argument("--snapshot", default=None, help="A copy of what the link shows")
    task_verbs.add_parsers(add, ts_sub)

    # bus
    sp_bus = add(sub, "bus", help="Event bus commands")
    bus_sub = sp_bus.add_subparsers(dest="bus_cmd", required=True)
    sp_bp = add(bus_sub, "publish")
    sp_bp.add_argument("--to", required=True)
    sp_bp.add_argument("--kind", required=True)
    sp_bp.add_argument("--summary", required=True)
    sp_bp.add_argument("--channel", default="chat")
    sp_bp.add_argument(
        "--wake",
        action="store_true",
        help="Wake waiting listeners (broadcasts require human or master)",
    )
    add(bus_sub, "stats", help="Event counts per channel and read cursors")

    talk_verbs.add_parsers(add, th_sub, bus_sub)

    # settings
    sp_set = add(sub, "settings", help="Project settings")
    set_sub = sp_set.add_subparsers(dest="set_cmd", required=True)
    add(set_sub, "show")
    sp_ss = add(set_sub, "set")
    sp_ss.add_argument("key")
    sp_ss.add_argument("value")

    # hook / mcp / doctor
    sp_hk = add(sub, "hook", help="Record a runtime hook event from stdin")
    sp_hk.add_argument("runtime", choices=("claude", "cursor", "antigravity"))
    sp_hk.add_argument("event")

    add(sub, "mcp", help="Removed: MCP is HTTP only (re-run `agentplane init`)")
    add(sub, "mcp-headers", help="Print the daemon auth header for Claude Code's headersHelper")
    add(sub, "doctor", help="Check project, database, and user token config")
    sp_usage = add(sub, "usage", help="Tokens per agent and model per day, and per task")
    sp_usage.add_argument("--days", type=int, default=7)

    for parser in (sp_cp, sp_ctx, sp_sync, sp_listen, sp_ask, sp_rep):
        _show_as_required(parser)
    _mark_as_required(sp_ag, "heartbeat")
    _mark_as_required(sp_th, "close", "extend")
    ticket_cmds = _subcommand_names(sp_tk) - {"list", "show", "concerns"}
    _mark_as_required(sp_tk, *sorted(ticket_cmds))
    _mark_as_required(sp_work, "assign", "block", "close")
    _mark_as_required(sp_goal, "create")
    task_cmds = _subcommand_names(sp_ts) - {"list", "show", "pending-gates", "board"}
    _mark_as_required(sp_ts, *sorted(task_cmds))
    _mark_as_required(sp_bus, "publish", "poll")
    know_cmds = _subcommand_names(sp_know) - {"needs-review", "sweep-evidence", "queue", "log"}
    _mark_as_required(sp_know, *sorted(know_cmds))
    return p


def _subcommand_names(parser: argparse.ArgumentParser) -> set[str]:
    """The subcommand names registered on ``parser``."""
    for action in parser._actions:
        choices = getattr(action, "choices", None)
        if isinstance(choices, dict):
            return set(choices)
    return set()


def _run_command(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    cwd: Path,
    clock: Clock,
    project_out: list[ResolvedProject] | None = None,
) -> tuple[int, Any, ResolvedProject | None]:
    """Run one command. ``project_out`` gets the project as soon as it is resolved (K14c),
    so an error raised later still names the project it ran against."""
    now = iso(clock())
    cfg = args.config
    cmd = args.cmd
    # ``--as`` is self-declared, so a claim to be the human counts only at a terminal.
    claimed = (args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or "").strip()
    require_human_terminal(claimed)

    if cmd == "skill":
        # Read-only and project-free: the skill files ship in the package.
        return 0, skill_verbs.run(args), None

    if cmd == "init":
        given = Path(args.path or ".").expanduser()
        repo = (given if given.is_absolute() else cwd / given).resolve()
        work_main = linked_work_main(repo)
        if work_main is not None:
            quoted = shlex.quote(str(work_main))
            if (work_main / ".agentplane" / "plane.db").is_file():
                return (
                    1,
                    {
                        "setup": {
                            "ok": False,
                            "detail": (
                                f"This project is set up already at {quoted}. "
                                "agentplane commands work from this folder as they are."
                            ),
                        }
                    },
                    None,
                )
            return (
                1,
                {
                    "setup": {
                        "ok": False,
                        "next": f"agentplane init {quoted}",
                        "note": f" The main checkout is {quoted}.",
                    }
                },
                None,
            )
        # Refuse a port that cannot work before anything is written.
        port = args.port or configured_port(cfg)
        running = read_daemon_pid(cfg)
        if running is not None and port != configured_port(cfg):
            raise ValueError(
                f"the daemon (pid {running}) is running on port {configured_port(cfg)}. "
                f"next: kill {running}, then agentplane init --port {port}"
            )
        blocked = port_blocked(port, cfg)
        if blocked is not None:
            return 1, {"daemon": {"ok": False, "detail": blocked}}, None
        lessons = init_offers.lessons_source(repo, args.lessons, cwd)
        sdir = repo / ".agentplane"
        refuse_symlinked_state_dir(sdir)
        at = _database_version(sdir)
        if 0 < at < LATEST_VERSION:
            raise OlderDatabaseError(at, LATEST_VERSION)  # before any file is written
        pid = preview_project_id(repo, args.project_id, cfg)
        scan_info, scanned = _init_scan(repo, sdir, skip=bool(args.no_scan))
        planned = _init_plan(repo, project_id=pid, port=port)
        if not _init_consent(planned, map_offered=bool(scan_info["offered"]), yes=bool(args.yes)):
            command = _init_yes_command(cfg, None if repo == cwd.resolve() else repo)
            note = (
                ""
                if command.endswith(" --yes")
                else " (in a terminal, --autostart adds a login item)"
            )
            return 1, {"setup": {"ok": False, "next": command, "note": note}}, None
        sdir.mkdir(parents=True, exist_ok=True)
        # Before the database exists, so it is never visible to ``git add``.
        ensure_state_gitignore(sdir)
        with write_connection(sdir) as conn:
            settings_repo.set_setting(conn, "project_name", repo.name, now=now)
        rec = add_project(repo, project_id=pid, name=args.name, config_path=cfg)
        ensure_bearer_token(cfg, port=args.port)
        resolved = resolve_project(project_arg=rec.id, env={}, cwd=cwd, config_path=cfg)
        summary: dict[str, Any] = dict(rec.to_summary())
        notice = candidates_git_notice(repo)
        if notice is not None:
            # git already tracks candidates.jsonl: init does not touch git; the human runs this.
            summary["knowledge_git"] = f"candidates.jsonl is tracked by git; you run: {notice}"
        _init_write_map(sdir, scan_info, scanned)
        try:
            summary["client"] = _init_apply(
                repo, planned, state_dir=sdir, project_id=rec.id, clock=clock
            )
        except ClientConfigError as err:
            err.resolved = resolved
            raise
        summary["modules"] = scan_info
        # The link is held back so that it can be the last thing on screen.
        link = _HeldLink()
        daemon = start_detached(port=port, config_path=cfg, link_to=link)
        summary["daemon"] = daemon
        if not daemon["ok"]:
            return 1, summary, resolved
        summary["autostart"] = _init_autostart(
            config_path=cfg,
            yes=bool(args.yes),
            force=bool(args.autostart),
            skip=bool(args.no_autostart),
        )
        trial_note = str(summary["autostart"].get("detail") or "")
        if "no login item was installed" in trial_note:
            sys.stderr.write(trial_note + "\n")
        summary.update(
            init_offers.run_offers(
                repo,
                lessons=lessons,
                build_index=bool(args.index),
                skip_index=bool(args.no_scan),
                yes=bool(args.yes),
                lock_dir=(cfg or default_config_path()).parent,
                ask=_answer,
                ask_line=_typed,
                human_via=terminal_human(claimed),
                clock=clock,
                config=cfg,
            )
        )
        summary[_FOOTER] = _init_next_steps(
            repo,
            daemon,
            link.getvalue(),
            autostart=summary["autostart"],
            config=cfg if _trial_config(cfg) else None,
        )
        return 0, summary, resolved

    if cmd == "scan":
        scan_resolved: ResolvedProject | None
        if args.path:
            refuse_symlinked_state_dir(Path(args.path).expanduser())
            repo = Path(args.path).expanduser().resolve()
            scan_resolved = None
        else:
            scan_resolved = resolve_project(
                project_arg=args.project, env=env, cwd=cwd, config_path=cfg
            )
            repo = scan_resolved.repo_path
        try:
            result = scan_service.run_scan(repo)
        except ScanError as err:
            raise ValueError(str(err)) from err
        written = scan_service.write_scan_outputs(result, repo / ".agentplane")
        included = sum(1 for f in result.files if not f.excluded)
        summary = {
            "root": result.root,
            "tracked_files": len(result.files),
            "included_files": included,
            "languages": {k: v.get("files", 0) for k, v in result.languages.items()},
            "modules": [m.name for m in result.modules],
            "symbols": len(result.symbols),
            "docs": len(result.docs),
            "tests": len(result.tests),
            "written": written,
        }
        if args.accept:
            if not sys.stdin.isatty():
                raise ForbiddenError("accepting the module map needs an interactive terminal")
            summary["accepted"] = scan_service.promote_modules(repo / ".agentplane")
        return 0, summary, scan_resolved

    if cmd == "index":
        index_resolved: ResolvedProject | None
        if args.path:
            refuse_symlinked_state_dir(Path(args.path).expanduser())
            repo = Path(args.path).expanduser().resolve()
            index_resolved = None
        else:
            index_resolved = resolve_project(
                project_arg=args.project, env=env, cwd=cwd, config_path=cfg
            )
            repo = index_resolved.repo_path
        allow_remote = _index_allow_remote(repo, index_resolved, flag=args.allow_remote)
        try:
            provider = get_provider(
                args.provider,
                allow_remote=allow_remote,
                openai_base_url=str(args.openai_base_url or ""),
                openai_api_key=str(args.openai_api_key or ""),
            )
        except ValueError as err:
            raise ValueError(str(err)) from err
        local_model = loads_local_model(provider.name)
        lock_path = (cfg or default_config_path()).parent / LOCK_NAME
        with model_slot(lock_path) if local_model else nullcontext(True) as free:
            if not free:
                raise ValueError(
                    f"another local model job holds {lock_path}; retry later or use --provider none"
                )
            sys.stderr.write("reading the files to index...\n")
            try:
                summary = index_service.sync_index(
                    repo,
                    state_dir=repo / ".agentplane",
                    provider=provider,
                    force=bool(args.force),
                    should_pause=memory_pressure if local_model else None,
                    progress=init_offers.progress_line(),
                )
            except (ScanError, RuntimeError) as err:
                raise ValueError(str(err)) from err
        if summary["paused"]:
            summary["note"] = init_offers.pause_note(
                summary["pending"],
                _index_again(args, repo, provider.name, cfg),
                with_key=bool(args.openai_api_key),
            )
        return 0, summary, index_resolved

    if cmd == "search":
        search_resolved: ResolvedProject | None
        if args.path:
            refuse_symlinked_state_dir(Path(args.path).expanduser())
            repo = Path(args.path).expanduser().resolve()
            search_resolved = None
        else:
            search_resolved = resolve_project(
                project_arg=args.project, env=env, cwd=cwd, config_path=cfg
            )
            repo = search_resolved.repo_path
        state_dir = repo / ".agentplane"
        # No index yet: say so, and do not create an empty index.db by searching.
        indexed = (state_dir / "index.db").is_file()
        provider = cast(
            "EmbeddingProvider | None",
            query_provider(
                index_service.stored_providers(state_dir) if indexed else set(),
                allow_remote=_index_allow_remote(repo, search_resolved, flag=args.allow_remote),
                openai_base_url=str(args.openai_base_url or ""),
                openai_api_key=str(args.openai_api_key or ""),
            ),
        )
        found: list[dict[str, Any]] = []
        if indexed:
            local_model = provider is not None and loads_local_model(provider.name)
            lock_path = (cfg or default_config_path()).parent / LOCK_NAME
            with model_slot(lock_path) if local_model else nullcontext(True) as free:
                hits = index_service.search(
                    state_dir,
                    args.query,
                    provider=provider if free else None,
                    module=str(args.module or ""),
                    limit=int(args.limit),
                )
            found = [hit.as_dict() for hit in hits]
        provider_name = provider.name if provider is not None else "none"
        return (
            0,
            {"query": args.query, "hits": found, "indexed": indexed, "provider": provider_name},
            search_resolved,
        )

    if cmd == "search-eval":
        eval_resolved: ResolvedProject | None
        if args.path:
            refuse_symlinked_state_dir(Path(args.path).expanduser())
            repo = Path(args.path).expanduser().resolve()
            eval_resolved = None
        else:
            eval_resolved = resolve_project(
                project_arg=args.project, env=env, cwd=cwd, config_path=cfg
            )
            repo = eval_resolved.repo_path
        eval_dir = Path(args.eval_state_dir).expanduser().resolve() if args.eval_state_dir else None
        provider = get_provider(args.provider)
        local_model = loads_local_model(provider.name)
        lock_path = (cfg or default_config_path()).parent / LOCK_NAME
        try:
            queries = search_eval.load_queries(cwd / args.queries)
            with model_slot(lock_path) if local_model else nullcontext(True) as free:
                if not free:
                    raise ValueError(f"another local model job holds {lock_path}; retry later")
                report = search_eval.evaluate(
                    repo,
                    queries,
                    state_dir=eval_dir,
                    provider=provider,
                    should_pause=memory_pressure if local_model else None,
                )
        except (OSError, ScanError, RuntimeError) as err:
            raise ValueError(str(err)) from err
        return 0, report, eval_resolved

    if cmd == "project":
        if args.proj_cmd == "list":
            listed = [
                {**r.to_summary(), "readable": not unreadable_reason(r.state_dir)}
                for r in list_projects(cfg)
            ]
            return 0, listed, None
        if args.proj_cmd == "add":
            rec = add_project(
                args.path, project_id=args.project_id, name=args.name, config_path=cfg
            )
            return 0, rec.to_summary(), None
        if args.proj_cmd == "remove":
            return 0, {"removed": remove_project(args.project_id, cfg)}, None

    if cmd == "serve":
        argv = [] if args.port is None else ["--port", str(args.port)]
        argv.extend(["--interval", str(args.interval)])
        if args.rotate:
            argv.append("--rotate")
        if args.detach:
            argv.append("--detach")
        if args.restart:
            argv.append("--restart")
        if cfg is not None:
            argv.extend(["--config", str(cfg)])
        return serve_main(argv), None, None

    if cmd == "dashboard":
        argv = [] if args.port is None else ["--port", str(args.port)]
        if cfg is not None:
            argv.extend(["--config", str(cfg)])
        return dashboard_main(argv), None, None

    if cmd == "self-test":
        return 0, _run_self_test(clock), None

    if cmd == "mcp":
        sys.stderr.write(
            "agentplane mcp: the stdio MCP server was removed. MCP is HTTP only: "
            "re-run `agentplane init` to update .mcp.json, and start the daemon with "
            "`agentplane serve --detach`.\n"
        )
        return 2, None, None

    resolved = resolve_project(project_arg=args.project, env=env, cwd=cwd, config_path=cfg)
    if project_out is not None:
        project_out.append(resolved)
    sdir = resolved.state_dir
    actor_hint = (args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or "").strip() or None
    http_hit = execute_over_http(args, resolved, cfg, actor=actor_hint)
    if http_hit is not None:
        return http_hit[0], http_hit[1], resolved

    if cmd == "whoami":
        actor = args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or None
        return 0, {"project": resolved.to_meta(), "agent_id": actor}, resolved

    if cmd == "join":
        role = str(args.role).strip()
        if not role:
            raise ValueError("--role is required")
        return (
            0,
            join_payload(
                project_id=resolved.id,
                role=role,
                agent_id=args.join_agent_id,
                module=args.module,
                state_dir=sdir,
            ),
            resolved,
        )

    if cmd == "doctor":
        try:
            report = _doctor_report(resolved, config_path=cfg, clock=clock)
        except NewerDatabaseError as err:
            # Another check read the database first: still say ahead, not behind.
            report = {
                "ok": False,
                "message": (
                    f"schema version {err.found} is ahead of this agentplane ({err.program})"
                ),
                "checks": [
                    _check(
                        "schema",
                        False,
                        f"schema version {err.found} is ahead of this agentplane ({err.program}). "
                        "Nothing was changed. next: upgrade agentplane",
                        "upgrade agentplane",
                    )
                ],
            }
        return (0 if report["ok"] else 1), report, resolved

    if cmd == "upgrade":
        _require_database_to_upgrade(
            sdir, project_arg=args.project, config_path=cfg, repo=resolved.repo_path
        )
        _upgrade_if_confirmed(sdir)
        with write_connection(sdir) as conn:
            version = schema_version(conn)
        return 0, {"schema_version": version}, resolved

    if cmd == "uninstall":
        return 0, _uninstall(resolved, cfg, purge=bool(args.purge)), resolved

    if cmd == "master":
        rc_master, master_result = _run_master(args, resolved, sdir, clock)
        return rc_master, master_result, resolved

    if cmd == "hook":
        raw = sys.stdin.read().strip()
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            log.debug("hook input is not JSON; nothing recorded")
            return 0, {"recorded": False}, resolved
        if not isinstance(payload, dict):
            payload = {}
        ok = handle_hook(args.runtime, args.event, payload, state_dir=sdir, clock=clock)
        hook_out: dict[str, Any] = {"recorded": ok}
        mapped = EVENT_MAP.get(args.runtime, {}).get(args.event)
        if mapped == "session_end" and database_file(sdir).exists():
            with read_connection(sdir) as conn:
                leaving = sessions_repo.resolve_session(conn, _session_id(payload))
            if leaving:
                signoff.at_session_end(sdir, leaving, clock=clock)
                git_coordination.look(sdir, leaving, moment="when its chat ended", clock=clock)
        if mapped == "session_start":
            start_pack = for_session_start(
                _session_id(payload),
                root=resolved.repo_path,
                state_dir=sdir,
                listener_health=FileListenerHealth(sdir),
            )
            if start_pack is not None:
                hook_out["pack"] = _pack_dict(start_pack)
                # Cursor (and clients that honor it) inject this into the first turn.
                hook_out["additional_context"] = start_pack.text
            elif hint := _bind_hint(args.runtime, _session_id(payload), sdir):
                hook_out["additional_context"] = hint
        if mapped == "post_tool" and args.runtime == "claude":
            notice = delivery.notice(sdir, _session_id(payload), clock=clock)
            if notice:
                hook_out["post_tool_context"] = notice
        if mapped == "stop":
            hook_out["reminder"] = _STOP_REMINDER
            if args.runtime == "cursor":
                hook_out["followup_message"] = _STOP_REMINDER
        return 0, hook_out, resolved

    if cmd == "bind":
        with write_connection(sdir) as conn:
            sessions_repo.bind_session(
                conn, args.session, args.agent, runtime=args.runtime, now=now
            )
            bind_row = agents_repo.get_agent(conn, args.agent)
        bind_role: str | None = None
        if bind_row is not None and isinstance(bind_row.get("role"), str):
            bind_role = bind_row["role"]
        bind_pack = for_registration(
            args.agent,
            role=bind_role,
            root=resolved.repo_path,
            state_dir=sdir,
            listener_health=FileListenerHealth(sdir),
        )
        return (
            0,
            {
                "session_id": args.session,
                "agent_id": args.agent,
                "pack": _pack_dict(bind_pack),
            },
            resolved,
        )

    if cmd == "checkpoint":
        actor = _identity(args, env)
        # A newer database is refused before anything is written, the checkpoint file included.
        if database_file(resolved.state_dir).exists():
            with read_connection(resolved.state_dir):
                pass
        cp = write_checkpoint(
            root=resolved.repo_path,
            agent=actor,
            module=args.module,
            done=list(args.done),
            state=list(args.state),
            next_steps=list(args.next_steps),
            blockers=list(args.blockers),
            failed=list(args.failed),
            decisions=list(args.decisions),
            files=list(args.files),
            clock=clock,
        )
        return (
            0,
            {
                "id": cp.id,
                "path": cp.path,
                "at": cp.at,
                "agent": cp.agent,
                "module": cp.module,
                "summary": cp.summary,
                "next": list(cp.next),
                "failed": list(cp.failed),
            },
            resolved,
        )

    if cmd == "resume":
        rows = list_checkpoints(
            resolved.repo_path,
            module=args.module,
            agent=args.agent,
            limit=args.limit,
        )
        return (
            0,
            [
                {
                    "id": row.id,
                    "path": row.path,
                    "at": row.at,
                    "agent": row.agent,
                    "module": row.module,
                    "summary": row.summary,
                    "next": list(row.next),
                    "failed": list(row.failed),
                }
                for row in rows
            ],
            resolved,
        )

    if cmd == "context":
        actor = _identity(args, env)
        role = args.role
        if args.section and not (args.module or role or args.task):
            # A hand-typed --section names no selector, so pick the agent's role.
            role = _agent_role(sdir, actor)
        ctx_pack = pack(
            actor or "unknown",
            module=args.module,
            role=role,
            task=args.task,
            budget=args.budget,
            section=args.section,
            root=resolved.repo_path,
            state_dir=sdir,
            listener_health=FileListenerHealth(sdir),
        )
        return 0, _pack_dict(ctx_pack), resolved

    if cmd == "quiz":
        quiz_path = (
            Path(args.quiz) if args.quiz else resolved.repo_path / ".agentplane" / "quiz.toml"
        )
        if args.show:
            prompts = quiz_prompt(
                quiz_path,
                root=resolved.repo_path,
                state_dir=sdir,
                module=args.module,
                budget=args.budget,
            )
            return 0, {"modules": prompts}, resolved
        scores = run_quiz(
            quiz_path,
            root=resolved.repo_path,
            state_dir=sdir,
            module=args.module,
            budget=args.budget,
            answers=load_answers(Path(args.answers)) if args.answers else None,
        )
        passed = all(item.passed for item in scores)
        report = {
            "mode": "graded" if args.answers else "coverage",
            "passed": passed,
            "modules": [{**asdict(item), "passed": item.passed} for item in scores],
        }
        return (0 if passed else 1), report, resolved

    if cmd == "knowledge":
        store = _knowledge(resolved, clock=clock)
        if args.know_cmd == "needs-review":
            return 0, store.needs_review_queue(), resolved
        if args.know_cmd == "sweep-evidence":
            return 0, store.sweep_evidence(resolved.repo_path), resolved
        if args.know_cmd == "restore":
            by, at_terminal = lesson_verbs.lesson_actor(args, env)
            entry = store.restore(
                args.id,
                by=by,
                root=resolved.repo_path,
                evidence=args.evidence,
                at_terminal=at_terminal,
            )
            return 0, entry.as_dict(), resolved
        return 0, lesson_verbs.run(args, store, resolved.repo_path, env), resolved

    if cmd == "agent":
        if args.ag_cmd == "grant":
            actor = args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or ""
            with write_connection(sdir) as conn:
                granted = grant_tier(
                    conn, args.id, args.tier, human_via=terminal_human(actor.strip()), now=now
                )
            return 0, granted, resolved
        if args.ag_cmd in ("finish", "reopen"):
            actor = (args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or "").strip()
            via = terminal_human(actor)
            if args.ag_cmd == "reopen":
                reopened = finishing.reopen(sdir, args.id, actor=actor, human_via=via, clock=clock)
                return 0, reopened, resolved
            ended = finishing.finish(
                sdir,
                args.id,
                actor=actor,
                human_via=via,
                listener_health=FileListenerHealth(sdir),
                clock=clock,
            )
            return 0, ended, resolved
        if args.ag_cmd == "remove":
            actor = (args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or "").strip()
            via = terminal_human(actor)
            health = FileListenerHealth(sdir)
            if args.old:
                swept = roster.remove_old_agents(
                    sdir, actor=actor, human_via=via, listener_health=health, clock=clock
                )
                return 0, swept, resolved
            one = roster.remove_agent(
                sdir, args.id, actor=actor, human_via=via, listener_health=health, clock=clock
            )
            return 0, one, resolved
        if args.ag_cmd == "register":
            actor = args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or ""
            with write_connection(sdir) as conn:
                register_agent(
                    conn,
                    agent_id=args.id,
                    role=args.role,
                    tier=args.tier,
                    parent_agent=args.parent,
                    runtime=args.runtime,
                    session_ref=None,
                    status="idle",
                    owned_paths=[],
                    metadata={},
                    human_via=terminal_human(actor.strip()),
                    now=now,
                )
                reg_row = agents_repo.get_agent(conn, args.id)
                in_use = name_in_use_warning(
                    conn,
                    agent_id=args.id,
                    session_id=env.get("CLAUDE_CODE_SESSION_ID", "").strip(),
                    listener_health=FileListenerHealth(sdir),
                )
                session = bind_on_register(
                    conn,
                    agent_id=args.id,
                    actor=actor.strip(),
                    session_id=env.get("CLAUDE_CODE_SESSION_ID", "").strip(),
                    listener_health=FileListenerHealth(sdir),
                    now=now,
                )
            reg_pack = for_registration(
                args.id,
                role=args.role,
                module=args.module,
                root=resolved.repo_path,
                state_dir=sdir,
                listener_health=FileListenerHealth(sdir),
            )
            out = dict(reg_row) if isinstance(reg_row, dict) else {"agent_id": args.id}
            out["pack"] = _pack_dict(reg_pack)
            out["session"] = session
            if in_use:
                out["warning"] = in_use
                sys.stderr.write(f"warning: {in_use}\n")
            return 0, out, resolved
        if args.ag_cmd == "list":
            if not database_file(sdir).exists():
                return 0, [], resolved
            with read_connection(sdir) as conn:
                return 0, agents_repo.list_agents(conn), resolved
        if args.ag_cmd == "heartbeat":
            if args.status not in _DECLARED_STATUSES:
                raise InvalidStatusError(
                    f"status must be one of {_DECLARED_STATUSES}",
                    details={"allowed": list(_DECLARED_STATUSES)},
                )
            actor = _identity(args, env)
            res = Talk(sdir, knowledge=_knowledge(resolved, clock=clock), clock=clock).post_status(
                actor, args.status, note=args.note
            )
            return 0, res, resolved

    if cmd == "sync":
        actor = _identity(args, env)
        res = WorkflowEngine(
            sdir, clock=clock, knowledge=_knowledge(resolved, clock=clock)
        ).sync_agent(actor, advance_cursor=bool(args.advance), limit=args.limit)
        return 0, res, resolved

    if cmd == "listen":
        actor = _identity(args, env)
        rc, msg = run_listener(
            sdir,
            actor,
            timeout_s=args.timeout,
            clock=clock,
            session_id=env.get("CLAUDE_CODE_SESSION_ID", "").strip(),
        )
        return rc, msg, resolved

    if cmd == "status":
        st = monitor.status(state_dir=sdir, clock=clock, listener_health=FileListenerHealth(sdir))
        text = monitor.format_status(st, show_all=args.all)
        return 0, st if args.as_json else text, resolved

    if cmd == "handover":
        data = handover.gather(sdir, args.task)
        return 0, data if args.as_json else handover_verbs.render(data), resolved

    if cmd == "git":
        folders = git_coordination.overview(sdir, clock=clock)
        return 0, folders if args.as_json else handover_verbs.render_git(folders), resolved

    sink = _knowledge(resolved, clock=clock)

    if cmd == "ask":
        actor = _identity(args, env)
        res = Talk(sdir, knowledge=sink, clock=clock).ask(
            actor,
            args.to,
            args.question,
            kind="order" if args.order else "ask",
            deadline_minutes=args.deadline,
        )
        return 0, res, resolved

    if cmd == "reply":
        actor = _identity(args, env)
        res = Talk(sdir, knowledge=sink, clock=clock).reply(
            args.thread, actor, status=args.status, body=args.body, eta_minutes=args.eta
        )
        return 0, res, resolved

    if cmd == "thread":
        t_svc = Talk(sdir, knowledge=sink, clock=clock)
        if args.th_cmd == "list":
            # The text answer counts what it cuts; --json keeps its own limit.
            asked = 50 if args.as_json else render.ASKED_ROWS
            return 0, t_svc.list(status=args.status, limit=asked), resolved
        if args.th_cmd == "show":
            return 0, t_svc.show(args.id), resolved
        if args.th_cmd == "close":
            if args.answered:
                closed = t_svc.close_answered(_identity(args, env), note=args.note)
                return 0, {"closed": closed}, resolved
            return 0, t_svc.close(args.id, _identity(args, env), note=args.note), resolved
        if args.th_cmd == "extend":
            return 0, talk_verbs.extend(args, t_svc, actor=_identity(args, env)), resolved

    if cmd == "ticket":
        tk_svc = TicketDesk(sdir, knowledge=sink, clock=clock, repo_path=resolved.repo_path)
        if args.tk_cmd == "list":
            return 0, tk_svc.list(state=args.state), resolved
        if args.tk_cmd == "show":
            return 0, tk_svc.show(args.id), resolved
        if args.tk_cmd == "raise-concern":
            res = tk_svc.raise_concern(
                _identity(args, env),
                args.title,
                body=args.body,
                module=args.module,
                evidence=list(args.evidence),
            )
            return 0, res, resolved
        if args.tk_cmd == "concerns" and not args.as_json:
            wanted = None if args.status == "all" else args.status
            found = tk_svc.list_concerns(status=wanted, limit=render.ASKED_ROWS)
            return 0, found, resolved
        actor = "" if args.tk_cmd == "concerns" else _identity(args, env)
        wf = WorkflowEngine(sdir, clock=clock, knowledge=sink)
        return 0, ticket_verbs.run(args, tk_svc, wf, actor=actor), resolved

    if cmd == "work":
        dispatch = DispatchService(
            sdir,
            clock=clock,
            modules_toml=modules_toml_text(resolved),
            listener_health=FileListenerHealth(sdir),
            knowledge=sink,
        )
        if args.work_cmd == "materialize":
            return 0, {"items": dispatch.materialize(args.task)}, resolved
        if args.work_cmd == "assign":
            if not args.owner:
                return 0, {"proposal": dispatch.propose(args.item)}, resolved
            item = dispatch.confirm(args.item, args.owner, by=_identity(args, env))
            return 0, {"item": item}, resolved
        if args.work_cmd == "ready":
            return 0, {"items": dispatch.ready(module=args.module)}, resolved
        if args.work_cmd == "close":
            items = dispatch.complete(
                args.item, by=_identity(args, env), knowledge=args.knowledge_json
            )
            return 0, {"items": items}, resolved
        if args.work_cmd == "packet":
            return (
                0,
                {
                    "packet": dispatch.packet(
                        args.item,
                        plane_id=args.plane_id,
                        objective=args.objective,
                    )
                },
                resolved,
            )
        if args.work_cmd == "block":
            return (
                0,
                dispatch.block(
                    args.item,
                    by=_identity(args, env),
                    reason=args.reason,
                    planner=args.planner,
                ),
                resolved,
            )

    if cmd == "goal":
        wf = WorkflowEngine(sdir, clock=clock, knowledge=sink)
        if args.goal_cmd == "list":
            return 0, wf.list_goals(status=args.status), resolved
        return 0, goal_verbs.create(args, wf, actor=_identity(args, env)), resolved

    if cmd == "task":
        wf = WorkflowEngine(sdir, clock=clock, knowledge=sink)
        if args.ts_cmd == "list":
            asked = 100 if args.as_json else render.ASKED_ROWS
            found = wf.list_tasks(state=args.state, assignee=args.assignee, limit=asked)
            return 0, found, resolved
        if args.ts_cmd == "show":
            return 0, wf.get_task(args.id), resolved
        if args.ts_cmd == "pending-gates":
            return 0, wf.pending_gates(), resolved
        if args.ts_cmd == "board":
            return 0, wf.board_snapshot(), resolved
        if args.ts_cmd == "attach":
            return 0, _attach(args, sdir, cwd, actor=_identity(args, env), clock=clock), resolved
        pulls = PullService(sdir, clock=clock)
        done = task_verbs.run(args, wf, pulls, actor=_identity(args, env), folder=cwd)
        return 0, done, resolved

    if cmd == "usage":
        return 0, usage.report(sdir, days=args.days, clock=clock), resolved

    if cmd == "bus" and args.bus_cmd == "stats":
        if not database_file(sdir).exists():
            return 0, bus.stats(None), resolved
        with read_connection(sdir) as conn:
            return 0, bus.stats(conn), resolved

    if cmd == "bus" and args.bus_cmd == "publish":
        actor = _identity(args, env)
        if is_reserved_event(args.channel, args.kind):
            raise ForbiddenError("gate, system and task events are emitted by the plane only")
        with write_connection(sdir) as conn:
            if (
                args.wake
                and args.to == "all"
                and actor != "human"
                and not is_moderator(conn, actor)
            ):
                raise ForbiddenError("only a human or a master can mark a broadcast to wake")
            res = bus.publish(
                conn,
                channel=args.channel,
                from_agent=actor,
                to_agent=args.to,
                kind=args.kind,
                summary=args.summary,
                now=now,
                payload={"wake": True} if args.wake else None,
            )
        return 0, res, resolved

    if cmd == "bus" and args.bus_cmd == "poll":
        actor = _identity(args, env)
        return 0, talk_verbs.poll(args, sdir, actor=actor, clock=clock), resolved

    if cmd == "bus" and args.bus_cmd == "recent":
        return 0, talk_verbs.recent(args, sdir), resolved

    if cmd == "settings":
        if args.set_cmd == "show":
            if not database_file(sdir).exists():
                return 0, {}, resolved
            with read_connection(sdir) as conn:
                return 0, settings_repo.all_settings(conn), resolved
        if args.set_cmd == "set":
            actor = args.as_agent or env.get("AGENT_PLANE_AGENT_ID") or ""
            with write_connection(sdir) as conn:
                change_setting(
                    conn, args.key, args.value, human_via=terminal_human(actor.strip()), now=now
                )
            return 0, {"key": args.key, "value": args.value}, resolved

    return 64, None, resolved


_POLICY_HEALTH = ("wrong_worktree", "wrong_project", "pr_not_draft", "unowned_paths")
_CLAUDE = ClaudeCodeWriter()
_NEXT_DETACH = "agentplane serve --detach"
_NEXT_UPGRADE = "agentplane upgrade"
_NEXT_LISTEN = "agentplane listen --as"
_NEXT_AUTOSTART = "agentplane init --autostart"


def _autostart_next(config_path: Path | None) -> str:
    """The command that adds a login item, carrying a trial --config when one is in use."""
    if config_path is None:
        return _NEXT_AUTOSTART
    resolved = config_path.expanduser().resolve()
    if resolved == default_config_path().expanduser().resolve():
        return _NEXT_AUTOSTART
    return f"agentplane --config {shlex.quote(str(resolved))} init --autostart"


def _trial_config(config_path: Path | None) -> bool:
    """True when ``--config`` names a file other than the user's own config."""
    if config_path is None:
        return False
    return config_path.expanduser().resolve() != default_config_path().expanduser().resolve()


def _index_again(args: argparse.Namespace, repo: Path, provider: str, config: Path | None) -> str:
    """The command that finishes this index run: same repository, model and config."""
    extra = ["--force"] if args.force else []
    if args.openai_base_url:
        extra += ["--openai-base-url", str(args.openai_base_url)]
    if args.allow_remote is not None:
        extra.append("--allow-remote" if args.allow_remote else "--no-allow-remote")
    return init_offers.index_command(repo, provider, config=config, extra=extra)


def _init_yes_command(config_path: Path | None, repo: Path | None = None) -> str:
    """``init`` without questions, leaving the login item as the human has chosen it.

    ``--yes`` alone installs one, so ``--no-autostart`` is added unless one is wanted.
    """
    wanted = bool((load_user_config(config_path).get("daemon") or {}).get("autostart"))
    target = "" if repo is None else f" {shlex.quote(str(repo))}"
    return f"agentplane init{target} --yes" + ("" if wanted else " --no-autostart")


def _check(name: str, ok: bool, detail: str, next_cmd: str | None) -> dict[str, Any]:
    return {"name": name, "ok": ok, "detail": detail, "next": next_cmd}


def _command_in_groups(groups: list[Any], command: str) -> bool:
    for group in groups:
        if not isinstance(group, dict):
            continue
        entries = group.get("hooks")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict) and entry.get("command") == command:
                return True
    return False


def _doctor_report(
    resolved: ResolvedProject, *, config_path: Path | None, clock: Clock
) -> dict[str, Any]:
    """Check daemon, port, token, client files, hooks, autostart, listeners, and schema.

    When this project's board cannot be read, the checks that open its files are left out.
    """
    opens = not unreadable_reason(resolved.state_dir)
    checks = [
        _doctor_daemon(config_path),
        _doctor_port(config_path),
        _doctor_token(config_path),
    ]
    if opens:
        checks += [_doctor_client(resolved, config_path), _doctor_hooks(resolved, config_path)]
    checks += [_doctor_autostart(config_path), _doctor_dashboard(config_path)]
    if opens:
        checks += [
            _doctor_listeners(resolved, clock=clock),
            _doctor_schema(resolved, config_path),
            _doctor_roles(resolved),
        ]
    checks.append(_doctor_projects(resolved, config_path))
    failed = [item for item in checks if not item["ok"]]
    message = "\n".join(str(item["detail"]) for item in failed)
    return {"ok": not failed, "message": message, "checks": checks}


def _doctor_projects(resolved: ResolvedProject, config_path: Path | None) -> dict[str, Any]:
    """Name each registered project, and this one, whose board cannot be read."""
    boards = {p.state_dir: (p.id, p.repo_path) for p in list_projects(config_path)}
    boards.setdefault(resolved.state_dir, (resolved.id, resolved.repo_path))
    blocked = [
        f"{pid} ({repo}): {reason}"
        for state_dir, (pid, repo) in boards.items()
        if (reason := unreadable_reason(state_dir))
    ]
    if not blocked:
        return _check("projects", True, "every registered project can be read", None)
    return _check(
        "projects",
        False,
        f"cannot read project {'; '.join(blocked)}. "
        "next: a person makes that folder readable, then runs agentplane doctor",
        None,
    )


def _doctor_daemon(config_path: Path | None) -> dict[str, Any]:
    pid = read_daemon_pid(config_path)
    if pid is None:
        return _check(
            "daemon",
            False,
            f"daemon is not running. next: {_NEXT_DETACH}",
            _NEXT_DETACH,
        )
    return _check("daemon", True, f"daemon running (pid {pid})", None)


def _doctor_dashboard(config_path: Path | None) -> dict[str, Any]:
    """The dashboard address of a running daemon, and what a human does for a new link.

    The address is the base page only. A login link is never printed here (ADR-0002 §8).
    """
    pid = read_daemon_pid(config_path)
    if pid is None:
        return _check("dashboard", True, "no daemon running, so no dashboard", None)
    port = configured_port(config_path)
    return _check(
        "dashboard",
        True,
        f"dashboard at http://127.0.0.1:{port}/; {_new_link_hint(port, config_path)}",
        None,
    )


def _doctor_port(config_path: Path | None) -> dict[str, Any]:
    port = configured_port(config_path)
    pid = read_daemon_pid(config_path)
    if port_open(port) and pid is not None:
        return _check("port", True, f"port {port} is open", None)
    if port_open(port):
        detail = port_busy_detail(port, config_path)
        return _check("port", False, detail, _NEXT_DETACH)
    return _check("port", False, f"port {port} is closed. next: {_NEXT_DETACH}", _NEXT_DETACH)


def _doctor_token(config_path: Path | None) -> dict[str, Any]:
    again = _init_yes_command(config_path)
    path = config_path or default_config_path()
    if read_bearer_token(config_path) is None:
        return _check(
            "token",
            False,
            f"bearer token is missing. next: {again}",
            again,
        )
    mode = path.stat().st_mode & 0o777
    if mode != 0o600:
        return _check(
            "token",
            False,
            f"bearer token file mode is {mode:04o}. next: {again}",
            again,
        )
    return _check("token", True, "bearer token is configured", None)


def _doctor_client(resolved: ResolvedProject, config_path: Path | None = None) -> dict[str, Any]:
    again = _init_yes_command(config_path)
    if not _CLAUDE.detect(resolved.repo_path):
        return _check("client", True, "Claude Code was not detected", None)
    mcp_path = resolved.repo_path / ".mcp.json"
    url = ""
    readable = mcp_path.is_file() and is_inside(resolved.repo_path, mcp_path)
    if readable and has_static_token(mcp_path.read_text(encoding="utf-8")):
        return _check(
            "client",
            False,
            f".mcp.json holds the daemon token. next: {again}",
            again,
        )
    if readable:
        try:
            loaded = json.loads(mcp_path.read_text(encoding="utf-8"))
        except ValueError:
            loaded = None
        servers = loaded.get("mcpServers") if isinstance(loaded, dict) else None
        http = servers.get("agentplane") if isinstance(servers, dict) else None
        if isinstance(http, dict):
            url = str(http.get("url") or "")
    agents = resolved.repo_path / "AGENTS.md"
    readable = agents.is_file() and is_inside(resolved.repo_path, agents)
    agents_text = agents.read_text(encoding="utf-8") if readable else ""
    has_agents = MARKER_START in agents_text and MARKER_END in agents_text
    doubt = agents_doubt(agents_text) if readable else []
    if doubt:
        # init leaves such a file alone, so running it again changes nothing: the human acts.
        line = ", ".join(map(str, doubt))
        return _check(
            "client",
            False,
            f"AGENTS.md has an agentplane marker on line {line} that init does not own and "
            "left unchanged. next: a person deletes that marker line by hand, then runs "
            "agentplane doctor",
            None,
        )
    if f"/mcp/{resolved.id}" in url and has_agents:
        return _check("client", True, "Claude Code MCP entry and AGENTS.md block are present", None)
    missing: list[str] = []
    if f"/mcp/{resolved.id}" not in url:
        missing.append("MCP entry")
    if not has_agents:
        missing.append("AGENTS.md block")
    return _check(
        "client",
        False,
        f"client config incomplete ({', '.join(missing)}). next: {again}",
        again,
    )


def _doctor_hooks(resolved: ResolvedProject, config_path: Path | None) -> dict[str, Any]:
    again = _init_yes_command(config_path)
    settings = resolved.repo_path / ".claude" / "settings.json"
    detected = _CLAUDE.detect(resolved.repo_path)
    if not settings.is_file() or not is_inside(resolved.repo_path, settings):
        if not detected:
            return _check("hooks", True, "Claude Code was not detected", None)
        return _check(
            "hooks",
            False,
            f"hook config was not written. next: {again}",
            again,
        )
    try:
        loaded = json.loads(settings.read_text(encoding="utf-8"))
    except ValueError:
        return _check(
            "hooks",
            False,
            f"hook config is not valid JSON. next: {again}",
            again,
        )
    hooks = loaded.get("hooks") if isinstance(loaded, dict) else None
    missing = []
    if isinstance(hooks, dict):
        for event in EVENT_MAP["claude"]:
            command = hook_command(event)
            groups = hooks.get(event)
            if not isinstance(groups, list) or not _command_in_groups(groups, command):
                missing.append(event)
    else:
        missing = list(EVENT_MAP["claude"])
    if missing:
        return _check(
            "hooks",
            False,
            f"hook commands are missing ({', '.join(missing)}). next: {again}",
            again,
        )
    return _check("hooks", True, "hook commands match the current events", None)


def _doctor_autostart(config_path: Path | None) -> dict[str, Any]:
    """Fail only when init recorded that a login unit should exist and it is gone."""
    wanted = bool((load_user_config(config_path).get("daemon") or {}).get("autostart"))
    if not wanted:
        return _check("autostart", True, "autostart not enabled", None)
    sys_name = platform.system().lower()
    paths = autostart_paths()
    unit = paths.get("launchd") if sys_name == "darwin" else None
    if sys_name == "linux":
        unit = paths.get("systemd")
    if unit is None:
        return _check("autostart", True, f"autostart not supported on {sys_name}", None)
    if unit.is_file():
        return _check("autostart", True, f"autostart unit at {unit}", None)
    return _check(
        "autostart",
        False,
        f"autostart unit is missing. next: {_NEXT_AUTOSTART}",
        _NEXT_AUTOSTART,
    )


def _doctor_listeners(resolved: ResolvedProject, *, clock: Clock) -> dict[str, Any]:
    """Agents that should have a listener and do not. Old and finished ones are counted only."""
    if not database_file(resolved.state_dir).exists():
        return _check("listeners", True, "no project database", None)
    health = FileListenerHealth(resolved.state_dir)
    with read_connection(resolved.state_dir, allow_older=True) as conn:
        agents = agents_repo.list_agents(conn)
        try:
            gone = roster.old_agents(conn, now=clock(), listener_health=health)
            gone |= agents_repo.finished_ids(conn)
        except sqlite3.Error as exc:
            log.debug("doctor counts every agent, this database cannot say which are old: %s", exc)
            gone = set()
    silent = [
        str(agent["agent_id"])
        for agent in agents
        if str(agent["agent_id"]) != HUMAN
        and agent.get("tier") != "human"
        and health.state(str(agent["agent_id"]))["health"] != "up"
    ]
    down = [agent_id for agent_id in silent if agent_id not in gone]
    left_out = len(silent) - len(down)
    note = ""
    if left_out:
        word = "agent" if left_out == 1 else "agents"
        note = f" ({left_out} old or finished {word} left out)"
    if not down:
        fine = "no registered agents" if not agents else "listeners are up"
        if left_out == len(agents) > 0:
            fine = "no agent needs a listener"
        return _check("listeners", True, fine + note, None)
    nxt = f"{_NEXT_LISTEN} {down[0]}"
    detail = f"listeners down: {', '.join(down)}{note}. next: {nxt}"
    return _check("listeners", False, detail, nxt)


def _doctor_schema(resolved: ResolvedProject, config_path: Path | None) -> dict[str, Any]:
    again = _init_yes_command(config_path)
    if not database_file(resolved.state_dir).exists():
        return _check(
            "schema",
            False,
            f"project database is missing. next: {again}",
            again,
        )
    try:
        with read_connection(resolved.state_dir, allow_older=True) as conn:
            version = schema_version(conn)
    except NewerDatabaseError as err:
        return _check(
            "schema",
            False,
            f"schema version {err.found} is ahead of this agentplane ({err.program}). "
            "Nothing was changed. next: upgrade agentplane",
            "upgrade agentplane",
        )
    if version != LATEST_VERSION:
        return _check(
            "schema",
            False,
            f"schema version {version} is behind {LATEST_VERSION}. next: {_NEXT_UPGRADE}",
            _NEXT_UPGRADE,
        )
    return _check("schema", True, f"schema version {version}", None)


def _doctor_roles(resolved: ResolvedProject) -> dict[str, Any]:
    """List who holds rights, so the human can check it. Never fails."""
    if not database_file(resolved.state_dir).exists():
        return _check("roles", True, "no project database", None)
    with read_connection(resolved.state_dir, allow_older=True) as conn:
        held = [f"{key}={settings_repo.get_setting(conn, key)}" for key in HUMAN_ONLY_SETTINGS]
        address = master_address(conn)
        tiers = {str(agent["agent_id"]): agent["tier"] for agent in agents_repo.list_agents(conn)}
    masters = [agent_id for agent_id, tier in tiers.items() if tier == "master"]
    held.append(f"tier master: {', '.join(masters) or 'none'}")
    if address in tiers and address not in masters:
        held.append(
            f"{address} is master_address without tier master; "
            f"to make it a moderator: agentplane agent grant {address} --tier master"
        )
    return _check("roles", True, ", ".join(held), None)


def _run_master(
    args: argparse.Namespace,
    resolved: ResolvedProject,
    state_dir: Path,
    clock: Clock,
) -> tuple[int, Any]:
    listener = FileListenerHealth(state_dir)
    if args.master_cmd == "controller":
        st = controller.status(state_dir, clock=clock, listener_health=listener)
        return 0, st if args.as_json else controller.format_status(st)
    if args.master_cmd == "tick":
        return 0, controller.reconcile(
            state_dir,
            clock=clock,
            listener_health=listener,
            apply=True,
            project_id=resolved.id,
            repo_path=resolved.repo_path,
        )
    if args.master_cmd == "scope-check":
        res = controller.reconcile(
            state_dir,
            clock=clock,
            listener_health=listener,
            apply=False,
            project_id=resolved.id,
            repo_path=resolved.repo_path,
        )
        items = [it for it in res["items"] if it.get("health") in _POLICY_HEALTH]
        return 0, {"items": items}
    if args.master_cmd == "intake":
        tasks = WorkflowEngine(
            state_dir,
            clock=clock,
            knowledge=knowledge_store(resolved.repo_path, state_dir, clock=clock),
        ).list_tasks(state="intake")
        return 0, tasks
    return 64, None


_ROTATE = "next: agentplane serve --rotate"


def _mcp_headers(config_path: Path | None, env: Mapping[str, str]) -> int:
    """Print the Authorization header, only for this machine's daemon URL.

    The URL comes from a file in the repository, so anything but the loopback daemon
    gets nothing.
    """
    url = env.get("CLAUDE_CODE_MCP_SERVER_URL", "")
    daemon = load_user_config(config_path).get("daemon") or {}
    token = daemon.get("bearer_token")
    port = daemon.get("port")
    parts = urlsplit(url)
    # Compare the whole authority: URL parsers disagree on userinfo and backslashes.
    if parts.scheme != "http" or parts.netloc != f"127.0.0.1:{port}":
        sys.stderr.write(f"mcp-headers: {url!r} is not the local daemon; no token printed\n")
        return 1
    if not token:
        sys.stderr.write(f"mcp-headers: no daemon token. next: {_init_yes_command(config_path)}\n")
        return 1
    # A foreground `serve` writes no pidfile, so a live pid or an answering port both count.
    if read_daemon_pid(config_path) is None and not port_open(parts.port or 0):
        sys.stderr.write(f"mcp-headers: the daemon is not running. next: {_NEXT_DETACH}\n")
        return 1
    sys.stdout.write(json.dumps({"Authorization": f"Bearer {token}"}) + "\n")
    return 0


_FOOTER = "_footer"
_ACCEPTED_HEADER = "# Accepted from agentplane scan. Edit freely; scan never overwrites this file."


class _HeldLink(io.StringIO):
    """Keeps the dashboard link. A terminal only when both output streams are one."""

    def isatty(self) -> bool:
        return sys.stdout.isatty() and sys.stderr.isatty()


def _only_ours(repo: Path, name: str, text: str) -> bool:
    """True when ``name`` holds nothing but what ``init`` writes, so no value of the user.

    Anything unexpected in a file of the user means it is not only ours.
    """
    try:
        return _matches_init(repo, name, text)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False


def _matches_init(repo: Path, name: str, text: str) -> bool:
    if name == "AGENTS.md":
        return text.strip() == AGENTS_BLOCK.strip()
    if name == ".agentplane/.gitignore":
        return {line for line in text.splitlines() if line} <= set(STATE_IGNORES)
    if name == ".agentplane/modules.toml":
        proposed = repo / ".agentplane" / "modules.proposed.toml"
        if not proposed.is_file():
            return False
        # The whole file, its header line too: anything written there is the user's.
        rest = proposed.read_text(encoding="utf-8").splitlines()[1:]
        return text.splitlines() == [_ACCEPTED_HEADER, *rest]
    data = json.loads(text)
    if name == ".mcp.json":
        servers = data.get("mcpServers") if set(data) == {"mcpServers"} else None
        if not isinstance(servers, dict) or set(servers) != {"agentplane"}:
            return False
        entry = servers["agentplane"]
        return (
            set(entry) == {"type", "url", "headersHelper"}
            and entry["headersHelper"] == HEADERS_HELPER
            and str(entry["url"]).startswith("http://127.0.0.1:")
        )
    ours = [{"type": "command", "command": hook_command(event)} for event in EVENT_MAP["claude"]]
    hooks = data.get("hooks") if set(data) == {"hooks"} else None
    return isinstance(hooks, dict) and all(
        set(group) == {"hooks"} and all(entry in ours for entry in group["hooks"])
        for groups in hooks.values()
        for group in groups
    )


def _ignored_by_git(repo: Path, name: str) -> bool:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["git", "-C", str(repo), "check-ignore", "-q", name],  # noqa: S607
            check=False,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _init_files(repo: Path) -> tuple[list[str], list[str]]:
    """Files ``init`` wrote that git would take: safe to commit, and to check first."""
    written = [".agentplane/.gitignore", ".agentplane/modules.toml"]
    manifest = repo / ".agentplane" / CLIENT_MANIFEST
    if manifest.is_file():
        # The manifest names only what init wrote; other paths in it are not trusted.
        listed = json.loads(manifest.read_text(encoding="utf-8")).get("files") or []
        written += [
            name
            for name in ("AGENTS.md", ".mcp.json", ".claude/settings.json")
            if any(isinstance(e, dict) and e.get("path") == name for e in listed)
        ]
    safe: list[str] = []
    check: list[str] = []
    for name in sorted(written):
        path = repo / name
        if not path.is_file() or path.is_symlink() or _ignored_by_git(repo, name):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if name.endswith("modules.toml") and not text.startswith("# Accepted from agentplane"):
            continue
        (safe if _only_ours(repo, name, text) else check).append(name)
    return safe, check


def _init_next_steps(
    repo: Path,
    daemon: Mapping[str, Any],
    link: str,
    *,
    autostart: Mapping[str, Any] | None = None,
    config: Path | None = None,
) -> str:
    """The last lines of ``init``: what to commit, what to run next, and the dashboard.

    ``config`` is a ``--config`` other than the user's own, the only place that lists the board.
    """
    lines = [""]
    safe, check = _init_files(repo)
    if safe:
        lines.append(f"Commit these files: {' '.join(safe)}")
    if check:
        lines.append(
            "Check these for secrets before you commit, they hold more than init wrote: "
            + " ".join(check)
        )
    if autostart is not None and autostart.get("ok") and not autostart.get("skipped"):
        # Installed without a question when --yes was given, so say it: it runs at every login.
        lines.append(
            "A login item now starts the daemon at every login. agentplane uninstall removes this "
            "project's hook and MCP config, and the login item only when no other registered "
            "project needs it."
        )
    join = "agentplane"
    if config is not None:
        named = shlex.quote(str(config.expanduser().resolve()))
        join = f"agentplane --config {named}"
        # Its daemon holds the port, so a plain ``init`` is refused while it runs.
        stop = f": kill {daemon['pid']}" if daemon.get("pid") else ""
        lines.append(
            f"This board is listed only in {named}, so every agentplane command needs "
            f"--config {named}, also the ones a join prompt prints. Hooks and MCP entries do "
            "not carry it and stop with exit 66. For a board that chats can use without it, "
            f"first stop this board's daemon, which holds the port{stop}. Then "
            f"run: agentplane init {shlex.quote(str(repo))}"
        )
    lines.append(f"Next, in the chat that leads the work: {join} join --role master")
    lines.append(f"Then in each worker chat:            {join} join --role worker")
    lines.append(f"And in one more chat, the tester:    {join} join --role qa")
    if daemon.get("already"):
        lines.append(f"Dashboard: {daemon['detail']}")
    elif link:
        lines.append(link.strip())
    return "\n".join(lines) + "\n"


def _answer(prompt: str) -> str:
    """The lower-cased answer to a yes/no question. End of input is an empty answer, i.e. no."""
    return _typed(prompt).lower()


def _typed(prompt: str) -> str:
    """A typed line, case kept. End of input is an empty answer."""
    try:
        return input(prompt).strip()
    except EOFError:
        sys.stderr.write("\n")
        return ""


def _init_plan(repo: Path, *, project_id: str, port: int) -> list[PlannedFile] | None:
    """The Claude Code changes, shown as a diff; ``None`` when it was not detected."""
    if not _CLAUDE.detect(repo):
        sys.stderr.write("Claude Code was not detected. Client files are not written.\n")
        return None
    planned = _CLAUDE.plan(repo, project_id=project_id, port=port)
    diff = render_diff(planned)
    if diff:
        sys.stderr.write(diff if diff.endswith("\n") else diff + "\n")
    return planned


def _init_consent(planned: list[PlannedFile] | None, *, map_offered: bool, yes: bool) -> bool:
    """One question for the whole setup. No answer, and no terminal to ask at, are a no."""
    if yes:
        return True
    if not sys.stdin.isatty():
        return False
    parts = ["apply these client changes"] if planned is not None else []
    if map_offered:
        parts.append("write modules.toml")
    parts += ["register the project", "start the daemon"]
    question = f"Set up agentplane here: {', '.join(parts[:-1])} and {parts[-1]}? [y/N] "
    return _answer(question) in {"y", "yes"}


def _init_apply(
    repo: Path,
    planned: list[PlannedFile] | None,
    *,
    state_dir: Path,
    project_id: str,
    clock: Clock,
) -> dict[str, Any]:
    """Write the client changes the human agreed to."""
    if planned is None:
        return {"detected": False, "applied": [], "skipped": True, "next": None}
    had_token = any(item.kind == "mcp" and has_static_token(item.before) for item in planned)
    applied = apply_planned(repo, planned, state_dir=state_dir, project_id=project_id, clock=clock)
    if had_token:
        sys.stderr.write(f".mcp.json held the daemon token and may be in git history. {_ROTATE}\n")
    return {
        "detected": True,
        "applied": applied,
        "skipped": False,
        "next": "agentplane serve --rotate" if had_token else None,
    }


_INIT_SCAN_MAX_FILES = 20000


def _init_scan(
    repo: Path, state_dir: Path, *, skip: bool = False
) -> tuple[dict[str, Any], ScanResult | None]:
    """Scan the repository for init, writing nothing. A failed scan never fails init."""
    none: dict[str, Any] = {"ok": False, "modules": [], "offered": False, "written": False}
    if skip:
        return {**none, "skipped": True}, None
    sys.stderr.write("scanning the repository (init --no-scan skips this)...\n")
    try:
        result = scan_service.run_scan(repo, max_files=_INIT_SCAN_MAX_FILES)
    except Exception as exc:  # noqa: BLE001 - init must not fail because of the scan
        sys.stderr.write(f"scan skipped ({exc}). next: agentplane scan --accept\n")
        return {**none, "detail": str(exc)}, None
    for warning in result.warnings:
        sys.stderr.write(f"scan {warning}; agentplane scan covers the rest\n")
    names = [m.name for m in result.modules]
    offered = bool(names) and not (state_dir / "modules.toml").exists()
    if offered:
        sys.stderr.write("Module map proposed by the scan (.agentplane/modules.toml):\n")
        for m in result.modules:
            sys.stderr.write(f"  {m.name}: {', '.join(m.paths)}\n")
    elif not names:
        sys.stderr.write("scan found no modules; .agentplane/modules.toml can be written by hand\n")
    return {"ok": True, "modules": names, "offered": offered, "written": False}, result


def _init_write_map(state_dir: Path, scan: dict[str, Any], result: ScanResult | None) -> None:
    """Save the scan, and the module map when one was offered and agreed to."""
    if result is None:
        return
    try:
        scan_service.write_scan_outputs(result, state_dir)
        if not scan["offered"]:
            return
        if scan_service.promote_modules(state_dir):
            scan["written"] = True
            return
    except Exception as exc:  # noqa: BLE001 - init must not fail because of the scan
        sys.stderr.write(f"scan not saved ({exc}).\n")
    scan["next"] = "agentplane scan --accept"
    sys.stderr.write(f"modules.toml not written. next: {scan['next']}\n")


def _at_terminal() -> bool:
    """True when a person can be at the other end: only then is a login item installed."""
    return sys.stdin.isatty()


def _init_autostart(
    *,
    config_path: Path | None,
    yes: bool,
    force: bool,
    skip: bool,
) -> dict[str, Any]:
    """Offer or install the login/user service that restarts the daemon after reboot."""
    if skip:
        set_daemon_autostart(False, config_path)
        return {"ok": True, "skipped": True, "detail": "autostart skipped (--no-autostart)"}
    nxt = _autostart_next(config_path)
    if _trial_config(config_path) and not force:
        return {
            "ok": True,
            "skipped": True,
            "detail": f"no login item was installed. next: {nxt}",
            "next": nxt,
        }
    if not _at_terminal():
        # A script or an agent: nothing is installed and the saved setting stays.
        return {
            "ok": True,
            "skipped": True,
            "detail": f"autostart not installed without a terminal. next: {nxt}",
            "next": nxt,
        }
    if force or yes:
        outcome = install_autostart(config_path=config_path, replace=force)
        if outcome.get("ok") and not outcome.get("skipped"):
            set_daemon_autostart(True, config_path)
        return outcome
    answer = _answer("Install a login item so the daemon starts after reboot? [y/N] ")
    if answer not in {"y", "yes"}:
        set_daemon_autostart(False, config_path)
        return {
            "ok": True,
            "skipped": True,
            "detail": f"autostart not installed. next: {nxt}",
            "next": nxt,
        }
    outcome = install_autostart(config_path=config_path, replace=False)
    if outcome.get("ok") and not outcome.get("skipped"):
        set_daemon_autostart(True, config_path)
    return outcome


_PURGE_FILES = (
    "plane.db",
    "plane.db-wal",
    "plane.db-shm",
    "plane.db-journal",
    "index.db",
    "index.db-wal",
    "index.db-shm",
    "index.db-journal",
    "client.json",
    "scan.json",
    "scan.md",
    "overview.json",
    "modules.proposed.toml",
)
_PURGE_DIRS = ("activity", "artifacts", "backups", "listeners")


def _purge_state(state_dir: Path) -> None:
    """Delete what agentplane generated; keep knowledge, hand-written and unknown files."""
    if not state_dir.is_dir():
        return
    for name in _PURGE_FILES:
        (state_dir / name).unlink(missing_ok=True)
    for name in _PURGE_DIRS:
        path = state_dir / name
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    if not any(state_dir.iterdir()):
        state_dir.rmdir()


def _uninstall(
    resolved: ResolvedProject, config_path: Path | None, *, purge: bool
) -> dict[str, Any]:
    # Checked before anything changes; symlinks were already refused at resolution.
    if purge and resolved.state_dir != resolved.repo_path / ".agentplane":
        raise ForbiddenError(
            f"--purge only removes {resolved.repo_path / '.agentplane'}; "
            f"this project's state is in {resolved.state_dir}"
        )
    outcome = uninstall_client(resolved.repo_path, resolved.state_dir)
    auto = _uninstall_autostart(resolved, config_path)
    purged = False
    if purge:
        _purge_state(resolved.state_dir)
        remove_project(resolved.id, config_path)
        purged = True
    return {**outcome, "autostart": auto, "purged": purged}


def _uninstall_autostart(resolved: ResolvedProject, config_path: Path | None) -> dict[str, Any]:
    """Remove the login item only when it starts this config and no other project needs it.

    There is one login item per user account, shared by every registered project.
    """
    unit = autostart_paths().get("launchd" if platform.system() == "Darwin" else "systemd")
    if unit is not None and unit.is_file():
        ours = (config_path or default_config_path()).expanduser().resolve()
        try:
            theirs = (autostart_config(unit) or default_config_path()).expanduser().resolve()
        except ValueError as err:
            return _kept_autostart(str(err))
        if theirs != ours:
            set_daemon_autostart(False, config_path)
            return _kept_autostart(
                f"the login item starts the daemon with another config: {theirs}"
            )
        others = sorted(
            project.id
            for project in list_projects(config_path)
            if project.state_dir != resolved.state_dir and may_be_folder(project.repo_path)
        )
        if others:
            return _kept_autostart(
                f"other registered projects need the login item: {', '.join(others)}. "
                "Drop one with: agentplane project remove <id>"
            )
    result = uninstall_autostart()
    set_daemon_autostart(False, config_path)
    return result


def _kept_autostart(detail: str) -> dict[str, Any]:
    return {"ok": True, "removed": [], "kept": True, "detail": detail}


def _run_self_test(clock: Clock) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="agentplane-self-test-") as raw:
        state = Path(raw)
        now = iso(clock())
        with write_connection(state) as conn:
            for aid, tier in (("master", "master"), ("ap-core", "lead")):
                agents_repo.upsert_agent(
                    conn,
                    agent_id=aid,
                    role="coding",
                    tier=tier,
                    parent_agent=None,
                    runtime="cli",
                    session_ref=None,
                    status="idle",
                    owned_paths=[],
                    metadata={},
                    now=now,
                )
        talk = Talk(
            state,
            knowledge=KnowledgeStore(state / "knowledge", state, clock=clock),
            clock=clock,
        )
        thread = talk.ask("master", "ap-core", "self-test")
        talk.reply(thread["thread_id"], "ap-core", status="working", body="ack", eta_minutes=5)
        talk.reply(thread["thread_id"], "ap-core", status="answered", body="ok")
        closed = talk.close(thread["thread_id"], "master", note="self-test")
    return {"ok": closed.get("status") == "closed", "thread_id": thread["thread_id"]}


def _hook_wait(args: argparse.Namespace, env: Mapping[str, str], cwd: Path, clock: Clock) -> int:
    """``listen --hook``: exit 2 with a notice on stderr, otherwise exit 0 and print nothing."""
    try:
        payload = json.loads(sys.stdin.read())
        resolved = resolve_project(
            project_arg=args.project, env=env, cwd=cwd, config_path=args.config
        )
        notice = hook_wait(resolved.state_dir, payload, timeout_s=args.typed_timeout, clock=clock)
    except Exception:
        # Only a notice may wake the chat, so no failure is reported.
        log.debug("hook wait ended", exc_info=True)
        return 0
    if not notice:
        return 0
    sys.stderr.write(notice + "\n")
    return 2


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    clock: Clock | None = None,
) -> int:
    """Entry point for the ``agentplane`` CLI."""
    environ = env if env is not None else os.environ
    work_dir = cwd or Path.cwd()
    clk = clock or utc_now
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 64
        return 0 if code == 0 else 64

    _apply_global_defaults(args)
    if args.cmd == "listen" and args.hook:
        return _hook_wait(args, environ, work_dir, clk)
    as_json = bool(args.as_json)
    resolved: ResolvedProject | None = None
    if args.cmd == "mcp-headers":
        # Protocol output only: no project, no banner.
        try:
            return _mcp_headers(args.config, environ)
        except ConfigUnreadableError as err:
            sys.stderr.write(f"mcp-headers: {err.message}\n")
            return err.cli_exit
    ran_against: list[ResolvedProject] = []
    try:
        began = clk()
        rc, result, resolved = _run_command(
            args, env=environ, cwd=work_dir, clock=clk, project_out=ran_against
        )
        if resolved is not None:
            caller = args.as_agent or environ.get("AGENT_PLANE_AGENT_ID") or ""
            with suppress(OlderDatabaseError):
                record_activity(
                    resolved.state_dir,
                    caller,
                    clock=clk,
                    started=began,
                    revives=args.cmd not in ("hook", "listen"),
                )
        if (
            args.cmd == "init"
            and isinstance(result, dict)
            and isinstance(result.get("daemon"), dict)
            and result["daemon"].get("ok") is False
        ):
            _emit_err(
                "daemon",
                str(result["daemon"].get("detail") or "daemon did not start"),
                details={"daemon": result["daemon"]},
                resolved=resolved,
                as_json=as_json,
            )
            return rc
        if args.cmd == "init" and isinstance(result, dict) and "setup" in result:
            setup = result["setup"]
            setup_message = str(setup.get("detail") or "") or (
                "nothing was written and no daemon was started. "
                f"next: {setup['next']}{setup['note']}"
            )
            _emit_err(
                "not_set_up",
                setup_message,
                details=setup,
                resolved=None,
                as_json=as_json,
            )
            return rc
        if args.cmd == "doctor" and isinstance(result, dict) and result.get("ok") is False:
            _emit_err(
                "doctor",
                str(result.get("message") or "doctor found failures"),
                details={"checks": result.get("checks") or []},
                resolved=resolved,
                as_json=as_json,
            )
            return rc
        if args.cmd == "task" and args.ts_cmd == "submit-plan":
            message = task_verbs.refusal(result)
            if message is not None:
                _emit_err(
                    "plan_refused",
                    f"{message}. next: fix these, then run task submit-plan again",
                    details={
                        "plan_id": result["plan"]["plan_id"],
                        "errors": result["validation"]["errors"],
                    },
                    resolved=resolved,
                    as_json=as_json,
                )
                return 1
        if args.cmd == "join" and not as_json and isinstance(result, dict):
            # Paste prompt only — no project banner (humans copy the whole stdout).
            # A warning goes to stderr so it is never pasted into the chat.
            if result.get("warning"):
                sys.stderr.write(f"warning: {result['warning']}\n")
            sys.stdout.write(str(result.get("prompt") or ""))
            return rc
        if args.cmd == "skill" and not as_json and isinstance(result, dict):
            sys.stdout.write(skill_verbs.as_text(result))
            return rc
        if args.cmd == "hook" and not as_json and isinstance(result, dict):
            _emit_hook(args.runtime, result)
            return rc
        if args.cmd not in ("mcp", "serve", "dashboard"):
            hints: list[str] = []
            if rc == 0 and resolved is not None:
                me = args.as_agent or environ.get("AGENT_PLANE_AGENT_ID") or ""
                hints = next_step.for_result(
                    args, result, me=me.strip(), state_dir=resolved.state_dir
                )
            if not as_json:
                # One place for every command: an agent chose the names inside the lines.
                hints = render.hints(hints)
            if hints and as_json and isinstance(result, dict):
                result = {**result, "next": hints}
            elif hints and as_json:
                result = "\n".join([str(result), *hints])
                hints = []
            footer = result.pop(_FOOTER, "") if isinstance(result, dict) else ""
            if rc == 0 and resolved is not None and args.cmd == "agent" and args.ag_cmd == "list":
                result = _with_statuses(args, result, resolved.state_dir)
            short = None if as_json or rc != 0 else _short_text(args, result, resolved)
            if short is not None:
                # The next: lines come first: they are what an agent acts on.
                banner = format_project_banner(resolved) if resolved is not None else ""
                sys.stdout.write("\n".join([*hints, *([banner] if banner else []), short]) + "\n")
                return rc
            _emit_ok(result, resolved=resolved, as_json=as_json)
            if hints and not as_json:
                sys.stdout.write("\n".join(hints) + "\n")
            if footer:
                sys.stdout.flush()
                sys.stderr.write(footer)
        return rc
    except KeyboardInterrupt:
        if args.cmd != "init":
            raise
        sys.stderr.write(
            "\ninit stopped. Nothing more was written. next: run agentplane init again\n"
        )
        return 130
    except ProjectRequiredError as err:
        _emit_err(err.code, err.message, details=err.details, resolved=None, as_json=as_json)
        return err.cli_exit
    except MigrationCopyError as err:
        # The copy before a migration failed: nothing was migrated and nothing was changed.
        _emit_err("upgrade_failed", str(err), resolved=None, as_json=as_json)
        return 1
    except NewerDatabaseError as err:
        message = str(err)
        if args.cmd == "hook":
            # The runtime is not blocked, and nothing is written.
            sys.stderr.write(f"agentplane: {message}\n")
            return 0
        refused: dict[str, Any] = {"found": err.found, "program": err.program}
        _emit_err("schema_newer", message, details=refused, resolved=None, as_json=as_json)
        return 1
    except OlderDatabaseError as err:
        message = str(err)
        if args.cmd == "hook":
            sys.stderr.write(f"agentplane: {message}\n")
            return 0
        refused = {"found": err.found, "program": err.program}
        _emit_err("schema_older", message, details=refused, resolved=None, as_json=as_json)
        return 1
    except ConfigUnreadableError as err:
        if args.cmd == "doctor":
            details = {"checks": [_check("config", False, err.message, err.details["next"])]}
            _emit_err("doctor", err.message, details=details, resolved=resolved, as_json=as_json)
        else:
            _emit_err(
                err.code, err.message, details=err.details, resolved=resolved, as_json=as_json
            )
        return err.cli_exit
    except ApiError as err:
        # An error raised inside a command still names the project it ran against (K14c).
        named = resolved or (ran_against[0] if ran_against else None)
        _emit_err(err.code, err.message, details=err.details, resolved=named, as_json=as_json)
        return err.cli_exit
    except ClientConfigError as err:
        project = getattr(err, "resolved", None)
        _emit_err(
            "client_config",
            str(err),
            details={"written": err.written, "next": "agentplane uninstall"},
            resolved=project if isinstance(project, ResolvedProject) else resolved,
            as_json=as_json,
        )
        return 1
    except (KeyError, PermissionError, ValueError) as err:
        named = resolved or (ran_against[0] if ran_against else None)
        _emit_err("error", str(err), resolved=named, as_json=as_json)
        return 1

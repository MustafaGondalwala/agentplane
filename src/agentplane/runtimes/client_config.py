"""Client config writers. Claude Code is first. Cursor and Antigravity share this interface.

HTTP MCP shape pinned here (Claude Code project ``.mcp.json``)::

    mcpServers.agentplane = {type: http, url, headersHelper}

``.mcp.json`` is committed, so it never holds the bearer token: Claude Code runs
``agentplane mcp-headers`` to get it on each connection.

Hook commands are ``agentplane hook claude <Event>`` for every key in
``EVENT_MAP["claude"]``.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from agentplane.runtimes.hook_events import EVENT_MAP
from agentplane.services.clock import Clock, iso
from agentplane.storage.repo_paths import is_inside, require_inside

__all__ = [
    "AGENTS_BLOCK",
    "CLIENT_MANIFEST",
    "HEADERS_HELPER",
    "MARKER_END",
    "MARKER_START",
    "ClaudeCodeWriter",
    "ClientConfigError",
    "ClientWriter",
    "PlannedFile",
    "fallback_paths",
    "has_static_token",
    "render_diff",
    "uninstall_client",
]

MARKER_START = "<!-- agentplane:start -->"
MARKER_END = "<!-- agentplane:end -->"
CLIENT_MANIFEST = "client.json"
HEADERS_HELPER = "agentplane mcp-headers"
_HTTP_SERVER = "agentplane"
_STDIO_SERVER = "agentplane-stdio"

_AGENTS_BODY = (
    "Pick an agent id and pass it as `--as <id>` on every command. "
    "Register with `agentplane --as <id> agent register --id <id> --role <role>`, "
    "then keep `agentplane --as <id> listen` running. "
    "Acknowledge every ask first with a status and an ETA. "
    "Context for this checkout comes from the session-start hook and from "
    "`agentplane --as <id> sync`."
)
AGENTS_BLOCK = f"{MARKER_START}\n## agentplane\n\n{_AGENTS_BODY}\n{MARKER_END}\n"

# The body an earlier release wrote, so that its block is still recognised.
_EARLIER_BODY = (
    "Register with `agentplane agent register`, then keep `agentplane listen` running. "
    "Acknowledge every ask first with a status and an ETA. "
    "Context for this checkout comes from the session-start hook and from `agentplane sync`."
)
# A block is ours only when it is exactly what init wrote, each marker on its own line.
_OUR_BLOCK = re.compile(
    rf"^{re.escape(MARKER_START)}\r?\n## agentplane\r?\n\r?\n"
    rf"(?:{re.escape(_AGENTS_BODY)}|{re.escape(_EARLIER_BODY)})\r?\n"
    rf"{re.escape(MARKER_END)}(?:\r?\n|\Z)",
    re.MULTILINE,
)
_log = logging.getLogger(__name__)

# Paths stripped when no manifest exists, including the legacy Cursor mcp file.
_FALLBACK = (
    Path(".mcp.json"),
    Path(".cursor/mcp.json"),
    Path(".claude/settings.json"),
    Path("AGENTS.md"),
)


class ClientConfigError(Exception):
    """A client-config write stopped part way through."""

    def __init__(self, message: str, *, written: list[str]) -> None:
        super().__init__(message)
        self.written = written
        self.resolved: Any = None


class ClientWriter(Protocol):
    """One runtime's detect/plan/apply surface. Cursor and Antigravity will implement this."""

    runtime: str

    def detect(self, repo: Path) -> bool: ...

    def plan(self, repo: Path, *, project_id: str, port: int) -> list[PlannedFile]: ...


@dataclass(frozen=True, slots=True)
class PlannedFile:
    """One file ``init`` will write after the user accepts the diff."""

    relative: str
    before: str | None
    after: str
    kind: str
    created: bool


def has_static_token(mcp_text: str | None) -> bool:
    """True when the ``agentplane`` entry of an ``.mcp.json`` carries an Authorization header."""
    try:
        data = json.loads(mcp_text or "")
    except ValueError:
        return False
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    entry = servers.get(_HTTP_SERVER) if isinstance(servers, dict) else None
    headers = entry.get("headers") if isinstance(entry, dict) else None
    return isinstance(headers, dict) and "Authorization" in headers


def hook_command(event: str) -> str:
    """Shell command stored in Claude Code's hook config for ``event``."""
    return f"agentplane hook claude {event}"


def render_diff(planned: Sequence[PlannedFile]) -> str:
    """Unified diff of the planned changes, safe to print.

    Only values ``init`` writes itself are shown; every other value is masked, because it
    may be a token. The files themselves are written from ``PlannedFile.after`` unmasked.
    """
    chunks: list[str] = []
    for item in planned:
        before, after = _preview(item)
        from_name = "/dev/null" if item.created else item.relative
        diff = difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=from_name,
            tofile=item.relative,
        )
        text = "".join(diff)
        if text and not text.endswith("\n"):
            text += "\n"
        chunks.append(text)
    return "".join(chunks)


def _preview(item: PlannedFile) -> tuple[str, str]:
    """What the diff of ``item`` is made from: nothing in it that ``init`` did not write."""
    if item.kind == "agents":
        if item.before == item.after:
            return "", ""
        # Only the constant block is printed: nothing is cut out of the file, where a
        # lone marker could take the user's text with it.
        before = item.before or ""
        if AGENTS_BLOCK in before:
            return "", ""
        replaced = MARKER_START in before and MARKER_END in before
        return ("(earlier agentplane block, not shown)\n" if replaced else ""), AGENTS_BLOCK
    shown = _own_values(item.after)
    return _masked(item.before, shown), _masked(item.after, shown)


def _own_values(after: str) -> frozenset[str]:
    """The strings ``init`` puts into a JSON client file."""
    values = {"http", "command", HEADERS_HELPER}
    values.update(hook_command(event) for event in EVENT_MAP["claude"])
    data = json.loads(after)
    servers = data.get("mcpServers")
    if isinstance(servers, dict) and isinstance(servers.get(_HTTP_SERVER), dict):
        values.add(servers[_HTTP_SERVER]["url"])
    return frozenset(values)


def _masked(text: str | None, shown: frozenset[str]) -> str:
    if text is None:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        return "(current content, not shown)\n"

    def mask(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: mask(item) for key, item in value.items()}
        if isinstance(value, list):
            return [mask(item) for item in value]
        if value is None or isinstance(value, bool) or (isinstance(value, str) and value in shown):
            return value
        return "***"

    return json.dumps(mask(data), indent=2) + "\n"


def fallback_paths() -> tuple[Path, ...]:
    """Files ``uninstall`` still inspects when ``client.json`` is missing."""
    return _FALLBACK


class ClaudeCodeWriter:
    """Writes and reverses the Claude Code MCP entry, hooks, and ``AGENTS.md`` block."""

    runtime = "claude"

    def detect(
        self,
        repo: Path,
        *,
        home: Path | None = None,
        on_path: bool | None = None,
    ) -> bool:
        """True when this repo, the home directory, or ``PATH`` shows Claude Code."""
        home_dir = Path.home() if home is None else home
        if (repo / ".claude").is_dir() or (home_dir / ".claude").is_dir():
            return True
        if on_path is not None:
            return on_path
        return shutil.which("claude") is not None

    def plan(self, repo: Path, *, project_id: str, port: int) -> list[PlannedFile]:
        """Build the three Claude Code edits. Invalid JSON is refused before any write."""
        mcp_rel = ".mcp.json"
        hooks_rel = ".claude/settings.json"
        agents_rel = "AGENTS.md"
        return [
            _plan_json(
                repo,
                mcp_rel,
                "mcp",
                lambda data: _merge_mcp(data, project_id=project_id, port=port),
            ),
            _plan_json(repo, hooks_rel, "hooks", _merge_hooks),
            _plan_agents(repo, agents_rel),
        ]


def apply_planned(
    repo: Path,
    planned: Sequence[PlannedFile],
    *,
    state_dir: Path,
    project_id: str,
    clock: Clock,
) -> list[str]:
    """Back up existing files, write the plan, and record ``client.json``.

    On a mid-write failure the message names ``agentplane uninstall``.
    """
    written: list[str] = []
    stamp = iso(clock()).replace(":", "-")
    backup_root = state_dir / "backups" / stamp
    try:
        # Every destination is checked before the first write.
        require_inside(state_dir, state_dir / CLIENT_MANIFEST)
        for item in planned:
            require_inside(repo, repo / item.relative)
            require_inside(state_dir, backup_root / item.relative)
        for item in planned:
            # Unchanged (for example a lone marker left alone) is not written and not reported.
            if item.before is not None and item.after == item.before:
                continue
            path = repo / item.relative
            if item.before is not None and path.is_file():
                dest = backup_root / item.relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
            path.parent.mkdir(parents=True, exist_ok=True)
            # AGENTS.md is the user's file: its line ends stay as they are.
            path.write_text(
                item.after, encoding="utf-8", newline="" if item.kind == "agents" else None
            )
            written.append(item.relative)
        manifest = {
            "runtime": "claude",
            "project_id": project_id,
            "files": [
                {"path": item.relative, "kind": item.kind, "created": item.created}
                for item in planned
            ],
        }
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / CLIENT_MANIFEST).write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as err:
        raise ClientConfigError(
            f"client config incomplete ({err}). wrote {written or 'nothing'}. "
            "next: agentplane uninstall",
            written=written,
        ) from err
    return written


def uninstall_client(repo: Path, state_dir: Path) -> dict[str, Any]:
    """Remove only the MCP keys, hook commands, and ``AGENTS.md`` block init wrote.

    ``client.json`` comes with the repository, so it is not trusted: a path is used only
    if ``init`` writes that name and it resolves inside ``repo``. Others are ``skipped``.
    """
    manifest_path = state_dir / CLIENT_MANIFEST
    manifest: Mapping[str, Any] | None = None
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            loaded = None
        if isinstance(loaded, dict):
            manifest = loaded
    files: list[tuple[str, bool]] = []
    if manifest is not None:
        for entry in manifest.get("files") or []:
            if not isinstance(entry, dict):
                continue
            files.append((str(entry.get("path") or ""), bool(entry.get("created"))))
    else:
        files = [(rel.as_posix(), False) for rel in _FALLBACK]

    known = {rel.as_posix() for rel in _FALLBACK}
    root = repo.resolve()
    removed: list[str] = []
    edited: list[str] = []
    skipped: list[str] = []
    for relative, created in files:
        if not relative:
            continue
        if relative not in known:
            skipped.append(relative)
            continue
        path = repo / relative
        if not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            skipped.append(relative)
            continue
        kind = _kind_for(relative)
        if kind == "agents":
            try:
                text = _read_exact(path)
            except UnicodeDecodeError:
                _log.warning("For the human: %s is not UTF-8 and was left unchanged.", relative)
                skipped.append(relative)
                continue
            doubtful = _doubtful_lines(text)
            if doubtful:
                _warn_doubt(relative, doubtful)
                skipped.append(relative)
                continue
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        updated, changed, delete = _reverse(text, kind, created=created)
        if not changed:
            continue
        if delete or updated is None:
            path.unlink()
            removed.append(relative)
        else:
            path.write_text(updated, encoding="utf-8", newline="" if kind == "agents" else None)
            edited.append(relative)
    if manifest_path.is_file():
        manifest_path.unlink()
    return {
        "removed": removed,
        "edited": edited,
        "skipped": skipped,
        "manifest": manifest is not None,
    }


def _plan_json(
    repo: Path,
    relative: str,
    kind: str,
    merge: Any,
) -> PlannedFile:
    path = _client_file(repo, relative)
    before: str | None = None
    data: dict[str, Any] = {}
    if path.is_file():
        before = path.read_text(encoding="utf-8")
        try:
            loaded = json.loads(before)
        except ValueError as err:
            raise ClientConfigError(
                f"{relative} is not valid JSON ({err}). next: fix it, then agentplane init --yes",
                written=[],
            ) from err
        if not isinstance(loaded, dict):
            raise ClientConfigError(
                f"{relative} must be a JSON object. next: fix it, then agentplane init --yes",
                written=[],
            )
        data = loaded
    merge(data)
    after = json.dumps(data, indent=2) + "\n"
    return PlannedFile(
        relative=relative, before=before, after=after, kind=kind, created=before is None
    )


def _client_file(repo: Path, relative: str) -> Path:
    """``repo / relative``, refused before any write when it leads outside ``repo``."""
    path = repo / relative
    if not is_inside(repo, path):
        raise ClientConfigError(
            f"{relative} is a link that leads outside the repository. "
            "next: replace it with a regular file, then agentplane init --yes",
            written=[],
        )
    return path


def _kind_for(relative: str) -> str:
    name = Path(relative).name
    if name == "AGENTS.md":
        return "agents"
    if name == "settings.json":
        return "hooks"
    return "mcp"


def _read_exact(path: Path) -> str:
    """The text of ``path`` with its line ends unchanged."""
    with path.open(encoding="utf-8", newline="") as handle:
        return handle.read()


_OPEN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^`]*)$")


def _segments(text: str) -> list[tuple[bool, str]]:
    """``text`` split into ``(is_code, chunk)``: fenced code blocks, and the text around them.

    A fence opens on a line of its own, with no backtick after the marker (so an inline
    triple-backtick line is text) and closes on a later line of the same marker character
    and at least the same length. A fence that never closes is text, not code.
    """
    lines = text.splitlines(keepends=True)
    code = [False] * len(lines)
    index = 0
    while index < len(lines):
        opened = _OPEN_FENCE.match(lines[index].rstrip("\r\n"))
        close = None
        if opened:
            marker = opened.group(1)
            for later in range(index + 1, len(lines)):
                stripped = lines[later].strip()
                if stripped and set(stripped) == {marker[0]} and len(stripped) >= len(marker):
                    close = later
                    break
        if close is not None:
            for number in range(index, close + 1):
                code[number] = True
            index = close + 1
        else:
            index += 1
    out: list[tuple[bool, str]] = []
    for is_code, chunk_line in zip(code, lines, strict=True):
        if out and out[-1][0] == is_code:
            out[-1] = (is_code, out[-1][1] + chunk_line)
        else:
            out.append((is_code, chunk_line))
    return out


def _sub_outside_fences(text: str, repl: str) -> tuple[str, int]:
    """Replace our block outside fenced code; return the text and how many blocks were found."""
    found = 0
    parts: list[str] = []
    for is_code, chunk in _segments(text):
        if is_code:
            parts.append(chunk)
            continue
        chunk, count = _OUR_BLOCK.subn(repl, chunk)
        found += count
        parts.append(chunk)
    return "".join(parts), found


def _doubtful_lines(text: str) -> list[int]:
    """Numbers of the marker lines that belong to no block exactly as ``init`` writes it.

    A marker line inside a fenced code block is the user's text, not a doubt.
    """
    parts: list[str] = []
    for is_code, chunk in _segments(text):
        if is_code:
            parts.append("\n" * chunk.count("\n"))
        else:
            parts.append(_OUR_BLOCK.sub(lambda found: "\n" * found.group().count("\n"), chunk))
    rest = "".join(parts)
    return [
        number
        for number, line in enumerate(rest.split("\n"), start=1)
        if line.strip() in (MARKER_START, MARKER_END)
    ]


def agents_doubt(text: str) -> list[int]:
    """Line numbers of agentplane marker lines in ``text`` that init does not own."""
    return _doubtful_lines(text)


def _warn_doubt(relative: str, lines: Sequence[int]) -> None:
    _log.warning(
        "For the human (a chat should not edit this file): %s was left unchanged. It has an "
        "agentplane marker that is not part of a block as init writes it, on line %s.",
        relative,
        ", ".join(map(str, lines)),
    )


def _plan_agents(repo: Path, relative: str) -> PlannedFile:
    path = _client_file(repo, relative)
    try:
        before = _read_exact(path) if path.is_file() else None
    except UnicodeDecodeError as exc:
        raise ClientConfigError(
            f"{relative} is not UTF-8, so init left it unchanged. "
            f"next: save {relative} as UTF-8, or remove the agentplane block by hand, then run "
            "agentplane init --yes",
            written=[],
        ) from exc
    if before is None:
        after = AGENTS_BLOCK
    elif doubtful := _doubtful_lines(before):
        _warn_doubt(relative, doubtful)
        after = before
    else:
        end = "\r\n" if "\r\n" in before else "\n"
        base, _found = _sub_outside_fences(before, "")
        if base and not base.endswith("\n"):
            base += end
        after = base + AGENTS_BLOCK.replace("\n", end)
    return PlannedFile(
        relative=relative, before=before, after=after, kind="agents", created=before is None
    )


def _merge_mcp(data: dict[str, Any], *, project_id: str, port: int) -> None:
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    servers[_HTTP_SERVER] = {
        "type": "http",
        "url": f"http://127.0.0.1:{port}/mcp/{project_id}",
        "headersHelper": HEADERS_HELPER,
    }
    # The stdio shim was removed (owner decision 2026-12-13): drop only the entry we wrote.
    if _is_our_stdio_entry(servers.get(_STDIO_SERVER)):
        del servers[_STDIO_SERVER]
    data["mcpServers"] = servers


def _is_our_stdio_entry(entry: object) -> bool:
    """True for the old ``agentplane-stdio`` entry we wrote (command agentplane, args mcp ...)."""
    if not isinstance(entry, dict) or entry.get("command") != "agentplane":
        return False
    args = entry.get("args")
    return isinstance(args, list) and bool(args) and args[0] == "mcp"


def _merge_hooks(data: dict[str, Any]) -> None:
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
    for event in EVENT_MAP["claude"]:
        command = hook_command(event)
        groups = hooks.get(event)
        if not isinstance(groups, list):
            groups = []
        if not _hook_present(groups, command):
            groups.append({"hooks": [{"type": "command", "command": command}]})
        hooks[event] = groups
    data["hooks"] = hooks


def _hook_present(groups: list[Any], command: str) -> bool:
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


def _reverse(text: str, kind: str, *, created: bool) -> tuple[str | None, bool, bool]:
    """Return ``(new_text or None to delete, changed, delete)``."""
    if kind == "agents":
        return _reverse_agents(text, created=created)
    if kind == "hooks":
        return _reverse_hooks(text, created=created)
    return _reverse_mcp(text, created=created)


def _reverse_agents(text: str, *, created: bool) -> tuple[str | None, bool, bool]:
    updated, found = _sub_outside_fences(text, "")
    if not found or _doubtful_lines(text):
        return text, False, False
    if not updated.strip():
        # A file init created goes away; one that was empty before init stays, empty.
        return (None, True, True) if created else ("", True, False)
    return updated, True, False


def _reverse_mcp(text: str, *, created: bool) -> tuple[str | None, bool, bool]:
    try:
        data = json.loads(text)
    except ValueError:
        return text, False, False
    if not isinstance(data, dict):
        return text, False, False
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        return text, False, False
    changed = False
    if _HTTP_SERVER in servers:
        del servers[_HTTP_SERVER]
        changed = True
    if _is_our_stdio_entry(servers.get(_STDIO_SERVER)):
        del servers[_STDIO_SERVER]
        changed = True
    if not changed:
        return text, False, False
    if created or (not servers and set(data) <= {"mcpServers"}):
        return None, True, True
    data["mcpServers"] = servers
    return json.dumps(data, indent=2) + "\n", True, False


def _reverse_hooks(text: str, *, created: bool) -> tuple[str | None, bool, bool]:
    try:
        data = json.loads(text)
    except ValueError:
        return text, False, False
    if not isinstance(data, dict):
        return text, False, False
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return text, False, False
    changed = False
    for event, groups in list(hooks.items()):
        if not isinstance(groups, list):
            continue
        kept_groups: list[Any] = []
        for group in groups:
            if not isinstance(group, dict):
                kept_groups.append(group)
                continue
            entries = group.get("hooks")
            if not isinstance(entries, list):
                kept_groups.append(group)
                continue
            kept = [
                entry
                for entry in entries
                if not (
                    isinstance(entry, dict)
                    and str(entry.get("command") or "").startswith("agentplane hook claude ")
                )
            ]
            if len(kept) != len(entries):
                changed = True
            if kept:
                group = dict(group)
                group["hooks"] = kept
                kept_groups.append(group)
            else:
                changed = True
        if kept_groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
            changed = True
    if not changed:
        return text, False, False
    if created or (not hooks and set(data) <= {"hooks"}):
        return None, True, True
    data["hooks"] = hooks
    return json.dumps(data, indent=2) + "\n", True, False

"""The files and links of a task, kept in its own folder under the project's state."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentplane.domain import attachments as rules
from agentplane.services.clock import Clock, iso
from agentplane.storage.db import database_file, read_connection
from agentplane.storage.repositories import workflow as repo

__all__ = ["attach_file", "attach_link", "list_files", "read_file"]

# Written by this module; never listed or attached as a file of its own.
_LINKS = "links.jsonl"
_PREVIEW_BYTES = 200_000


def _folder(state_dir: Path, task_id: str) -> Path:
    """Worked out from the project, so a folder stored under an old path does not matter."""
    if database_file(state_dir).exists():
        with read_connection(state_dir) as conn:
            if repo.get_task(conn, task_id) is not None:
                return state_dir / "artifacts" / task_id
    raise KeyError(f"unknown task: {task_id}")


def _plain(path: Path, folder: Path) -> bool:
    """A real file that lies in the task folder itself, not a link out of it."""
    return not path.is_symlink() and path.is_file() and path.resolve().parent == folder.resolve()


def _links(folder: Path) -> list[dict[str, Any]]:
    try:
        lines = (folder / _LINKS).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [entry for entry in map(_entry, lines) if entry is not None]


def _entry(line: str) -> dict[str, Any] | None:
    """One stored link; ``None`` for a line someone broke by hand."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def list_files(state_dir: Path, task_id: str) -> dict[str, Any]:
    folder = _folder(state_dir, task_id)
    files = []
    if folder.is_dir() and not folder.is_symlink():
        for path in sorted(folder.iterdir()):
            if path.name == _LINKS or path.name.startswith(".") or not _plain(path, folder):
                continue
            stat = path.stat()
            files.append(
                {
                    "name": path.name,
                    "size": stat.st_size,
                    "modified": iso(datetime.fromtimestamp(stat.st_mtime, UTC)),
                    "kind": rules.file_kind(path.name),
                }
            )
    return {"files": files, "links": _links(folder)}


def read_file(state_dir: Path, task_id: str, name: str) -> dict[str, Any]:
    """One file as data for a preview: text as text, a picture as base64, else nothing."""
    folder = _folder(state_dir, task_id)
    path = folder / name
    if Path(name).name != name or name == _LINKS or not _plain(path, folder):
        raise KeyError(f"unknown file: {name}")
    kind = rules.file_kind(name)
    size = path.stat().st_size
    answer: dict[str, Any] = {"name": name, "size": size, "kind": kind}
    if kind == "text":
        with path.open("rb") as handle:
            answer["text"] = handle.read(_PREVIEW_BYTES).decode("utf-8", errors="replace")
        answer["truncated"] = size > _PREVIEW_BYTES
    elif kind == "image" and size <= rules.MAX_BYTES:
        answer["base64"] = base64.b64encode(path.read_bytes()).decode("ascii")
    return answer


def _write(folder: Path, name: str, data: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink():
        raise ValueError("the task folder is a link; nothing was attached")
    try:
        with (folder / name).open("xb") as handle:
            handle.write(data)
    except FileExistsError:
        raise ValueError(f"{name} is already there. next: attach it under another name") from None


def attach_file(state_dir: Path, task_id: str, name: str, data: bytes) -> dict[str, Any]:
    """Add one file. Nothing is overwritten."""
    folder = _folder(state_dir, task_id)
    if name == _LINKS:
        raise ValueError(f"file name not allowed: {name!r}")
    rules.check_file(name, data)
    _write(folder, name, data)
    return {"name": name, "size": len(data), "kind": rules.file_kind(name)}


def attach_link(
    state_dir: Path,
    task_id: str,
    url: str,
    title: str,
    *,
    by: str,
    snapshot: tuple[str, bytes] | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Add a link, with an optional dated copy of what it showed."""
    folder = _folder(state_dir, task_id)
    rules.check_link(url, title)
    now = iso(clock() if clock else datetime.now(UTC))
    entry = {"url": url, "title": title.strip(), "by": by, "at": now, "snapshot": None}
    if snapshot is not None:
        name = f"{now[:10]}-{snapshot[0]}"
        rules.check_file(name, snapshot[1])
        _write(folder, name, snapshot[1])
        entry["snapshot"] = name
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / _LINKS).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry

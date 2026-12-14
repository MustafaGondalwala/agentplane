"""Session handoffs under ``.agentplane/knowledge/checkpoints/`` (ADR-0005).

Files are git-tracked markdown. ``resume`` lists the newest ones for a module.
Ported shape from the origin context hub; paths and names follow ADR-0005.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from agentplane.services.clock import Clock, utc_now
from agentplane.storage.repo_paths import is_inside, require_inside

__all__ = ["Checkpoint", "CheckpointError", "list_checkpoints", "write_checkpoint"]

_log = logging.getLogger(__name__)
_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")
_REL = Path(".agentplane") / "knowledge" / "checkpoints"


class CheckpointError(ValueError):
    """A checkpoint write or list call was given a bad argument."""


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """One handoff on disk. ``path`` is relative to the repository root."""

    id: str
    path: str
    at: str
    agent: str
    module: str
    summary: str
    next: tuple[str, ...]
    failed: tuple[str, ...]


def write_checkpoint(
    *,
    root: Path,
    agent: str,
    module: str,
    done: Sequence[str] | None = None,
    state: Sequence[str] | None = None,
    next_steps: Sequence[str] | None = None,
    blockers: Sequence[str] | None = None,
    failed: Sequence[str] | None = None,
    decisions: Sequence[str] | None = None,
    files: Sequence[str] | None = None,
    clock: Clock = utc_now,
) -> Checkpoint:
    """Write one markdown handoff and return its record."""
    root = _require_path(root, "root")
    agent = _token(agent, "agent")
    module = _token(module, "module")
    now = clock()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    safe_module = _SAFE.sub("-", module)
    safe_agent = _SAFE.sub("-", agent)
    done_list = _clean(done)
    next_list = _clean(next_steps)
    failed_list = _clean(failed)
    at = now.isoformat(timespec="seconds")
    text = "\n".join(
        [
            f"# Checkpoint — `{module}` — `{agent}` — {at}",
            "",
            f"- **agent:** `{agent}`",
            f"- **module:** `{module}`",
            "",
            "## Done",
            _bullets(done_list),
            "",
            "## Current state",
            _bullets(_clean(state)),
            "",
            "## Next steps",
            _bullets(next_list),
            "",
            "## What failed",
            _bullets(failed_list),
            "",
            "## Blockers / open questions",
            _bullets(_clean(blockers)),
            "",
            "## Decisions",
            _bullets(_clean(decisions)),
            "",
            "## Files touched",
            _bullets([f"`{item}`" for item in _clean(files)]),
            "",
        ]
    )
    folder = require_inside(root, root / _REL)
    folder.mkdir(parents=True, exist_ok=True)
    stem, path = _write_new(root, f"{stamp}-{safe_module}-{safe_agent}", text)
    rel = path.relative_to(root)
    summary = "; ".join(done_list) or "; ".join(next_list) or "(empty)"
    return Checkpoint(
        id=stem,
        path=rel.as_posix(),
        at=at,
        agent=agent,
        module=module,
        summary=_one_line(summary, 240),
        next=tuple(_one_line(item, 200) for item in next_list[:5]),
        failed=tuple(_one_line(item, 200) for item in failed_list[:5]),
    )


def _write_new(root: Path, stem: str, text: str) -> tuple[str, Path]:
    """Write a new file and never over an older one of the same second.

    A later one gets ``~2``, ``~3``: it sorts after the first, as the newer of the two.
    """
    number = 1
    while True:
        name = stem if number == 1 else f"{stem}~{number}"
        path = require_inside(root, root / _REL / f"{name}.md")
        try:
            with path.open("x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            number += 1
            continue
        return name, path


def list_checkpoints(
    root: Path,
    *,
    module: str | None = None,
    agent: str | None = None,
    limit: int = 5,
) -> list[Checkpoint]:
    """Return the newest checkpoints, optionally filtered by module or agent."""
    root = _require_path(root, "root")
    if type(limit) is not int or limit < 1:
        raise CheckpointError("limit must be a positive int")
    folder = root / _REL
    if not folder.is_dir():
        return []
    want_module = module.strip() if isinstance(module, str) and module.strip() else None
    want_agent = agent.strip() if isinstance(agent, str) and agent.strip() else None
    found: list[Checkpoint] = []
    for path in sorted(folder.glob("*.md"), key=lambda item: item.stem, reverse=True):
        if not is_inside(root, path):
            _log.warning("checkpoint at %s leads outside the repository; not read", path)
            continue
        parsed = _parse(path, root)
        if parsed is None:
            continue
        if want_module is not None and parsed.module != want_module:
            continue
        if want_agent is not None and parsed.agent != want_agent:
            continue
        found.append(parsed)
        if len(found) >= limit:
            break
    return found


def _parse(path: Path, root: Path) -> Checkpoint | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _log.warning("checkpoint unreadable at %s: %s", path, exc)
        return None
    agent = _meta(text, "agent") or "unknown"
    module = _meta(text, "module") or "general"
    at = ""
    for line in text.splitlines()[:3]:
        if "—" in line:
            at = line.rsplit("—", 1)[-1].strip()
            break
    done = _section(text, "Done")
    next_steps = _section(text, "Next steps")
    failed = _section(text, "What failed")
    summary = "; ".join(done) or "; ".join(next_steps) or "(empty)"
    rel = path.relative_to(root).as_posix()
    return Checkpoint(
        id=path.stem,
        path=rel,
        at=at,
        agent=agent,
        module=module,
        summary=_one_line(summary, 240),
        next=tuple(_one_line(item, 200) for item in next_steps[:5]),
        failed=tuple(_one_line(item, 200) for item in failed[:5]),
    )


def _meta(text: str, field: str) -> str | None:
    marker = f"- **{field}:** `"
    for line in text.splitlines():
        if line.startswith(marker) and line.endswith("`"):
            return line[len(marker) : -1]
    return None


def _section(text: str, title: str) -> list[str]:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip() == f"## {title}":
            start = index + 1
            break
    if start is None:
        return []
    out: list[str] = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        stripped = line.strip()
        if stripped.startswith("- "):
            item = stripped[2:].strip()
            if item and item != "(none)":
                if item.startswith("`") and item.endswith("`"):
                    item = item[1:-1]
                out.append(item)
    return out


def _clean(items: Sequence[str] | None) -> list[str]:
    return [item.strip() for item in (items or []) if isinstance(item, str) and item.strip()]


def _bullets(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items) if items else "- (none)"


def _one_line(text: str, limit: int) -> str:
    compact = " ".join(text.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


def _token(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CheckpointError(f"{label} is required")
    return value.strip()


def _require_path(value: object, label: str) -> Path:
    if not isinstance(value, Path):
        raise TypeError(f"{label} must be an explicit pathlib.Path, got {type(value).__name__}")
    return value

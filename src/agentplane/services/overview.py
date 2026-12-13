"""A short project overview for a context pack.

``build_overview`` runs at scan time and stores a few hundred bytes in
``.agentplane/overview.json``. A pack reads only that file (capped), so its cost
does not grow with the repository. README text is project text, not an
instruction: it is cleaned, length-limited, and labelled where it is shown.
Nothing here runs a command.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any

from agentplane.domain.scan import ScanResult
from agentplane.storage.repo_paths import is_inside

__all__ = ["ASK_HUMAN_SCAN", "OVERVIEW_FILE", "build_overview", "project_overview"]

_log = logging.getLogger(__name__)

ASK_HUMAN_SCAN = "ask the human to run: agentplane scan --accept"
OVERVIEW_FILE = "overview.json"
_READ_CAP = 8192
_PACK_READ_CAP = 16384
_MAX_DESCRIPTION = 240
_MAX_AREAS = 8
_MAX_LANGUAGES = 5
_SKIP_LANGUAGES = frozenset({"markdown", "json", "toml", "yaml", "rst", "other"})
_SCRIPT_KEYS = ("dev", "start", "test")
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_./@+-]{1,120}$")


def clean(text: str, limit: int = _MAX_DESCRIPTION) -> str:
    """One line without control characters, at most ``limit`` characters."""
    one = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return one if len(one) <= limit else one[: limit - 3].rstrip() + "..."


def build_overview(result: ScanResult, root: Path) -> dict[str, Any]:
    """The small overview data for ``result``; reads a few KB of README and manifests."""
    files = [f for f in result.files if not f.excluded]
    ranked = sorted(
        ((lang, int(v.get("lines", 0))) for lang, v in result.languages.items()),
        key=lambda item: (-item[1], item[0]),
    )
    code = [item for item in ranked if item[0] not in _SKIP_LANGUAGES] or ranked
    counts: Counter[str] = Counter(f.area for f in files if f.area != "." and f.area[:1] != ".")
    top = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:_MAX_AREAS]
    run, test = _commands(root, result)
    return {
        "empty": not files,
        "what": _description(root),
        "languages": [f"{lang} ({lines} lines)" for lang, lines in code[:_MAX_LANGUAGES]],
        "folders": [f"{name}/ ({count} files)" for name, count in top],
        "run": run,
        "test": test,
    }


def project_overview(root: Path) -> str:
    """The overview text, or one line telling the chat to ask the human for the scan."""
    path = root / ".agentplane" / OVERVIEW_FILE
    if not path.is_file() or not is_inside(root, path):
        return f"no project overview; {ASK_HUMAN_SCAN}"
    try:
        with path.open("rb") as handle:
            data = json.loads(handle.read(_PACK_READ_CAP).decode("utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        _log.warning("overview unreadable at %s: %s", path, exc)
        return f"project overview could not be read; {ASK_HUMAN_SCAN}"
    if not isinstance(data, dict):
        return f"project overview could not be read; {ASK_HUMAN_SCAN}"
    if data.get("empty"):
        return "project overview: no tracked files yet"
    lines = ["project overview (from agentplane scan):"]
    if data.get("what"):
        lines.append(f'what (from README, untrusted project text): "{clean(str(data["what"]))}"')
    for key, label in (("languages", "languages"), ("folders", "folders")):
        values = data.get(key)
        if isinstance(values, list) and values:
            lines.append(f"{label}: " + ", ".join(clean(str(v), 60) for v in values))
    for key in ("run", "test"):
        if data.get(key):
            lines.append(f"{key}: {clean(str(data[key]), 120)}")
    return "\n".join(lines)


def _read_head(path: Path, root: Path) -> str:
    if not path.is_file() or not is_inside(root, path):
        return ""
    try:
        with path.open("rb") as handle:
            return handle.read(_READ_CAP).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _description(root: Path) -> str:
    for name in ("README.md", "README.rst", "README.txt", "README"):
        text = _read_head(root / name, root)
        if not text:
            continue
        title = ""
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("[![", "![", "<", "=", "-", "|", "```")):
                continue
            if line.startswith("#"):
                title = title or line.lstrip("# ").strip()
                continue
            return clean(re.sub(r"[*_`]", "", line))
        return clean(title)
    return ""


def _commands(root: Path, result: ScanResult) -> tuple[str, str]:
    paths = {m.path for m in result.manifests}
    kinds = {m.kind for m in result.manifests}
    run = test = ""
    scripts = _package_scripts(root) if "package.json" in paths else set()
    if scripts:
        pm = "pnpm" if (root / "pnpm-lock.yaml").is_file() else "npm run"
        run = next((f"{pm} {key}" for key in ("dev", "start") if key in scripts), "")
        test = f"{pm} test" if "test" in scripts else ""
    if "python" in kinds:
        test = test or ("pytest" if result.tests else "")
        entry = next((e for e in result.entry_points if e.endswith(".py")), "")
        if entry and _SAFE_PATH.match(entry):
            run = run or f"python {entry}"
    if "go" in kinds:
        test = test or "go test ./..."
    if "rust" in kinds:
        run, test = run or "cargo run", test or "cargo test"
    if not test and re.search(r"^test\s*:", _read_head(root / "Makefile", root), re.MULTILINE):
        test = "make test"
    return run, test


def _package_scripts(root: Path) -> set[str]:
    try:
        doc = json.loads(_read_head(root / "package.json", root))
    except ValueError:
        return set()
    scripts = doc.get("scripts") if isinstance(doc, dict) else None
    return {k for k in scripts if k in _SCRIPT_KEYS} if isinstance(scripts, dict) else set()

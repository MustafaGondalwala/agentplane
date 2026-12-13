"""A short project overview for a context pack, read from the local scan output.

It answers four questions for a chat that has no module map: what the project
is, which languages it uses, which folders matter, and how to run and test it.
The input is ``.agentplane/scan.json`` (written by ``agentplane scan``) plus the
README and the manifests it names. Nothing here runs a command.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any

from agentplane.storage.repo_paths import is_inside

__all__ = ["SCAN_COMMAND", "project_overview"]

_log = logging.getLogger(__name__)

SCAN_COMMAND = "agentplane scan --accept"
_MAX_DESCRIPTION = 240
_MAX_AREAS = 8
_MAX_LANGUAGES = 5
_SKIP_LANGUAGES = frozenset({"markdown", "json", "toml", "yaml", "rst", "other"})
_SCRIPT_KEYS = ("dev", "start", "build", "test", "lint")


def project_overview(root: Path) -> str:
    """Return the overview text, or one line naming the command that creates it."""
    path = root / ".agentplane" / "scan.json"
    missing = f"no project overview. next: {SCAN_COMMAND}"
    if not path.is_file() or not is_inside(root, path):
        return missing
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        _log.warning("scan.json unreadable at %s: %s", path, exc)
        return f"project overview could not be read. next: {SCAN_COMMAND}"
    if not isinstance(data, dict):
        return missing
    files = [f for f in data.get("files") or [] if isinstance(f, dict) and not f.get("excluded")]
    if not files:
        return (
            "project overview: no tracked files yet. next: git add some files, then agentplane scan"
        )
    lines = ["project overview (from agentplane scan):"]
    what = _description(root, data)
    if what:
        lines.append(f"what: {what}")
    languages = _languages(data)
    if languages:
        lines.append(f"languages: {languages}")
    areas = _areas(files)
    if areas:
        lines.append(f"folders: {areas}")
    run, test = _commands(root, data)
    if run:
        lines.append(f"run: {run}")
    if test:
        lines.append(f"test: {test}")
    return "\n".join(lines)


def _description(root: Path, data: dict[str, Any]) -> str:
    readme = next(
        (
            name
            for name in ("README.md", "README.rst", "README.txt", "README")
            if (root / name).is_file()
        ),
        "",
    )
    if readme and is_inside(root, root / readme):
        try:
            text = (root / readme).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        title = ""
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("[![", "![", "<", "=", "-", "|", "```")):
                continue
            if line.startswith("#"):
                title = title or line.lstrip("# ").strip()
                continue
            return _clip(" ".join(re.sub(r"[*_`]", "", line).split()))
        if title:
            return _clip(title)
    names = [m.get("name") for m in data.get("manifests") or [] if isinstance(m, dict)]
    name = next((str(n) for n in names if n), "")
    return f"{name} (no README)" if name else ""


def _clip(text: str) -> str:
    return text if len(text) <= _MAX_DESCRIPTION else text[: _MAX_DESCRIPTION - 3].rstrip() + "..."


def _languages(data: dict[str, Any]) -> str:
    stats = data.get("languages") or {}
    ranked = sorted(
        ((lang, int(v.get("lines", 0))) for lang, v in stats.items() if isinstance(v, dict)),
        key=lambda item: (-item[1], item[0]),
    )
    code = [item for item in ranked if item[0] not in _SKIP_LANGUAGES] or ranked
    return ", ".join(f"{lang} ({lines} lines)" for lang, lines in code[:_MAX_LANGUAGES])


def _areas(files: list[dict[str, Any]]) -> str:
    counts: Counter[str] = Counter(
        str(f.get("area"))
        for f in files
        if f.get("area") and f.get("area") != "." and not str(f.get("area")).startswith(".")
    )
    top = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:_MAX_AREAS]
    return ", ".join(f"{name}/ ({count} files)" for name, count in top)


def _commands(root: Path, data: dict[str, Any]) -> tuple[str, str]:
    paths = {
        str(m.get("path")): str(m.get("kind"))
        for m in data.get("manifests") or []
        if isinstance(m, dict)
    }
    kinds = set(paths.values())
    entries = [str(e) for e in data.get("entry_points") or []]
    has_tests = bool(data.get("tests"))
    run = ""
    test = ""
    scripts = _package_scripts(root, paths)
    if scripts:
        pm = "pnpm" if (root / "pnpm-lock.yaml").is_file() else "npm run"
        run = next((f"{pm} {key}" for key in ("dev", "start") if key in scripts), "")
        test = f"{pm} test" if "test" in scripts else ""
    if (
        "python" in str(kinds)
        or "pyproject" in str(kinds)
        or any(p.endswith("pyproject.toml") for p in paths)
    ):
        test = test or ("pytest" if has_tests else "")
        run = run or (f"python {entries[0]}" if entries and entries[0].endswith(".py") else "")
    if any(p.endswith("go.mod") for p in paths):
        test = test or "go test ./..."
    if any(p.endswith("Cargo.toml") for p in paths):
        run = run or "cargo run"
        test = test or "cargo test"
    makefile = root / "Makefile"
    if makefile.is_file() and is_inside(root, makefile):
        try:
            text = makefile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        test = test or ("make test" if re.search(r"^test\s*:", text, re.MULTILINE) else "")
    return run, test


def _package_scripts(root: Path, paths: dict[str, str]) -> dict[str, str]:
    rel = next((p for p in paths if p == "package.json"), "")
    if not rel or not is_inside(root, root / rel):
        return {}
    try:
        doc = json.loads((root / rel).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    scripts = doc.get("scripts") if isinstance(doc, dict) else None
    if not isinstance(scripts, dict):
        return {}
    return {k: str(v) for k, v in scripts.items() if k in _SCRIPT_KEYS}

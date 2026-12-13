"""Readable search output: each hit with a snippet, and what to do when nothing matches.

A snippet is text from a repository file, so it is read only from inside the repository
(``is_inside``) and printed a few lines at a time, each behind a bar.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agentplane.storage.repo_paths import is_inside

SNIPPET_LINES = 6
_BAR = "│"


def _printable(text: str) -> str:
    return "".join(ch if ch.isprintable() else " " for ch in text)


def snippet(repo: Path, rel: str, start: int, end: int) -> list[str]:
    """Up to ``SNIPPET_LINES`` numbered lines of ``rel`` from ``start``, each behind a bar."""
    path = repo / rel
    if not is_inside(repo, path) or not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    first = max(1, int(start))
    last = min(len(lines), int(end), first + SNIPPET_LINES - 1)
    return [f"  {_BAR} {n:>4} {_printable(lines[n - 1])}" for n in range(first, last + 1)]


def empty_hints(indexed: bool, provider: str) -> list[str]:
    """What to do when a search finds nothing, given whether the index exists and its provider."""
    if not indexed:
        return ["Nothing is indexed yet: run agentplane index."]
    if provider == "none":
        return [
            "No keyword match. Try the words the code uses, or run agentplane index to refresh it.",
            "For search by meaning, start Ollama with nomic-embed-text and run agentplane index.",
        ]
    return ["No match. Try broader terms, or run agentplane index to refresh it."]


def text(result: Mapping[str, Any], repo: Path) -> str:
    """The search result as text: one block per hit, or the hints for an empty result."""
    query = str(result.get("query", ""))
    hits = list(result.get("hits") or [])
    if not hits:
        indexed = bool(result.get("indexed", True))
        provider = str(result.get("provider", "none"))
        return "\n".join([f"No results for {query!r}.", *empty_hints(indexed, provider)])
    out = [f"{len(hits)} result(s) for {query!r}:"]
    for hit in hits:
        out.append(f"{hit['path']}:{hit['start_line']}-{hit['end_line']}")
        score = float(hit.get("score") or 0.0)
        out.append(
            f"  symbol {hit.get('symbol') or '-'} · module {hit.get('module') or '-'}"
            f" · {hit.get('source') or '-'} · score {score:.2f}"
        )
        out.extend(snippet(repo, str(hit["path"]), hit["start_line"], hit["end_line"]))
        out.append("")
    return "\n".join(out).rstrip("\n")

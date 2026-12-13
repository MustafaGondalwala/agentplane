"""Build index chunks from a ``ScanResult`` (ADR-0006 §3)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from agentplane.domain.chunk import Chunk, content_hash, file_hash
from agentplane.domain.modules import ModuleMap, ModuleMapError, parse_modules
from agentplane.domain.scan import ScanResult, SymbolRecord
from agentplane.storage.repo_paths import is_inside

__all__ = ["chunk_from_scan"]

_WINDOW = 60
_OVERLAP = 10
_CLASS_SPLIT = 120
# Embedding models have a fixed context; nomic-embed-text in Ollama rejects about 4,000 characters.
_MAX_CHARS = 3000


def chunk_from_scan(
    result: ScanResult,
    *,
    root: Path,
    modules: ModuleMap | None = None,
) -> list[Chunk]:
    """Turn scan symbols (and windowed leftovers) into chunks with content hashes."""
    repo = root.resolve()
    mod_map = modules if modules is not None else _load_modules(repo)
    by_path: dict[str, list[SymbolRecord]] = {}
    for sym in result.symbols:
        if sym.kind == "argparse_command":
            continue
        by_path.setdefault(sym.path, []).append(sym)

    chunks: list[Chunk] = []
    for rec in result.files:
        if rec.excluded:
            continue
        path = rec.path
        abs_path = repo / path
        text = _read_file(abs_path)
        if text is None or not text.strip():
            continue
        f_hash = file_hash(text)
        module = _module_for(path, mod_map)
        lines = text.splitlines()
        if rec.language == "python" and path.endswith(".py"):
            chunks.extend(
                _python_chunks(path, lines, by_path.get(path, []), f_hash, module, rec.language)
            )
        else:
            chunks.extend(_window_chunks(path, lines, f_hash, module, rec.language))
    chunks = [piece for chunk in chunks for piece in _bounded(chunk)]
    chunks.sort(key=lambda c: (c.path, c.start_line, c.symbol))
    return chunks


def _bounded(chunk: Chunk) -> list[Chunk]:
    """Split ``chunk`` into pieces of at most ``_MAX_CHARS`` characters.

    Pieces end at line breaks; a single longer line is cut.
    """
    if len(chunk.text) <= _MAX_CHARS:
        return [chunk]
    pieces: list[tuple[int, int, str]] = []
    for number, line in enumerate(chunk.text.split("\n"), start=chunk.start_line):
        for at in range(0, len(line) or 1, _MAX_CHARS):
            part = line[at : at + _MAX_CHARS]
            if pieces and len(pieces[-1][2]) + 1 + len(part) <= _MAX_CHARS and not at:
                start, _, body = pieces[-1]
                pieces[-1] = (start, number, f"{body}\n{part}")
            else:
                pieces.append((number, number, part))
    windowed = chunk.symbol.startswith("lines:")
    return [
        replace(
            chunk,
            start_line=start,
            end_line=end,
            symbol=f"lines:{start}-{end}" if windowed else chunk.symbol,
            content_hash=content_hash(body),
            text=body,
        )
        for start, end, body in pieces
        if body.strip()
    ]


def _load_modules(repo: Path) -> ModuleMap | None:
    for name in ("modules.toml", "modules.proposed.toml"):
        path = repo / ".agentplane" / name
        if not path.is_file() or not is_inside(repo, path):
            continue
        parsed = _parse_modules_file(path)
        if parsed is not None:
            return parsed
    return None


def _read_file(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _parse_modules_file(path: Path) -> ModuleMap | None:
    try:
        return parse_modules(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ModuleMapError):
        return None


def _module_for(rel: str, mod_map: ModuleMap | None) -> str:
    if mod_map is None:
        return ""
    primary = mod_map.primary(rel)
    return primary or ""


def _python_chunks(
    path: str,
    lines: Sequence[str],
    symbols: Sequence[SymbolRecord],
    f_hash: str,
    module: str,
    language: str,
) -> list[Chunk]:
    # Prefer top-level classes and functions; methods stay with class unless long.
    tops = [s for s in symbols if s.kind in {"class", "function"} and not s.parent]
    if not tops:
        return _window_chunks(path, lines, f_hash, module, language)
    covered: set[int] = set()
    out: list[Chunk] = []
    for sym in sorted(tops, key=lambda s: s.start_line):
        start, end = _with_decorators(lines, sym.start_line), sym.end_line
        if sym.kind == "class" and (end - start + 1) > _CLASS_SPLIT:
            methods = [
                m for m in symbols if m.kind == "method" and m.parent == sym.name and m.path == path
            ]
            if methods:
                # Class header through first method, then each method alone.
                first = min(m.start_line for m in methods)
                header_end = max(start, _with_decorators(lines, first) - 1)
                out.append(
                    _slice_chunk(path, lines, start, header_end, sym.name, language, module, f_hash)
                )
                for line_n in range(start, header_end + 1):
                    covered.add(line_n)
                for method in sorted(methods, key=lambda m: m.start_line):
                    out.append(
                        _slice_chunk(
                            path,
                            lines,
                            _with_decorators(lines, method.start_line),
                            method.end_line,
                            f"{sym.name}.{method.name}",
                            language,
                            module,
                            f_hash,
                        )
                    )
                    first_line = _with_decorators(lines, method.start_line)
                    for line_n in range(first_line, method.end_line + 1):
                        covered.add(line_n)
                continue
        out.append(_slice_chunk(path, lines, start, end, sym.name, language, module, f_hash))
        for line_n in range(start, end + 1):
            covered.add(line_n)
    # Module-level code between symbols: each contiguous uncovered run is windowed on its own.
    for first, last in _uncovered_runs(lines, covered):
        out.extend(_window_range(path, lines, first, last, f_hash, module, language))
    return out


def _with_decorators(lines: Sequence[str], start: int) -> int:
    """Move ``start`` up over the single-line decorators directly above a definition."""
    while start > 1 and lines[start - 2].lstrip().startswith("@"):
        start -= 1
    return start


def _uncovered_runs(lines: Sequence[str], covered: set[int]) -> list[tuple[int, int]]:
    """Contiguous ``(first, last)`` runs outside ``covered``, without blank edges."""
    runs: list[tuple[int, int]] = []
    first = last = 0
    for number, line in enumerate(lines, start=1):
        if number in covered:
            if first:
                runs.append((first, last))
            first = 0
        elif line.strip():
            first = first or number
            last = number
    if first:
        runs.append((first, last))
    return runs


def _window_chunks(
    path: str,
    lines: Sequence[str],
    f_hash: str,
    module: str,
    language: str,
) -> list[Chunk]:
    if not lines:
        return []
    return _window_range(path, lines, 1, len(lines), f_hash, module, language)


def _window_range(
    path: str,
    lines: Sequence[str],
    first: int,
    last: int,
    f_hash: str,
    module: str,
    language: str,
) -> list[Chunk]:
    """Overlapping windows of at most ``_WINDOW`` lines inside ``first``..``last``."""
    out: list[Chunk] = []
    start = first
    while True:
        end = min(start + _WINDOW - 1, last)
        out.append(
            _slice_chunk(path, lines, start, end, f"lines:{start}-{end}", language, module, f_hash)
        )
        if end == last:
            return out
        start += _WINDOW - _OVERLAP


def _slice_chunk(
    path: str,
    lines: Sequence[str],
    start: int,
    end: int,
    symbol: str,
    language: str,
    module: str,
    f_hash: str,
) -> Chunk:
    start = max(1, start)
    end = min(len(lines), max(start, end))
    body = "\n".join(lines[start - 1 : end])
    return Chunk(
        path=path,
        start_line=start,
        end_line=end,
        symbol=symbol,
        language=language,
        module=module,
        content_hash=content_hash(body),
        file_hash=f_hash,
        text=body,
    )

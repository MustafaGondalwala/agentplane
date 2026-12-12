"""Build index chunks from a ``ScanResult`` (ADR-0006 §3)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from agentplane.domain.chunk import Chunk, content_hash, file_hash
from agentplane.domain.modules import ModuleMap, ModuleMapError, parse_modules
from agentplane.domain.scan import ScanResult, SymbolRecord

__all__ = ["chunk_from_scan"]

_WINDOW = 60
_OVERLAP = 10
_CLASS_SPLIT = 120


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
    chunks.sort(key=lambda c: (c.path, c.start_line, c.symbol))
    return chunks


def _load_modules(repo: Path) -> ModuleMap | None:
    for name in ("modules.toml", "modules.proposed.toml"):
        path = repo / ".agentplane" / name
        if not path.is_file():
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
        start, end = sym.start_line, sym.end_line
        if sym.kind == "class" and (end - start + 1) > _CLASS_SPLIT:
            methods = [
                m for m in symbols if m.kind == "method" and m.parent == sym.name and m.path == path
            ]
            if methods:
                # Class header through first method, then each method alone.
                first = min(m.start_line for m in methods)
                header_end = max(start, first - 1)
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
                            method.start_line,
                            method.end_line,
                            f"{sym.name}.{method.name}",
                            language,
                            module,
                            f_hash,
                        )
                    )
                    for line_n in range(method.start_line, method.end_line + 1):
                        covered.add(line_n)
                continue
        out.append(_slice_chunk(path, lines, start, end, sym.name, language, module, f_hash))
        for line_n in range(start, end + 1):
            covered.add(line_n)
    # Remainder of file (module-level code) as windows
    remainder = [i + 1 for i in range(len(lines)) if (i + 1) not in covered]
    if remainder:
        out.extend(_window_line_numbers(path, lines, remainder, f_hash, module, language))
    return out


def _window_chunks(
    path: str,
    lines: Sequence[str],
    f_hash: str,
    module: str,
    language: str,
) -> list[Chunk]:
    if not lines:
        return []
    nums = list(range(1, len(lines) + 1))
    return _window_line_numbers(path, lines, nums, f_hash, module, language)


def _window_line_numbers(
    path: str,
    lines: Sequence[str],
    line_nums: Sequence[int],
    f_hash: str,
    module: str,
    language: str,
) -> list[Chunk]:
    if not line_nums:
        return []
    out: list[Chunk] = []
    i = 0
    ordered = sorted(line_nums)
    while i < len(ordered):
        start = ordered[i]
        end = ordered[min(i + _WINDOW - 1, len(ordered) - 1)]
        # Use contiguous slice from start to end in file coordinates
        end = min(end, len(lines))
        out.append(
            _slice_chunk(path, lines, start, end, f"lines:{start}-{end}", language, module, f_hash)
        )
        if i + _WINDOW >= len(ordered):
            break
        i += max(1, _WINDOW - _OVERLAP)
    return out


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
    if body and not body.endswith("\n") and end == len(lines):
        pass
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

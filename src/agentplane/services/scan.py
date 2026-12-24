"""Repository scan: inventory, modules, Python symbols, docs, tests (lane D1).

Standard library only (K2). Writes only under ``.agentplane/`` (SC-10).
"""

from __future__ import annotations

import ast
import json
import logging
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import replace
from pathlib import Path

from agentplane.domain.scan import (
    DEFAULT_EXCLUDE_DIR_NAMES,
    DocEntry,
    FileRecord,
    ManifestInfo,
    ModuleProposal,
    ScanError,
    ScanResult,
    SymbolRecord,
    TestMapping,
    is_excluded_path,
    language_for_path,
)
from agentplane.services.overview import OVERVIEW_FILE, build_overview
from agentplane.storage.repo_paths import require_inside

__all__ = [
    "file_symbols",
    "promote_modules",
    "render_modules_toml",
    "render_scan_json",
    "render_scan_md",
    "run_scan",
    "write_scan_outputs",
]

_log = logging.getLogger(__name__)

_MD_HEADING = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
_ARGPARSE_ADD = re.compile(
    r"""\.add_parser\(\s*['"]([^'"]+)['"]""",
)


_MAX_READ_BYTES = 1024 * 1024


_CODE_LANGUAGES = frozenset(
    {"c", "cpp", "csharp", "go", "java", "javascript", "kotlin", "php", "python"}
    | {"ruby", "rust", "shell", "sql", "swift", "typescript"}
)


def run_scan(
    root: Path,
    *,
    extra_exclude_dirs: Sequence[str] | None = None,
    max_files: int | None = None,
) -> ScanResult:
    """Scan a git repository at ``root`` and return a deterministic ``ScanResult``.

    A file over 1 MiB is listed by size and neither counted nor parsed. ``max_files``
    keeps only the first N tracked paths and says so in ``warnings``.

    Raises ``ScanError`` when ``root`` is not a git repository (SC-11).
    """
    repo = root.resolve()
    if not (repo / ".git").exists():
        raise ScanError(f"not a git repository: {repo}")

    extra = frozenset(extra_exclude_dirs or ())
    exclude_names = sorted(DEFAULT_EXCLUDE_DIR_NAMES | extra)

    tracked = _git_ls_files(repo)
    warnings: list[str] = []
    if max_files is not None and len(tracked) > max_files:
        warnings.append(f"capped at {max_files} of {len(tracked)} tracked files")
        tracked = tracked[:max_files]
    files: list[FileRecord] = []
    for rel in tracked:
        abs_path = repo / rel
        # A link is never read: its target may be outside the repository or ignored.
        # A target that is tracked is listed, and scanned, under its own name.
        linked = not _is_plain(abs_path)
        excluded = linked or is_excluded_path(rel, extra_dir_names=extra or None)
        size = 0
        lines = 0
        if abs_path.is_file() and not excluded:
            try:
                size = abs_path.stat().st_size
                raw = abs_path.read_bytes() if size <= _MAX_READ_BYTES else b""
            except OSError:
                raw = b""
            if raw and b"\0" not in raw[:8192]:
                lines = raw.count(b"\n") + (0 if raw.endswith(b"\n") or not raw else 1)
        files.append(
            FileRecord(
                path=rel,
                size=size,
                language=language_for_path(rel),
                lines=lines if not excluded else 0,
                area=_top_area(rel),
                excluded=excluded,
            )
        )
    files.sort(key=lambda f: f.path)

    included = [f for f in files if not f.excluded]
    languages = _language_stats(included)
    manifests = _find_manifests(included)
    agent_docs = sorted(
        f.path
        for f in included
        if f.path in {"AGENTS.md", "CLAUDE.md", "GEMINI.md"}
        or f.path.startswith(".cursor/rules/")
        or f.path.startswith(".agents/")
    )
    entry_points = _find_entry_points(repo, included, manifests)
    symbols = _python_symbols(repo, included)
    docs = _docs_index(repo, included)
    tests = _test_mappings(included)
    modules = _writable(_propose_modules(included, manifests, docs, tests, entry_points))

    return ScanResult(
        root=str(repo),
        files=files,
        languages=languages,
        manifests=manifests,
        modules=modules,
        symbols=symbols,
        docs=docs,
        tests=tests,
        exclude_dir_names=exclude_names,
        entry_points=entry_points,
        agent_docs=agent_docs,
        warnings=warnings,
    )


def _unsafe(text: str) -> bool:
    """True for a control, format, surrogate or line separator character.

    Such a name can add lines to a context pack, break the TOML or rewrite the terminal.
    """
    return any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Co", "Zl", "Zp"} for ch in text)


def _poses(title: str) -> bool:
    """True when a title, on a pack line of its own, would read as an order or a header."""
    return title.lstrip().lower().startswith(("next:", "#"))


def _safe_entries(field: str, values: tuple[str, ...]) -> tuple[str, ...]:
    for value in filter(_unsafe, values):
        _log.warning("%s entry skipped, unsafe file name: %s", field, ascii(value))
    return tuple(value for value in values if not _unsafe(value))


def _writable(modules: Sequence[ModuleProposal]) -> list[ModuleProposal]:
    """The proposal without unsafe names. A name is skipped and reported, never rewritten."""
    kept: list[ModuleProposal] = []
    for module in modules:
        if _poses(module.title) or any(map(_unsafe, (module.name, module.title, *module.paths))):
            _log.warning("module skipped, unsafe folder name: %s", ascii(module.title))
            continue
        kept.append(
            replace(
                module,
                docs=_safe_entries("docs", module.docs),
                tests=_safe_entries("tests", module.tests),
                entry=_safe_entries("entry", module.entry),
            )
        )
    return kept


def write_scan_outputs(result: ScanResult, state_dir: Path) -> dict[str, str]:
    """Write ``scan.json``, ``scan.md``, and ``modules.proposed.toml`` under ``state_dir``."""
    state_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "scan_json": state_dir / "scan.json",
        "scan_md": state_dir / "scan.md",
        "modules_toml": state_dir / "modules.proposed.toml",
        "overview": state_dir / OVERVIEW_FILE,
    }
    for path in paths.values():
        require_inside(state_dir, path)
    paths["scan_json"].write_text(render_scan_json(result), encoding="utf-8")
    paths["scan_md"].write_text(render_scan_md(result), encoding="utf-8")
    paths["modules_toml"].write_text(render_modules_toml(result.modules), encoding="utf-8")
    paths["overview"].write_text(
        json.dumps(build_overview(result, Path(result.root)), indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {key: str(path) for key, path in paths.items()}


def promote_modules(state_dir: Path) -> bool:
    """Copy ``modules.proposed.toml`` to ``modules.toml`` unless a map exists already.

    Returns ``True`` when the map was written. An existing ``modules.toml`` is never
    overwritten, and a proposal with no module in it is not promoted.
    """
    # A link, even a dangling one that leads outside, is an existing map: leave it.
    if (state_dir / "modules.toml").is_symlink():
        return False
    target = require_inside(state_dir, state_dir / "modules.toml")
    proposed = require_inside(state_dir, state_dir / "modules.proposed.toml")
    if target.exists() or not proposed.is_file():
        return False
    text = proposed.read_text(encoding="utf-8")
    if "[modules." not in text:
        return False
    target.write_text(
        text.replace(
            "# Proposed by agentplane scan. Review and copy to modules.toml when approved.",
            "# Accepted from agentplane scan. Edit freely; scan never overwrites this file.",
        ),
        encoding="utf-8",
    )
    return True


def render_scan_json(result: ScanResult) -> str:
    """Deterministic JSON body (SC-9): sorted keys, no timestamps."""
    return json.dumps(result.to_json_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_scan_md(result: ScanResult) -> str:
    """Human-readable scan summary (deterministic section order)."""
    included = [f for f in result.files if not f.excluded]
    excluded_n = sum(1 for f in result.files if f.excluded)
    lines: list[str] = [
        "# Repository scan",
        "",
        f"Root: `{result.root}`",
        "",
        "## Inventory",
        "",
        f"- Tracked files: {len(result.files)}",
        f"- Included: {len(included)}",
        f"- Excluded (generated/vendored): {excluded_n}",
        f"- Total LOC (included): {sum(f.lines for f in included)}",
        "",
        "## Languages",
        "",
    ]
    if result.languages:
        for lang, stats in sorted(result.languages.items()):
            lines.append(f"- {lang}: {stats.get('files', 0)} files, {stats.get('lines', 0)} lines")
    else:
        lines.append("- (none)")
    lines.extend(["", "## Manifests", ""])
    if result.manifests:
        for m in result.manifests:
            lines.append(f"- `{m.path}` ({m.kind}" + (f", name={m.name}" if m.name else "") + ")")
    else:
        lines.append("- (none)")
    lines.extend(["", "## Proposed modules", ""])
    if result.modules:
        for mod in result.modules:
            lines.append(
                f"- `{mod.name}` — {mod.title} "
                f"({len(mod.paths)} paths, {len(mod.tests)} tests, {len(mod.docs)} docs)"
            )
    else:
        lines.append("- (none)")
    lines.extend(["", "## Entry points", ""])
    if result.entry_points:
        for ep in result.entry_points:
            lines.append(f"- `{ep}`")
    else:
        lines.append("- (none)")
    lines.extend(["", "## Agent docs", ""])
    if result.agent_docs:
        for p in result.agent_docs:
            lines.append(f"- `{p}`")
    else:
        lines.append("- (none)")
    lines.extend(
        [
            "",
            "## Symbols",
            "",
            f"- Python symbols: {len(result.symbols)}",
            "",
            "## Docs",
            "",
            f"- Indexed docs: {len(result.docs)}",
            f"- Broken relative links: {sum(len(d.broken_links) for d in result.docs)}",
            "",
            "## Tests",
            "",
            f"- Test files mapped: {len(result.tests)}",
            "",
            "## Exclude directory names",
            "",
        ]
    )
    for name in result.exclude_dir_names:
        lines.append(f"- `{name}`")
    if result.warnings:
        lines.extend(["", "## Warnings", ""])
        for w in result.warnings:
            lines.append(f"- {w}")
    lines.append("")
    return "\n".join(lines)


def render_modules_toml(modules: Sequence[ModuleProposal]) -> str:
    """Render proposed ``modules.toml`` in the I1 modules.toml schema shape."""
    out: list[str] = [
        "# Proposed by agentplane scan. Review and copy to modules.toml when approved.",
        "",
    ]
    for mod in modules:
        out.append(f"[modules.{_toml_key(mod.name)}]")
        out.append(f"title = {_toml_str(mod.title)}")
        out.append(f"role = {_toml_str(mod.role)}")
        if mod.lead:
            out.append(f"lead = {_toml_str(mod.lead)}")
        if mod.summary:
            out.append(f"summary = {_toml_str(mod.summary)}")
        out.append(f"paths = {_toml_array(mod.paths)}")
        out.append(f"docs = {_toml_array(mod.docs)}")
        out.append(f"tests = {_toml_array(mod.tests)}")
        out.append(f"entry = {_toml_array(mod.entry)}")
        out.append(f"outputs = {_toml_array(mod.outputs)}")
        out.append(f"scopes = {_toml_array(mod.scopes)}")
        out.append(f"depends_on = {_toml_array(mod.depends_on)}")
        out.append("")
    return "\n".join(out)


def _git_ls_files(repo: Path) -> list[str]:
    try:
        # Fixed argv; git is the host's documented inventory tool (SC-1).
        proc = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo), "ls-files", "-z"],  # noqa: S607
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ScanError(f"git ls-files failed in {repo}: {exc}") from exc
    raw = proc.stdout.split(b"\0")
    paths = [p.decode("utf-8", errors="surrogateescape") for p in raw if p]
    paths.sort()
    return paths


def _is_plain(path: Path) -> bool:
    """True when no part of ``path`` below its resolved repository is a link."""
    try:
        return path.resolve() == path
    except (OSError, RuntimeError):  # a link loop
        return False


def _top_area(rel_path: str) -> str:
    parts = rel_path.replace("\\", "/").split("/")
    if len(parts) == 1:
        return "."
    return parts[0]


def _language_stats(files: Sequence[FileRecord]) -> dict[str, dict[str, int]]:
    by_lang: dict[str, Counter[str]] = defaultdict(Counter)
    for f in files:
        by_lang[f.language]["files"] += 1
        by_lang[f.language]["lines"] += f.lines
        by_lang[f.language]["bytes"] += f.size
    return {lang: dict(sorted(stats.items())) for lang, stats in sorted(by_lang.items())}


def _find_manifests(files: Sequence[FileRecord]) -> list[ManifestInfo]:
    found: list[ManifestInfo] = []
    for f in files:
        name = f.path.rsplit("/", 1)[-1]
        if name == "pyproject.toml":
            found.append(ManifestInfo(path=f.path, kind="python", name=""))
        elif name == "package.json":
            found.append(ManifestInfo(path=f.path, kind="node", name=""))
        elif name == "Cargo.toml":
            found.append(ManifestInfo(path=f.path, kind="rust", name=""))
        elif name == "go.mod":
            found.append(ManifestInfo(path=f.path, kind="go", name=""))
    found.sort(key=lambda m: m.path)
    return found


def _find_entry_points(
    repo: Path,
    files: Sequence[FileRecord],
    manifests: Sequence[ManifestInfo],
) -> list[str]:
    entries: set[str] = set()
    for f in files:
        base = f.path.rsplit("/", 1)[-1]
        if base in {"cli.py", "__main__.py", "main.py"} or f.path.endswith("/cli/main.py"):
            entries.add(f.path)
        if base in {"manage.py", "app.py"}:
            entries.add(f.path)
    for m in manifests:
        if m.kind == "python" and m.path.endswith("pyproject.toml"):
            text = _read_text(repo / m.path)
            if "[project.scripts]" in text or "scripts]" in text:
                entries.add(m.path)
    return sorted(entries)


def _python_symbols(repo: Path, files: Sequence[FileRecord]) -> list[SymbolRecord]:
    symbols: list[SymbolRecord] = []
    for f in files:
        if f.language != "python" or not f.path.endswith(".py") or f.size > _MAX_READ_BYTES:
            continue
        text = _read_text(repo / f.path)
        if not text.strip():
            continue
        tree = _parse_python(text, f.path)
        if tree is None:
            continue
        symbols.extend(_symbols_from_ast(f.path, tree, text))
    symbols.sort(key=lambda s: (s.path, s.start_line, s.name, s.kind))
    return symbols


def file_symbols(repo: Path, path: str) -> list[SymbolRecord] | None:
    """Symbols of one Python file, with names assigned at module or class level.

    ``None`` when the file cannot be read or parsed, so a caller can tell that
    apart from a file that defines nothing.
    """
    try:
        text = (repo / path).read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(text, filename=path)
    except (OSError, SyntaxError, ValueError):
        return None
    return _symbols_from_ast(path, tree, text) + _assigned_symbols(path, tree)


def _assigned_symbols(path: str, tree: ast.Module) -> list[SymbolRecord]:
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    scopes: list[tuple[str, list[ast.stmt]]] = [("", tree.body)]
    scopes.extend((node.name, node.body) for node in classes)
    out: list[SymbolRecord] = []
    for parent, body in scopes:
        for node in body:
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            else:
                continue
            out.extend(
                SymbolRecord(
                    path=path,
                    name=target.id,
                    kind="variable",
                    start_line=node.lineno,
                    end_line=node.end_lineno or node.lineno,
                    signature=target.id,
                    docstring="",
                    parent=parent,
                )
                for target in targets
                if isinstance(target, ast.Name)
            )
    return out


def _parse_python(text: str, path: str) -> ast.AST | None:
    """Parse Python source; return None when the file is not valid Python."""
    try:
        return ast.parse(text, filename=path)
    except SyntaxError:
        return None


def _symbols_from_ast(path: str, tree: ast.AST, source: str) -> list[SymbolRecord]:
    out: list[SymbolRecord] = []
    for node in tree.body if isinstance(tree, ast.Module) else []:
        if isinstance(node, ast.ClassDef):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            out.append(
                SymbolRecord(
                    path=path,
                    name=node.name,
                    kind="class",
                    start_line=node.lineno,
                    end_line=end,
                    signature=f"class {node.name}",
                    docstring=_docstring(node),
                )
            )
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    c_end = getattr(child, "end_lineno", child.lineno) or child.lineno
                    out.append(
                        SymbolRecord(
                            path=path,
                            name=child.name,
                            kind="method",
                            start_line=child.lineno,
                            end_line=c_end,
                            signature=_func_signature(child),
                            docstring=_docstring(child),
                            parent=node.name,
                        )
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            out.append(
                SymbolRecord(
                    path=path,
                    name=node.name,
                    kind="function",
                    start_line=node.lineno,
                    end_line=end,
                    signature=_func_signature(node),
                    docstring=_docstring(node),
                )
            )
    # argparse subcommands via source patterns (stable, no execution)
    for match in _ARGPARSE_ADD.finditer(source):
        line = source.count("\n", 0, match.start()) + 1
        name = match.group(1)
        out.append(
            SymbolRecord(
                path=path,
                name=name,
                kind="argparse_command",
                start_line=line,
                end_line=line,
                signature=f"argparse:{name}",
                docstring="",
            )
        )
    return out


def _func_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    parts: list[str] = []
    for a in args.posonlyargs:
        parts.append(a.arg)
    if args.posonlyargs:
        parts.append("/")
    for a in args.args:
        parts.append(a.arg)
    if args.vararg is not None:
        parts.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        parts.append("*")
    for a in args.kwonlyargs:
        parts.append(a.arg)
    if args.kwarg is not None:
        parts.append("**" + args.kwarg.arg)
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({', '.join(parts)})"


def _docstring(node: ast.AST) -> str:
    doc = ast.get_docstring(node)  # type: ignore[arg-type]
    if not doc:
        return ""
    # First paragraph only, single line for JSON stability
    first = doc.strip().split("\n\n", 1)[0]
    return " ".join(first.split())


def _docs_index(repo: Path, files: Sequence[FileRecord]) -> list[DocEntry]:
    docs: list[DocEntry] = []
    path_set = {f.path for f in files}
    for f in files:
        if f.language not in {"markdown", "rst"} and not f.path.startswith("docs/"):
            continue
        if not (f.path.endswith(".md") or f.path.endswith(".rst") or f.path.endswith(".mdx")):
            continue
        if f.size > _MAX_READ_BYTES:
            continue
        text = _read_text(repo / f.path)
        title = _doc_title(text, f.path)
        kind = _doc_kind(f.path)
        links: list[str] = []
        broken: list[str] = []
        if f.path.endswith((".md", ".mdx")):
            for _label, target in _MD_LINK.findall(text):
                target = target.strip()
                if not target or target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                clean = target.split("#", 1)[0].split("?", 1)[0]
                if not clean:
                    continue
                links.append(clean)
                resolved = _resolve_doc_link(f.path, clean)
                if (
                    resolved is not None
                    and resolved not in path_set
                    and not (repo / resolved).exists()
                ):
                    broken.append(clean)
        docs.append(
            DocEntry(
                path=f.path,
                title=title,
                kind=kind,
                links=tuple(sorted(set(links))),
                broken_links=tuple(sorted(set(broken))),
            )
        )
    docs.sort(key=lambda d: d.path)
    return docs


def _doc_title(text: str, path: str) -> str:
    match = _MD_HEADING.search(text)
    if match:
        return match.group(1).strip()
    return path.rsplit("/", 1)[-1]


def _doc_kind(path: str) -> str:
    lower = path.lower()
    if "adr" in lower.split("/"):
        return "adr"
    if lower.startswith("docs/"):
        return "docs"
    if lower in {"readme.md", "readme.rst"}:
        return "readme"
    if lower.endswith(".md"):
        return "markdown"
    return "other"


def _resolve_doc_link(from_path: str, link: str) -> str | None:
    if link.startswith("/"):
        return link.lstrip("/")
    base_dir = from_path.rsplit("/", 1)[0] if "/" in from_path else ""
    combined = f"{base_dir}/{link}" if base_dir else link
    parts: list[str] = []
    for part in combined.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/".join(parts)


def _test_mappings(files: Sequence[FileRecord]) -> list[TestMapping]:
    py_sources = [f.path for f in files if f.path.endswith(".py") and "/test" not in f.path]
    # also allow tests not under a *test* segment in the middle of package name oddly
    source_index = {p.rsplit("/", 1)[-1]: p for p in py_sources}
    mappings: list[TestMapping] = []
    for f in files:
        base = f.path.rsplit("/", 1)[-1]
        if not (
            base.startswith("test_")
            or base.endswith("_test.py")
            or "/tests/" in f"/{f.path}/"
            or f.path.startswith("tests/")
        ):
            continue
        if not base.endswith(".py"):
            continue
        candidates: list[str] = []
        stem = base
        if stem.startswith("test_"):
            stem = stem[len("test_") :]
        if stem.endswith("_test.py"):
            stem = stem[: -len("_test.py")] + ".py"
        target_name = stem if stem.endswith(".py") else f"{stem}.py"
        if target_name.startswith("test_"):
            target_name = target_name[len("test_") :]
        if target_name in source_index:
            candidates.append(source_index[target_name])
        # tests/services/test_scan.py -> services/scan.py / **/scan.py
        rel = f.path
        if rel.startswith("tests/"):
            guess = rel[len("tests/") :]
            gbase = guess.rsplit("/", 1)[-1]
            if gbase.startswith("test_"):
                src_base = gbase[len("test_") :]
                parent = guess.rsplit("/", 1)[0] if "/" in guess else ""
                for src in py_sources:
                    name_hit = src.endswith("/" + src_base) or src == src_base
                    parent_hit = (
                        not parent or f"/{parent}/" in f"/{src}" or src.startswith(parent + "/")
                    )
                    if name_hit and parent_hit:
                        candidates.append(src)
        uniq = tuple(sorted(set(candidates)))
        mappings.append(TestMapping(test_path=f.path, source_candidates=uniq))
    mappings.sort(key=lambda t: t.test_path)
    return mappings


def _propose_modules(
    files: Sequence[FileRecord],
    manifests: Sequence[ManifestInfo],
    docs: Sequence[DocEntry],
    tests: Sequence[TestMapping],
    entry_points: Sequence[str],
) -> list[ModuleProposal]:
    """Propose modules from layout: src packages, top-level areas, docs, tests."""
    proposals: dict[str, ModuleProposal] = {}

    # Python package under src/
    src_pkgs: set[str] = set()
    for f in files:
        if f.path.startswith("src/") and f.path.endswith("/__init__.py"):
            parts = f.path.split("/")
            if len(parts) >= 3:
                src_pkgs.add(parts[1])
    for pkg in sorted(src_pkgs):
        name = _slug(pkg)
        pkg_docs = [d.path for d in docs if pkg in d.path or d.path.startswith("docs/")]
        pkg_tests = [
            t.test_path
            for t in tests
            if any(c.startswith(f"src/{pkg}/") for c in t.source_candidates)
            or t.test_path.startswith("tests/")
        ]
        proposals[name] = ModuleProposal(
            name=name,
            title=pkg,
            role="coding",
            summary=f"Package src/{pkg}",
            paths=(f"src/{pkg}/**",),
            docs=tuple(sorted(set(pkg_docs))[:40]),
            tests=tuple(sorted(set(pkg_tests))[:40]),
            entry=tuple(
                ep for ep in entry_points if f"/{pkg}/" in f"/{ep}" or ep.endswith(f"/{pkg}")
            ),
            scopes=(name,),
        )

    # Top-level areas with enough files
    area_counts: Counter[str] = Counter(f.area for f in files if f.area != ".")
    code_areas = {f.area for f in files if f.language in _CODE_LANGUAGES and not f.excluded}
    for area, count in sorted(area_counts.items()):
        if area in {"src", "tests", "docs", "ui", "node_modules"}:
            continue
        # A folder that holds code counts whatever its size; other folders need a few files.
        if count < 3 and area not in code_areas:
            continue
        name = _slug(area)
        if name in proposals:
            continue
        proposals[name] = ModuleProposal(
            name=name,
            title=area,
            role="coding",
            summary=f"Top-level area `{area}/`",
            paths=(f"{area}/**",),
            docs=tuple(d.path for d in docs if d.path.startswith(f"{area}/")),
            tests=tuple(t.test_path for t in tests if t.test_path.startswith(f"{area}/")),
            scopes=(name,),
        )

    # Always surface docs + tests as modules when present
    if any(f.path.startswith("docs/") for f in files) and "docs" not in proposals:
        proposals["docs"] = ModuleProposal(
            name="docs",
            title="Documentation",
            role="coding",
            summary="Project documentation under docs/",
            paths=("docs/**",),
            docs=tuple(d.path for d in docs if d.path.startswith("docs/")),
            scopes=("docs",),
        )
    if any(f.path.startswith("tests/") for f in files) and "tests" not in proposals:
        proposals["tests"] = ModuleProposal(
            name="tests",
            title="Tests",
            role="qa",
            summary="Test suite under tests/",
            paths=("tests/**",),
            tests=tuple(t.test_path for t in tests),
            scopes=("tests",),
        )
    if any(f.path.startswith("ui/") for f in files) and "ui" not in proposals:
        proposals["ui"] = ModuleProposal(
            name="ui",
            title="Dashboard UI",
            role="coding",
            summary="Frontend under ui/",
            paths=("ui/**",),
            scopes=("ui",),
        )

    # If nothing found, one root module from primary manifest
    if not proposals and manifests:
        kind = manifests[0].kind
        proposals["root"] = ModuleProposal(
            name="root",
            title="root",
            role="coding",
            summary=f"Repository root ({kind})",
            paths=("**",),
            entry=tuple(entry_points),
            scopes=("root",),
        )

    return [proposals[k] for k in sorted(proposals)]


def _slug(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", name.strip()).strip("_").lower()
    return cleaned or "module"


def _read_text(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            return handle.read(_MAX_READ_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _toml_key(name: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_-]+", name):
        return name
    return json.dumps(name)


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_array(values: Iterable[str]) -> str:
    items = ", ".join(_toml_str(v) for v in values)
    return f"[{items}]"

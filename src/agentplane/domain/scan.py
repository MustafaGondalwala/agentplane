"""Repository scan models and constants (lane D / SC-*).

Pure data only: no I/O. Used by ``services.scan`` and later by chunking (D2).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Final

__all__ = [
    "DEFAULT_EXCLUDE_DIR_NAMES",
    "LANGUAGE_BY_SUFFIX",
    "DocEntry",
    "FileRecord",
    "ManifestInfo",
    "ModuleProposal",
    "ScanError",
    "ScanResult",
    "SymbolRecord",
    "TestMapping",
    "is_excluded_path",
    "language_for_path",
]


class ScanError(ValueError):
    """Raised when a repository cannot be scanned (for example missing git)."""


# Directory name segments that mark generated, vendored, or cache trees (SC-6).
DEFAULT_EXCLUDE_DIR_NAMES: Final[frozenset[str]] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "dist",
        "build",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".eggs",
        "vendor",
        "vendored",
        "third_party",
        "third-party",
        ".next",
        ".nuxt",
        "coverage",
        "htmlcov",
        ".agentplane",  # scan outputs and plane state; never re-index as source
    }
)

LANGUAGE_BY_SUFFIX: Final[Mapping[str, str]] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".swift": "swift",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".md": "markdown",
    ".mdx": "markdown",
    ".rst": "rst",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".sql": "sql",
    ".dockerfile": "dockerfile",
}


def is_excluded_path(rel_path: str, *, extra_dir_names: frozenset[str] | None = None) -> bool:
    """Return True when any path segment matches a default or extra exclude name."""
    names = (
        DEFAULT_EXCLUDE_DIR_NAMES
        if extra_dir_names is None
        else (DEFAULT_EXCLUDE_DIR_NAMES | extra_dir_names)
    )
    parts = rel_path.replace("\\", "/").split("/")
    for part in parts:
        if part in names:
            return True
        if part.endswith(".egg-info"):
            return True
    return False


def language_for_path(rel_path: str) -> str:
    """Map a relative path to a language id, or ``other``."""
    name = rel_path.replace("\\", "/").rsplit("/", 1)[-1]
    lower = name.lower()
    if lower == "dockerfile" or lower.startswith("dockerfile."):
        return "dockerfile"
    if "." not in name:
        return "other"
    suffix = "." + name.rsplit(".", 1)[-1].lower()
    return LANGUAGE_BY_SUFFIX.get(suffix, "other")


@dataclass(frozen=True, slots=True)
class FileRecord:
    """One tracked file in the inventory (SC-1)."""

    path: str
    size: int
    language: str
    lines: int
    area: str
    excluded: bool = False


@dataclass(frozen=True, slots=True)
class SymbolRecord:
    """A Python class or function found via ``ast`` (ADR-0006 chunk seed)."""

    path: str
    name: str
    kind: str  # class | function | method | argparse_command
    start_line: int
    end_line: int
    signature: str
    docstring: str
    parent: str = ""


@dataclass(frozen=True, slots=True)
class DocEntry:
    """A documentation file with title and outbound links."""

    path: str
    title: str
    kind: str
    links: tuple[str, ...] = ()
    broken_links: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TestMapping:
    """Heuristic mapping from a test file to likely source paths."""

    test_path: str
    source_candidates: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ManifestInfo:
    """A package / project manifest discovered in the tree."""

    path: str
    kind: str
    name: str


@dataclass(frozen=True, slots=True)
class ModuleProposal:
    """One proposed ``[modules.<name>]`` table (ap-architect schema)."""

    name: str
    title: str
    role: str = "coding"
    lead: str = ""
    summary: str = ""
    paths: tuple[str, ...] = ()
    docs: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    entry: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()


@dataclass(slots=True)
class ScanResult:
    """Full deterministic scan payload (serialised to ``scan.json``)."""

    root: str
    files: list[FileRecord] = field(default_factory=list)
    languages: dict[str, dict[str, int]] = field(default_factory=dict)
    manifests: list[ManifestInfo] = field(default_factory=list)
    modules: list[ModuleProposal] = field(default_factory=list)
    symbols: list[SymbolRecord] = field(default_factory=list)
    docs: list[DocEntry] = field(default_factory=list)
    tests: list[TestMapping] = field(default_factory=list)
    exclude_dir_names: list[str] = field(default_factory=list)
    entry_points: list[str] = field(default_factory=list)
    agent_docs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_json_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable dict with stable key order helpers."""
        return {
            "agent_docs": list(self.agent_docs),
            "docs": [asdict(d) for d in self.docs],
            "entry_points": list(self.entry_points),
            "exclude_dir_names": list(self.exclude_dir_names),
            "files": [asdict(f) for f in self.files],
            "languages": {
                lang: dict(sorted(stats.items())) for lang, stats in sorted(self.languages.items())
            },
            "manifests": [asdict(m) for m in self.manifests],
            "modules": [asdict(m) for m in self.modules],
            "root": self.root,
            "symbols": [asdict(s) for s in self.symbols],
            "tests": [asdict(t) for t in self.tests],
            "warnings": list(self.warnings),
        }

"""Enforces K3: ``domain`` is pure and depends on nothing outside itself.

The check is an AST scan of ``src/agentplane/domain``. It fails on any import of
another agentplane layer and on any import of a module that performs I/O.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import agentplane

DOMAIN_DIR = Path(agentplane.__file__).parent / "domain"
OTHER_LAYERS = ("storage", "services", "api", "mcp", "cli", "scheduler", "runtimes", "web")
IO_MODULES = ("sqlite3", "subprocess", "socket", "http", "urllib", "shutil", "pathlib", "os")


def _imported_modules(path: Path) -> list[str]:
    """Absolute names of everything ``path`` imports, with relative imports resolved."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                base = node.module or ""
            elif node.level == 1:
                # ``from .x import y`` inside agentplane.domain stays inside domain.
                base = "agentplane.domain" + (f".{node.module}" if node.module else "")
            else:
                # ``from ..x import y`` leaves domain: resolve against the top package.
                base = "agentplane" + (f".{node.module}" if node.module else "")
            if node.level >= 2 and node.module is None:
                names.extend(f"{base}.{alias.name}" for alias in node.names)
            else:
                names.append(base)
    return names


DOMAIN_FILES = sorted(DOMAIN_DIR.glob("*.py"))


def test_domain_package_exists() -> None:
    assert DOMAIN_FILES, "src/agentplane/domain has no modules"


@pytest.mark.parametrize("path", DOMAIN_FILES, ids=lambda p: p.name)
def test_domain_does_not_import_other_layers(path: Path) -> None:
    for mod in _imported_modules(path):
        for layer in OTHER_LAYERS:
            assert not mod.startswith(f"agentplane.{layer}"), f"{path.name} imports {mod}"


@pytest.mark.parametrize("path", DOMAIN_FILES, ids=lambda p: p.name)
def test_domain_does_no_io(path: Path) -> None:
    for mod in _imported_modules(path):
        root = mod.split(".")[0]
        assert root not in IO_MODULES, f"{path.name} imports I/O module {mod}"

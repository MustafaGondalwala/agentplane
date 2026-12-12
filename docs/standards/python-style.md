# Python style standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K1, K2, K3, K7

## 1. Runtime and typing
- **Python >= 3.11** (K1). Use `from __future__ import annotations` at the top of every module.
- **Standard library only** in `src/agentplane` (K2). `pyproject.toml` `[project].dependencies` stays empty.
- **Strict typing** (K7): `mypy --strict` passes on `src/agentplane`. Every public function, method, class attribute, and module constant has explicit type annotations.
- **Typed exceptions** (`docs/standards/errors-and-logging.md`): raise domain or API exception types rather than generic `Exception` or bare `ValueError` for protocol errors.

## 2. Layering and imports
- Follow the inward dependency rule in [../architecture.md](../architecture.md) §3 (`domain` ← `storage` ← `services` ← `api`/`mcp`/`cli`/`scheduler`/`runtimes`).
- **No SQL in `services/`**: all SQL queries live in `src/agentplane/storage/repositories/`.
- **Ports over direct interface imports**: `services/` never imports `runtimes/`, `cli/`, `api/`, or `mcp/`; external capabilities enter via `src/agentplane/services/ports.py`.
- Enforced by `tests/test_layers.py` AST import tests.

## 3. Formatting, linting, and idioms
- **Ruff** (`line-length = 100`, `target-version = "py311"`): lint rules `B`, `BLE`, `E`, `F`, `I`, `N`, `RUF`, `S`, `SIM`, `T20`, `UP`, `W` (see `pyproject.toml`).
- **No `print()`** in library or CLI code (`T20` enforced). Write user-facing CLI output to `sys.stdout.write` / `sys.stderr.write` and diagnostics to `logging`.
- **No silent `except`** (`BLE001` and `S110` with `check-typed-exception = true`). Catch specific exceptions and log or re-raise.
- **Parameterized SQL only** (`S608`): never interpolate strings into SQL.
- **Docstrings** on every public module, class, function, and method (K7).
- **No dead code or bare `TODO`**: every `TODO` must reference an issue or ticket id (K7).

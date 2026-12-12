# Testing standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K3, K7

The authoritative test strategy is [../testing.md](../testing.md) (owned by `ap-qa`).

## Summary of binding gates
- **Coverage:** `>= 85%` branch coverage on `src/agentplane` (`pyproject.toml` `[tool.coverage.report]`). The only exclusion is `src/agentplane/web/*` (prebuilt static UI, tracked in issue #17).
- **Architecture:** `tests/test_layers.py` is an AST test that keeps `domain` free of other layers and of I/O ([../architecture.md](../architecture.md) §3).
- **Contract snapshots:** `tests/fixtures/contract/api_v1.json` and `tests/fixtures/contract/mcp_tools.json` guard REST `/v1` and `plane_*` MCP schemas.
- **Parity:** CLI direct-SQLite fallback and daemon HTTP paths must return identical results for the same scenario.
- **Lint & typecheck:** `uv run ruff check src tests`, `uv run ruff format --check src tests`, and `uv run mypy src` must pass before review.

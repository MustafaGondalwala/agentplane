# Errors and logging standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K7, [ADR-0003](../adr/0003-project-resolution.md), [API design](../design/api.md)

## 1. Error hierarchy
- Errors are **typed exceptions**, never raw error dicts or silent `None` returns on invalid state transitions.
- Interface-facing errors inherit from `agentplane.api.errors.ApiError`, each with:
  - `code`: stable machine-readable string (`docs/design/api.md` §3).
  - `http_status`: HTTP status code (`400`, `401`, `403`, `404`, `409`, `422`, `500`).
  - `cli_exit`: process exit code (`65` for `project_mismatch`, `66` for `project_required`, `1` default).
  - `details`: JSON-serializable context dict (never secrets).
- Domain/service exceptions (`KeyError`, `ValueError`, `PermissionError`) are translated at the interface boundary (`api/routes.py`, `cli/`, `mcp/`) into the corresponding `ApiError` and uniform error envelope.

## 2. Logging
- Use `logging.getLogger(__name__)` in every module. Never use `print()`.
- **Output streams:**
  - `agentplane mcp` (stdio shim): `stdout` is exclusively JSON-RPC 2.0 frames; all logs go to `stderr` ([../design/mcp.md](../design/mcp.md) §1).
  - CLI commands: structured output (`--json`) or human banners go to `stdout`; warnings and errors go to `stderr`.
- **Never log secrets or PII:** bearer tokens, pair codes, session ids, CSRF tokens, and personal home paths must never appear in logs or `500` error responses.
- **Unexpected errors (`500 internal`):** log the exception with `log.exception(...)` and return a generic `internal` error envelope without stack traces or internal paths.

# API design standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K4, K5, K14

The full REST `/v1` and SSE specification is in [../design/api.md](../design/api.md).

## Core rules
- **Project-scoped routes:** every resource except `/v1/projects`, `/v1/health`, and `/v1/auth/pair` lives under `/v1/projects/{project}/…` (K5, K14).
- **Action endpoints over generic PATCH:** state transitions use `POST …/{id}/actions/<verb>` so each transition has one validation rule and emits one bus event.
- **Uniform error envelope:** every error returns `{ "error": { "code", "message", "details" }, "project": { "id", "name", "source" } | null }`.
- **Event stream:** `GET /v1/projects/{p}/events?since_seq=<n>` streams SSE frames with `id: <seq>`, `event: <kind>`, and emits `event: gap` when `first_seq > since_seq + 1`.
- **Pagination:** list endpoints accept `limit` (default 50, max 200) and `after` cursor, returning `next: <cursor> | null`.
- **Versioning:** additive changes are permitted in `/v1`; removing/renaming fields or changing status vocabularies requires `/v2` and a snapshot update in `tests/fixtures/contract/api_v1.json`.

# Releasing standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K1, K2, K6, [Frontend ADR](../adr/frontend-stack.md)

## 1. Package and UI build
- Build backend: `hatchling` (`pyproject.toml`), `src/` layout, `agentplane` console script.
- Runtime dependencies: empty (`dependencies = []`, K2).
- **Frontend bundle (K6):** UI source lives in `ui/` (Preact + TypeScript + Vite). `pnpm build` writes static files to `src/agentplane/web/`, and they are packaged inside the wheel.
- `src/agentplane/web/` is **committed**, so a wheel build, a release and an install straight from the git URL all have the dashboard without Node. Never edit it by hand.
- **A PR that changes the UI build** runs `pnpm install --frozen-lockfile && pnpm build` in `ui/` and commits the result, added and deleted files included. The `check` job builds again on Linux and fails on any difference.
- **Build from a clean clone**, never from a working checkout. The sdist takes only the paths listed in `pyproject.toml`, but an untracked file inside one of those directories would still be packaged.

## 2. Release verification
- CI (the `check` job) builds `ui/`, fails if the result differs from the committed bundle, builds the wheel, and verifies `src/agentplane/web/index.html` and static assets are present in the `.whl` archive.
- `uv run ruff check src tests`, `uv run mypy src`, and `uv run pytest` (>= 85% coverage) must pass on the release commit.
- **v0.1 platform target:** macOS only (Linux and Windows support deferred to v0.2).

## 3. Changelog
- Pull requests add a note under [`changes/`](../../changes/README.md) and leave `CHANGELOG.md` alone.
- Before tagging, run `python3 .github/scripts/changes.py build` and commit the result. It moves every note into the Unreleased section and deletes the note files.

# Releasing standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K1, K2, K6, [Frontend ADR](../adr/frontend-stack.md)

## 1. Package and UI build
- Build backend: `hatchling` (`pyproject.toml`), `src/` layout, `agentplane` console script.
- Runtime dependencies: empty (`dependencies = []`, K2).
- **Frontend bundle (K6):** UI source lives in `ui/` (Preact + TypeScript + Vite). During wheel and release builds, `ui/` is built into `src/agentplane/web/` and packaged as static files inside the wheel.
- `src/agentplane/web/` is **gitignored** and never committed to git; end users never need Node.js at runtime.

- **Build order:** run `pnpm build` in `ui/` before `uv build`. The build does not run it: without the bundle `uv build` still succeeds, and the wheel has no dashboard. The same is true of an install straight from the git URL.
- **Build from a clean clone**, never from a working checkout. The sdist takes only the paths listed in `pyproject.toml`, but an untracked file inside one of those directories would still be packaged.

## 2. Release verification
- CI (`ui build, test, and wheel content`) builds `ui/`, builds the wheel, and verifies `src/agentplane/web/index.html` and static assets are present in the `.whl` archive.
- `uv run ruff check src tests`, `uv run mypy src`, and `uv run pytest` (>= 85% coverage) must pass on the release commit.
- **v0.1 platform target:** macOS only (Linux and Windows support deferred to v0.2).

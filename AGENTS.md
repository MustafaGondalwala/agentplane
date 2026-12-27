# Rules for agents in this repository

1. Work in your own git worktree and branch. Never merge (except the master, as rule 2 allows), never force-push, never commit to `main`.
2. The human decides Gate 1 and Gate 2. One exception: where the human has set the project's master permission to approve, the master may decide both gates of small work that passes every check in code, and where it is set to approve and merge, it may merge that work. Big work and the master's own work stay with the human. No code before Gate 1.
3. Answer every ask at once, with the answer or `working` and an ETA.
4. Python standard library only at runtime. Dependencies point inward: `domain`, then `storage`, then `services`, then the interfaces.
5. Every behaviour change ships with tests. Before review: `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run mypy`, and `uv run pytest` on the test files of what you changed. Never run the full test suite on this machine: the GitHub check on your pull request is the full run (coverage 85% or more), so cite it in your hand-in or verdict. The merge check still runs everything.
6. Open every pull request as a draft. Commits follow Conventional Commits.
7. This repository is public. Never commit secrets, personal paths or another project's data.
8. Do not edit `CHANGELOG.md`. Each pull request adds `changes/<name>.md`; see `changes/README.md`.

Module owners, entry points and test commands are in `.agentplane/modules.toml`. More: `docs/architecture.md`, `docs/standards/`.

<!-- agentplane:start -->
## agentplane

Register with `agentplane agent register`, then keep `agentplane listen` running. Acknowledge every ask first with a status and an ETA. Context for this checkout comes from the session-start hook and from `agentplane sync`.
<!-- agentplane:end -->

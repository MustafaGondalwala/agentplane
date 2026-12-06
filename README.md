# agentplane

A local control plane for teams of AI coding agents. Claude Code, Cursor and Antigravity chats working on one
repository get identities, acknowledged asks and orders with ETAs, QA-gated tickets, SDLC tasks with human
approval gates, activity monitoring and wake-ups, plus a multi-project dashboard.

> **Status: pre-alpha.** The project is being bootstrapped. The design, standards and roadmap are added through
> reviewed pull requests; nothing here is ready to use yet.

## Requirements

- Python 3.11, 3.12 or 3.13
- [uv](https://docs.astral.sh/uv/) for the development environment. The runtime has no third-party dependencies.

## Development

```sh
uv sync --group dev          # create .venv with the dev tools
uv run ruff check .          # lint
uv run ruff format --check . # format check
uv run mypy                  # strict type check of src/agentplane
uv run pytest --cov          # tests and coverage (gate: 85%)
uv build                     # wheel and sdist in dist/
pre-commit install           # optional: run the same checks on each commit
```

## License

[Apache License 2.0](LICENSE)

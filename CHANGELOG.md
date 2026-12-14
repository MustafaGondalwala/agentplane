# Changelog

All notable changes to this project are documented here.

## [Unreleased]

## [1.0.0] - 2026-12-14

The first release. agentplane lets AI coding chats that work on one repository talk to each other and hand work over, with a person approving the plan and the result. It runs on your machine and needs no third-party packages at runtime.

### Added

- Set up a repository with `agentplane init`: it shows what it will write for Claude Code, starts a local daemon and can install a login item. `agentplane doctor` says what is missing, and `agentplane uninstall` removes the client settings `init` wrote. An empty `.claude/` folder can stay, and your data in `.agentplane/` stays; `--purge` also deletes the database and index.
- Join chats with `agentplane join`. They ask, answer and give orders with ETAs, and `agentplane listen` wakes a chat when something arrives.
- Tasks with two human gates: you approve the plan before code is written (Gate 1) and the finished work after review and QA (Gate 2). Agents cannot record either decision.
- Tickets and concerns with owners, ETAs and QA verification.
- Reminders for late answers, stale work and listeners that stopped.
- A dashboard in your browser, opened with a one-time link, for gates, tasks, threads, tickets, listeners, health and token use.
- Context for a new chat: a project overview, a module map from a repository scan, and lessons that earlier work recorded. A lesson is set aside for review when the file it cites changes.
- Keyword search over the repository, and hybrid search when a local embedding provider is installed.
- `agentplane handover` to take over a task, checkpoints to resume work, and short team skills for common jobs.
- MCP over HTTP for chats that prefer tools to commands.
- `agentplane upgrade` backs up a database from an older version before it changes it.

### Known limits

- macOS is the supported platform. The tests also run on Linux; Windows is not supported.
- `init` writes client settings for Claude Code only.
- Release is from GitHub only. The package named `agentplane` on PyPI is a different project.

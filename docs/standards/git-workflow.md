# Git workflow standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K8, K11, K12, K15, K16

## 1. Worktrees and branches
- Work only in `<repo>/.worktrees/<agent-id>` (K11). Keep the shared repo root on `main`.
- Branch from `origin/main` (`feat/…`, `fix/…`, `docs/…`, `chore/…`). Never force-push `main` or merge directly to `main`.

## 2. Commits and PRs
- Use **Conventional Commits** (`feat(scope): …`, `fix(scope): …`, `docs(scope): …`, `chore(scope): …`) (K8).
- End every commit message with your own session's `Co-Authored-By:` line (K12).
- Open every PR as a **draft** (`gh pr create --draft`) with a description and test summary (K8, K15). Push all commits before requesting review.

- A PR that changes the UI build (`ui/`) rebuilds and commits `src/agentplane/web/` ([releasing](releasing.md) §1).

## 3. Review and merge gate
- **Architect review:** structural/ADR PRs receive `REVIEW PASS on <full-sha> (FULL DIFF: <files>)`.
- **QA gate:** `ap-qa` verifies the full diff and CI checks, posts `QA PASS on <full-sha> … FULL DIFF covered: <files>`, and runs `gh pr ready <n>` (K15, K16).
- **Master merge:** only the master merges (via `.agentplane/merge_pr.sh <n>`), using a merge commit after QA PASS and green CI (K16).
- **Stacked PRs:** when a base PR merges, retarget the stacked PR to `main` (`gh pr edit <n> --base main`) and rebase if needed before final QA PASS.

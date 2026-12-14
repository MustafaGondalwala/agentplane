# Git workflow standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K8, K11, K12 (amended by ADR-0010), K15, K16; ADR-0010

## 1. Worktrees and branches
- Work only in `<repo>/.worktrees/<agent-id>` (K11). Keep the shared repo root on `main`.
- Branch from `origin/main` (`feat/…`, `fix/…`, `docs/…`, `chore/…`). Never force-push `main` or merge directly to `main`.

## 2. Commits and PRs
- Use **Conventional Commits** (`feat(scope): …`, `fix(scope): …`, `docs(scope): …`, `chore(scope): …`) (K8).
- Do not put an agent id, a model name, an AI `Co-Authored-By:` trailer or a Generated-with line in a PR title, PR body, branch name or commit message (ADR-0010). The `pr-text` CI check enforces it. Product words such as the Claude Code integration are allowed.
- Open every PR as a **draft** (`gh pr create --draft`) with a description and test summary (K8, K15). Push all commits before requesting review.

- A PR that changes the UI build (`ui/`) rebuilds and commits `src/agentplane/web/` ([releasing](releasing.md) §1).

## 3. Review and merge gate
- **Architect review:** structural/ADR PRs receive `REVIEW PASS on <full-sha> (FULL DIFF: <files>)`.
- **QA gate:** `ap-qa` verifies the full diff and CI checks, posts `QA PASS on <full-sha> … FULL DIFF covered: <files>`, and runs `gh pr ready <n>` (K15, K16).
- **Master merge:** only the master merges (via `.agentplane/merge_pr.sh <n>`), using a merge commit after QA PASS and green CI (K16).
- **Stacked PRs:** when a base PR merges, retarget the stacked PR to `main` (`gh pr edit <n> --base main`) and rebase if needed before final QA PASS.

## 4. Cleaning up worktrees and branches

A worktree or branch is removed only after its work is merged and its owner confirms.

1. Run the report from the main checkout: `python3 .github/scripts/worktree_report.py --base origin/main`. It deletes nothing. It lists what is removable (merged, clean, every commit on a remote) and what to keep, with the reason.
2. Send the list to the master. Each owner confirms their own items.
3. The owner removes its worktree by hand: `git worktree remove <path>`, then `git branch -d <branch>` for a merged branch.

Never remove a worktree with uncommitted changes or unpushed commits, and never force a removal. A branch that is not merged stays until its pull request is merged or closed.

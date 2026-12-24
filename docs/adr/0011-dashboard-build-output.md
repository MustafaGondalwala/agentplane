# ADR-0011: Built dashboard files stay out of pull requests

## Status

Accepted by the human on 2026-12-24 (task_121a13062c, plan v1 with option B).

## Context

`src/agentplane/web` is build output from `ui/`. It is committed so that a git install has the dashboard without Node. Each dashboard pull request carried its own copy of the built files. Vite gives the bundle a hashed name, so after one merge the next pull request clashed with it. Each clash cost about 20 minutes to rebuild, test and review again (PR 303, PR 307 twice, PR 309).

## Decision

Option B. A pull request does not change `src/agentplane/web`.

- CI refuses a pull request whose diff touches `src/agentplane/web`. The check is inline in `.github/workflows/ci.yml`.
- After a merge, `.agentplane/merge_pr.sh` builds the dashboard on the new `main` in a scratch worktree. If the output differs, it opens one draft pull request, `chore: rebuild dashboard`, on a branch named `chore/rebuild-dashboard-<sha7>`. It never commits to `main`. It closes any older open rebuild pull request.
- A rebuild branch must equal a fresh build of `ui/`. CI checks this.
- CI still runs `pnpm build`, and the wheel check still needs `agentplane/web/index.html` and `agentplane/web/assets/`.

## Risks

- Between a merge and its rebuild pull request, `main` has the old built dashboard. A git install shows the old dashboard for that time.
- The rebuild pull request is generated, not written by a person. It still needs the normal checks; whether it needs a QA review is the human's call.
- Two merges in a row make two rebuild pull requests. The older one is closed. This needs `gh`.
- If the rebuild push fails, `main` stays stale until someone runs the rebuild again. `merge_pr.sh` reports the failure.

## Undo

Put back the committed-files check in `ci.yml` (`git status --porcelain -- src/agentplane/web` after `pnpm build`). Stop the rebuild step in `merge_pr.sh`. The built files on `main` stay as they are.

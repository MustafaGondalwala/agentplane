# ADR-0011: Built dashboard files stay out of pull requests

## Status

Accepted by the human on 2026-12-24 (task_121a13062c, plan v1 with option B).

## Context

`src/agentplane/web` is build output from `ui/`. It is committed so that a git install has the dashboard without Node. Each dashboard pull request carried its own copy of the built files. Vite gives the bundle a hashed name, so after one merge the next pull request clashed with it. Each clash cost about 20 minutes to rebuild, test and review again (PR 303, PR 307 twice, PR 309).

## Decision

Option B. A pull request does not change `src/agentplane/web`.

- CI refuses a pull request whose diff, from its fork point, touches `src/agentplane/web`. The check is inline in `.github/workflows/ci.yml`. A rebuild on main does not count against older branches.
- After a merge, `.agentplane/merge_pr.sh` builds the dashboard on the new `main` in a scratch worktree. If the output differs, it opens one draft pull request, `chore: rebuild dashboard`, on a branch named `chore/rebuild-dashboard-<sha7>`. It never commits to `main`. It closes any older open rebuild pull request.
- A rebuild branch must equal a fresh build of `ui/`. CI checks this.
- CI still runs `pnpm build`, and the wheel check still needs `agentplane/web/index.html` and `agentplane/web/assets/`.

## Merging a rebuild

A rebuild pull request has no task and no QA comment. CI proves that it equals a fresh build, and `run_gates.sh` checks the same. `merge_pr.sh` accepts it when CI is green and the gates pass, marks it ready, and merges it. ap-master runs `merge_pr.sh` on it, as on any pull request. Only the rebuild branch name takes this path.

## Switch-over

Open dashboard pull requests (304, 307, 309, 310) carry built files, so the new check refuses them. Each worker, in the order ap-master merges them, runs this once on their branch and pushes:

    git fetch origin
    git checkout origin/main -- src/agentplane/web
    git commit -m "chore: take dashboard files from main"
    git push

The pull request then changes only its own source. The rebuild after each merge brings the dashboard up to date.

## Risks

- Between a merge and its rebuild pull request, `main` has the old built dashboard. A git install shows the old dashboard for that time.
- The rebuild pull request is generated, not written by a person. It still needs the normal checks; whether it needs a QA review is the human's call.
- Two merges in a row make two rebuild pull requests. The older one is closed. This needs `gh`.
- If the rebuild push fails, `main` stays stale until someone runs the rebuild again. `merge_pr.sh` reports the failure.

## Undo

Put back the committed-files check in `ci.yml` (`git status --porcelain -- src/agentplane/web` after `pnpm build`). Stop the rebuild step in `merge_pr.sh`. The built files on `main` stay as they are.

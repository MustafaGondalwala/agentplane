# Change note: task_92eb7a9ed3

PR text is checked in CI: a pull request title, body, branch name and commit messages must not name an agent or a model, or carry an AI co-author trailer or a Generated-with line (ADR-0010).

- New workflow `.github/workflows/pr-text.yml` (job `pr-text`), its own concurrency group; the main CI workflow is unchanged.
- `.github/scripts/check_pr_text.py`: standard library only; PR text reaches it through environment variables.
- ADR-0010 and the git-workflow standard record the rule; ADR-0001 K12 is amended.

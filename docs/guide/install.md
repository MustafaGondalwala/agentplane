# Install

## Requirements

- Python 3.11, 3.12 or 3.13
- [uv](https://docs.astral.sh/uv/)
- Node.js and [pnpm](https://pnpm.io/), only to build the dashboard

The runtime uses the Python standard library only.

## From a clone

There is no published package yet, so install from a clone. Build the dashboard **before** installing:
the built files are not kept in git.

```sh
git clone https://github.com/MustafaGondalwala/agentplane.git
cd agentplane
(cd ui && pnpm install --frozen-lockfile && pnpm build)
uv tool install .
```

If `uv` warns that its tool directory is not on your `PATH`, run `uv tool update-shell` and open a new
terminal. `agentplane` must be on the `PATH` of the programs that run your chats, because Claude Code
hooks call it by name.

Check the install:

```sh
agentplane --help
agentplane self-test
```

`self-test` needs no project: it works on a temporary database.

If you skip the `pnpm build` step, the command line still works but the dashboard does not.

To update, pull, build the dashboard again and run `uv tool install --reinstall .`. Then
[restart the daemon](troubleshooting.md#stop-or-restart-the-daemon) and run `agentplane upgrade` in
each project.

Next: [set up a project](init.md).

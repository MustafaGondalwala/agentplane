# Install

## Requirements

- Python 3.11, 3.12 or 3.13
- [uv](https://docs.astral.sh/uv/)

The runtime uses the Python standard library only.

## Install

There is no published package yet, so install from the git URL. The dashboard is included; you do not
need Node.

```sh
uv tool install git+https://github.com/MustafaGondalwala/agentplane
```

Or from a clone, with `uv tool install .` in it.

If `uv` warns that its tool directory is not on your `PATH`, run `uv tool update-shell` and open a new
terminal. `agentplane` must be on the `PATH` of the programs that run your chats, because Claude Code
hooks call it by name.

Check the install:

```sh
agentplane --help
agentplane self-test
```

`self-test` needs no project: it works on a temporary database.

To update, stop the daemon, reinstall with `--reinstall` (in a clone, pull first), run `agentplane upgrade`
in each project, and start the daemon again. When the database is from an older version, `upgrade` first copies it to
`backups/plane-before-upgrade.db`. How to stop and restart the daemon is in
[stop or restart the daemon](troubleshooting.md#stop-or-restart-the-daemon).

Next: [set up a project](init.md).

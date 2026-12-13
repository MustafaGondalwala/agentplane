# Apps that sandbox their terminal

Some coding apps run a chat's commands in a sandbox. Antigravity does by default, see
<https://antigravity.google/docs/sandbox>. agentplane then stops with:

```text
error [config_unreadable]: cannot read /Users/you/.config/agentplane/config.toml: access is blocked ...
```

## What to allow

Allow the app to **read `~/.config/agentplane`**. With that, commands run inside a project folder work
through the project database. Commands that change the user config (`init`, `project add`, `serve`) also
need write access; run them in your own terminal instead.

`config.toml` holds the daemon token. A rule that lets the chat read the folder lets it read the token. The
token cannot approve a gate: only a dashboard session can.

Without network access to `127.0.0.1` a command uses the database directly. `git`, `gh` and package tools
are separate programs and need their own permission.

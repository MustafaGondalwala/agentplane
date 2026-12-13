kind: fixed
Writes to the user config (projects, daemon token, autostart) no longer lose each other's changes when several commands run at once. A command that waits longer than five seconds for the lock says so and asks you to run it again.
Only the human can allow a remote embedding host, with `agentplane settings set index.allow_remote true` in a terminal. `index --allow-remote` and `allow_remote = true` in the repository config.toml no longer grant it; `--no-allow-remote` and `allow_remote = false` turn it off.

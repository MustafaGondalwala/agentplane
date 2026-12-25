kind: fixed
`init` no longer replaces a login item that starts agentplane with another existing config file when run with `--yes` or answering `y`; it prints which config the item uses and how to change it (`agentplane init --autostart`). A dead login item whose config file no longer exists is replaced.

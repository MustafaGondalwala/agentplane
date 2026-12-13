kind: changed
`agentplane init --yes` now says that it installed a login item, which starts the daemon at every login, and how to remove it with `agentplane uninstall`.
`agentplane doctor` prints the dashboard address of a running daemon and the steps a person takes for a new dashboard link; no login link is printed. A start that finds the daemon already running prints the same address.

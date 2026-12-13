kind: added
A master or the human can now reassign a task's assignee, reviewer or tester (`agentplane task reassign --id ID --qa NAME`), and cancel, block or unblock a task (`task cancel`, `task block`, `task unblock`), in the CLI, through the daemon and without it. A worker is refused, and the board names the tester the master set.

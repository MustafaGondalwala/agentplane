kind: added
A master can finish an agent whose work is done with `agentplane agent finish --id <agent>`, and undo it with `agent reopen`. It is refused, with the reason, while anything is left with the agent. A finished agent raises no warnings, comes back when it runs a command, and is removed after 7 days.

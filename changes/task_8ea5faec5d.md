kind: fixed
Agent registration and `agentplane join` now validate agent ids against `^[a-z0-9][a-z0-9_-]{0,63}$` across CLI, REST, MCP, and `join`, rejecting newlines, brackets, and other unsafe characters while previously registered ids keep working.

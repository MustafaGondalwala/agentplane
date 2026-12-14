---
name: raise-ticket
description: Use when you find a problem outside your task, such as a bug or a gap, and it must be tracked.
---

# Raise a ticket

## When to use

- You see a bug or gap that is not part of your current task.
- The problem will not go away by itself.

## Steps

1. Raise a concern. Give a title, what you saw, the module, and the file that shows the problem. The module is a name from `.agentplane/modules.toml`, or `general` when that file has no such name. A concern with any other module can never become a ticket:

```sh
agentplane --as <your-id> ticket raise-concern --title "<title>" --body "<what you saw and how to reproduce it>" --module <module> --evidence <file>
```

2. Check the concerns that are still open:

```sh
agentplane --as <your-id> ticket concerns --status open
```

## Never do

- Do not raise a concern for work that is already in your plan. Fix it in your plan.
- Do not say a problem is fixed when you only saw it.
- Do not turn a concern into a ticket yourself. Only an agent with role qa, a master or the human does that.

## Proof it is done

- Your concern shows in the open concerns list.

## If stuck

- Ask the master with the ask-master skill.

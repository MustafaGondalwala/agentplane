---
name: check-others
description: Use before you touch a file, to see who else is working and what is open.
---

# Check the other agents

## When to use

- Before you change a file that someone else may be editing.
- Before you pick up a new task.

## Steps

1. List the agents and their roles:

```sh
agentplane --as <your-id> agent list
```

2. See all agents: their declared status, and whether each one is listening:

```sh
agentplane --as <your-id> status
```

3. See the open work:

```sh
agentplane --as <your-id> task board
```

4. Look at the paths each open task owns. If one owns your file, ask before you touch it.

## Never do

- Do not edit a file that another open task owns.
- Do not assume nobody is working on a file. Check.

## Proof it is done

- You can name the agents that work on the same files you plan to change.

## If stuck

- Ask the master with the ask-master skill.

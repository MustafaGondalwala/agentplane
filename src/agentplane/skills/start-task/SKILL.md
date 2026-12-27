---
name: start-task
description: Use when the master gives you a task. Read it and send a plan before you write any code.
---

# Start a task

## When to use

- The master gives you a task or an order to start one.
- You have a new task in your inbox.

## Steps

1. Read your inbox:

```sh
agentplane --as <your-id> sync
```

2. Acknowledge the order first. Say you are working and give an ETA in minutes:

```sh
agentplane --as <your-id> reply --thread <thread> --status working --eta <minutes> --body "<plan>"
```

3. Read the task:

```sh
agentplane --as <your-id> task show --id <task>
```

4. Send your plan. Each step names a file, what to change, how, and the check command. List every file after --files, separated by spaces. In `try`, write 1 to 5 checks a user could do, with at least one `wrong` one (wrong, empty or repeated input). A plan that changes only documents may give `"try_skip": "why"` instead. To write the checks, read `agentplane skill show try-it`:

```sh
agentplane --as <your-id> task submit-plan --id <task> --summary "<summary>" --files <file> <file2> --steps-json '["<step>"]' --inputs-json '["<file>"]' --outputs-json '["<file>"]' --test-plan-json '["<check>"]' --risks-json '["<risk, and how to undo it>"]' --parts-json '{"for_you": "<what changes for you>", "notice": "<what you will notice>", "risk_and_undo": "<the risk and how to undo it>", "proof": "<how we prove it>", "not_included": "<what is not included>", "try": [{"do": "<do this>", "expect": "<expect that>", "input": "wrong"}]}'
```

5. Wait for Gate 1. Use listen. Do not write code yet:

```sh
agentplane --as <your-id> listen
```

6. When listen returns, mark your inbox read and follow the next line it prints:

```sh
agentplane --as <your-id> sync --advance
```

Gate 1 is approved only when a next line or task show says so. Until then, write no code.

Inside a quoted value, use no apostrophe. Write the words out instead.

## Never do

- Do not write code before the human approves Gate 1.
- Do not change a file that is not in your plan.
- Do not guess a command. Check it with --help first.
- Do not talk to the master in any way except agentplane commands.

## Proof it is done

- Your plan shows in task show.
- You stopped at Gate 1 and did not write code.

## If stuck

- Ask the master with the ask-master skill. Do not guess.

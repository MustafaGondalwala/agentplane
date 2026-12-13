---
name: ask-master
description: Use when you need an answer from the master, or the master must know your status.
---

# Ask the master

## When to use

- You are unsure what to do next.
- You need a decision the master or the human must make.

## Steps

1. Find the master. The master is the agent with tier master. If nobody has tier master yet, take the agent with role master:

```sh
agentplane --as <your-id> agent list
```

2. Ask one clear question. Say what you tried:

```sh
agentplane --as <your-id> ask --to <master> --question "<question>"
```

3. Wait for the answer:

```sh
agentplane --as <your-id> listen
```

4. When an answer arrives, mark your inbox read and follow its next line:

```sh
agentplane --as <your-id> sync --advance
```

5. Read the thread:

```sh
agentplane --as <your-id> thread show --id <thread>
```

6. When you have the answer, close the thread:

```sh
agentplane --as <your-id> thread close --id <thread>
```

## Never do

- Do not guess when the master can answer.
- Do not send the same question twice.
- Do not stop listening while you wait.

## Proof it is done

- The thread shows the answer.
- The thread is closed.

## If stuck

- No answer after a listen run? Run listen again. Do not keep asking the same question.

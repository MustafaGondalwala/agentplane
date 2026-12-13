# Token use

agentplane can count the tokens each agent used, per model and day. It is **off** until you turn it on:

```sh
agentplane settings set usage.read_transcripts true    # Claude Code; your own terminal, not an agent
agentplane settings set usage.read_antigravity true    # Antigravity; the same
agentplane usage --days 7
```

## What is read

The transcripts Claude Code keeps on this machine, `~/.claude/projects/*/<session>.jsonl` and the files of its
subagents, and only for chats bound to an agent of this project. `agent register` binds a Claude Code chat.
The daemon reads about 1 MiB every 10 seconds, so a first read of a 100 MB transcript takes about 17 minutes.

For Antigravity it is `~/.gemini/antigravity/brain/<conversation>/.system_generated/logs/transcript.jsonl`,
again only for bound chats. Those files hold the chat text too; only the counts below are taken. Antigravity
has no session id variable, so the hook tells an unbound chat, at its start, the `agentplane bind` command.

## What is stored

For each answer: its message id, time, agent, client, model and four counts (input, cache write, cache read,
output). Nothing else: no prompt, answer, tool text, file path or command line. It stays in the project
database on this machine and is deleted after 90 days.

## On the dashboard

The Health page has a Token use section: each agent's counts of the last 7 days, or "not measured" with the
reason, and which readers are on. A count the app does not give reads "unknown".

The Antigravity reader has only been run on made-up files: the shape of its real transcript, and that the id its
hook reports is the name of the transcript folder, are not proven. To check, turn the setting on and see that
one bound chat gets a count.

## Tokens per task

`agentplane usage` also lists the tasks worked on in those days, and the task page of the dashboard shows the
same numbers. They are worked out when you ask, from the stored counts and the task's history:

- Only the assignee is counted. Reviewer, tester and master time is not.
- An answer counts to a task when it was the one task the agent was working on: from assignment or Gate 1 to the
  plan or work being handed in, and again after a failed review or requested changes.
- With two or more tasks open for one agent, the answer counts to none of them. Nothing is split.
- `known: false` means no count can be tied to the task. `partial: true` means some of its time has none.
- A task's numbers cover all the counts still kept, not only the days asked for.

## Limits

- Cursor keeps no token counts, so its agents are not measured. Nothing of Cursor's database is read.
- Antigravity gives no cache write count, so that column is empty for it.
- An agent with no stored count is listed as not measured, with the reason.
- Neither transcript format is a published interface. A line that cannot be read is skipped.
- Turning the setting off stops the reading. Counts already stored are still deleted when they are 90 days old.

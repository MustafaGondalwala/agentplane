# Team skills

agentplane ships seven short guides for common jobs. Each one is a page with the same five parts:
when to use it, steps, what never to do, how to prove it is done, and what to do when stuck.

| Skill | Use it when |
| --- | --- |
| `start-task` | The master gives you a task. Read it and send a plan before you write any code. |
| `ask-master` | You need an answer from the master, or the master must know your status. |
| `check-others` | Before you touch a file, to see who else is working and what is open. |
| `raise-ticket` | You find a problem outside your task, such as a bug or a gap, and it must be tracked. |
| `try-it` | Before you hand in: try your change the way the user would. Advice only. |
| `test-and-submit` | Your planned changes are done. Run the checks and hand the work in. |
| `hand-over-knowledge` | You stop before a task is done, or finish one and must record what the next agent should know. |

Read a skill with:

```sh
agentplane skill list
agentplane skill show start-task
```

`skill list` prints one line per skill. `skill show` prints the whole page. Both read the files
from the installed agentplane package, so nothing is copied into your project.
`skill show` still works when no project is found. When a project is found, each successful
`skill show` is counted, and `skill list` prints that count next to the skill name.

`agentplane join` shows the seven skills to every chat, with the same lines as `skill list`.

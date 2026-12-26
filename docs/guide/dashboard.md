# Dashboard and pairing

The daemon serves the dashboard on `127.0.0.1` only. It is part of the [install](install.md).

## Pair a browser

Your browser gets in with a one-time link, and only a daemon that is starting makes one. To get a link,
run this from a terminal (add `--port` if you do not use 8766):

```sh
agentplane dashboard
```

It restarts the daemon, prints the link, and opens it in the browser. `agentplane serve --detach --restart`
still restarts and prints the link, without opening the browser. The link is written only to that
terminal. The daemon log never holds it. Without a terminal the command stops nothing. The daemon that
the login item starts has no terminal, so use the command above after a login.

The link works **once**, for **10 minutes** after the daemon starts. A browser stays paired for
at most 12 hours, or until the daemon restarts or the token is changed. A session also ends after 2 hours
without a request. To pair again, repeat the steps above: a restart ends every session.

A second tab in the same browser can act too.

## Pages

The menu has five pages: Home, Tasks (with the tab Problems), Agents, Lessons and Messages. Every page starts with one sentence that says what is happening. A project's
own address, `/p/<project>`, opens Home with only that project's rows. The tab title and the Home menu
item show how many things wait for you, the same number Home shows.

**Waits for you** on Home holds only rows where you have something to do: a plan or result to approve, a question to
or from you, and an agent that needs your permission to lead. Everything else is one closed line under it,
**Not for you**, and is not counted: chats that stopped listening, blocked tasks, results that cannot be approved
yet and questions between agents. A master sees to them. While no master can be reached (none is working or
waiting), they move to Waits for you and say what you can do; a result that cannot be approved yet stays in the
closed line, because there is nothing to press. When a chat is gone and leaves unfinished work that nobody can save,
Home says whose work it is, how much, and what you do next. What the master approved and did with lessons in the
last seven days is one closed line, **Master did**, with Send back and Undo inside. On macOS the user's own daemon can
show a notification for a new approval or question; turn that off with
`agentplane settings set notify.desktop off`.

| Page | State today |
|---|---|
| Gate centre (not in the menu, `/p/<project>/gates`) | What is ready for you and what waits for someone else. Gate 1 is decided on the task page, under its plan. Gate 2 lists what blocks it, such as a missing QA pass on a linked pull request |
| Tasks | Board by whose turn (Not started, Your turn, Agents working, Done in the last 14 days, On hold), or a List with filters. Every open task is shown. If old finished tasks are left out, the page says: Old finished tasks are left out. Open tasks are all here. Started work turns amber after 3 days and red after 7 |
| Messages | Read only: the master orders of today, a warning when a message is not answered, and talk between agents folded. You answer only a message that waits for you. A question where the agent got stuck always shows under Waiting for you. On your own expired question you can Close it or Ask again. Your own threads stay on the page even when many other messages are newer. `/talk` still opens it |
| Problems | Tickets, open first, then On hold and Closed; concerns folded below. `/p/<project>/tickets` opens it |
| Agents | Agents grouped as working, waiting, not reachable or gone, with nudge, alert, escalate, quarantine, release and remove; a blocked task of an agent nobody can reach is named as parked, and does not count as work it holds; a warning when two chats use one name; one line to add an agent; token use; and the protected files. The old addresses `/health`, `/listeners` and `/join` open this page |
| Lessons | What waits for you, what the master did this week with Undo, and the kept lessons. The master's lesson work is off until you switch it on |
| Home, Master did | Approvals and merges of the last 7 days. A merge names the reviewer and the tester. Send back on a merge opens a revert pull request, or says that none was opened, or that main could not be checked. If the work is in main but the revert cannot be opened, nothing is recorded and Send back can be pressed again |

A task page starts with the three sentences for you and whose turn it is. Below them: what a changed plan adds and removes (files approved before stay allowed), what was delivered with who reviewed and tested it, the decision with the work size, the pull request (no link form once the task is done or cancelled), the plan in five parts with the text for the agent folded, lessons shown with the plan, earlier plans, earlier owners' work and the decisions.

A task page also lists the task's files and research, previews text and pictures, and takes a new file or link.

Reload the page to be sure you see the latest state.

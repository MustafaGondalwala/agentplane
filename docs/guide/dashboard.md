# Dashboard and pairing

The daemon serves the dashboard on `127.0.0.1` only. It is part of the [install](install.md).

## Pair a browser

Your browser gets in with a one-time link, and only a daemon that is starting makes one. To get a link,
stop the daemon and start it again from a terminal (add `--port` if you do not use 8766):

```sh
kill "$(head -n 1 ~/.config/agentplane/daemon.pid)"
agentplane serve --detach
```

The link is written only to the terminal that runs `serve --detach`, or `serve` in the foreground. The
daemon log never holds it. If `serve --detach` printed no link, it was not run from a terminal: run the
steps above again in one. The daemon that the login item starts has no terminal, so use the steps above
after a login.

Open the link. It works **once**, for **10 minutes** after the daemon starts. A browser stays paired for
at most 12 hours, or until the daemon restarts or the token is changed. A session also ends after 2 hours
without a request. To pair again, repeat the steps above: a restart ends every session.

A second tab in the same browser can act too.

## Pages

| Page | State today |
|---|---|
| Gate centre | What is ready for you and what waits for someone else. Gate 1 is decided on the task page, under its plan. Gate 2 lists what blocks it, such as a missing QA pass on a linked pull request |
| Board | Tasks by state |
| Talk | Threads; ask and close as the human, and reply on threads you are part of |
| Tickets | Live tickets and concerns. Stale flags and task, pull request and knowledge links are not served yet |
| Listeners | Which agents are listening; nudge, alert, escalate, quarantine and release |
| Health | Live project health, and token use per agent: the counts of the last 7 days, or why an agent is not measured |
| Knowledge | Not served yet: the page says so. Entries are in `.agentplane/knowledge/` |
| Search | Placeholder |

Reload the page to be sure you see the latest state.

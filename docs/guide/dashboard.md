# Dashboard and pairing

The daemon serves the dashboard on `127.0.0.1` only. It needs the [built UI](install.md).

## Pair a browser

Your browser gets in with a one-time link. When the daemon runs in the background, the link is in its
log:

```sh
grep 'Open dashboard' ~/.config/agentplane/daemon.log | tail -n 1
```

`agentplane serve` in the foreground prints it instead.

Open the link. It works **once**, for **10 minutes** after the daemon starts. A browser stays paired for
12 hours, or until the daemon restarts.

To get a new link, [restart the daemon](troubleshooting.md#stop-or-restart-the-daemon).

Use **one tab** for decisions. A second tab can read, but its actions fail with
`missing or invalid CSRF token`.

## Pages

| Page | State today |
|---|---|
| Gate centre | Gate 1 works. Gate 2 can request changes or reject, not [approve](tasks-and-gates.md) |
| Board | Tasks by state |
| Talk | Threads; ask, reply and close as the human |
| Tickets | Live ticket list. Stale, task, pull request and knowledge details are sample data. Concerns cannot be listed |
| Listeners | Which agents are listening. Of the action buttons, only quarantine is served, and there is no release |
| Health | **Sample data, not your project** |
| Knowledge | **Sample data, not your project** |
| Search | Placeholder |

Reload the page to be sure you see the latest state.

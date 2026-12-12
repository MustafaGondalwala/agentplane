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
12 hours, or until the daemon restarts or the token is changed.

To get a new link, [restart the daemon](troubleshooting.md#stop-or-restart-the-daemon).

A second tab in the same browser can act too.

## Pages

| Page | State today |
|---|---|
| Gate centre | Gate 1 works. Gate 2 approval is not available yet |
| Board | Tasks by state |
| Talk | Threads; ask and close as the human, and reply on threads you are part of |
| Tickets | Live tickets and concerns. Stale flags and task, pull request and knowledge links are not served yet |
| Listeners | Which agents are listening; nudge, alert, escalate, quarantine and release |
| Health | Live project health |
| Knowledge | **Sample data, not your project** |
| Search | Placeholder |

Reload the page to be sure you see the latest state.

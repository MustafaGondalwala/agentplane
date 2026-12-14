# Security policy

## Report a vulnerability

Report it privately: open the repository's **Security** tab and choose **Report a vulnerability**, or go to
<https://github.com/MustafaGondalwala/agentplane/security/advisories/new>.

Do not open a public issue or pull request for it, and do not put a token, a database file or a
transcript in a public place.

Say what you did, what happened, what you expected, the version or commit, and your operating system.
A made-up project that shows the problem helps most. You can expect a first answer within 14 days.

## Supported versions

| Version | Security fixes |
|---|---|
| 1.0.x | yes |
| earlier, including `main` snapshots before 1.0.0 | no: update to the latest release |

## What the program assumes

- `agentplane serve` listens on `127.0.0.1` only.
- One bearer token per user reaches every registered project. Any process running as you that can read
  `~/.config/agentplane/config.toml` has the whole plane.
- On a shared machine, another user could listen on the configured port while the daemon is down and
  receive the token. Run `agentplane serve --rotate` if that may have happened.

The details are in [docs/standards/security.md](docs/standards/security.md).

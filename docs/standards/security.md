# Security standard

Status: proposed (owner: ap-architect) · Plan: `task_8d54f75715` · Decisions: K4, K10, [ADR-0002](../adr/0002-browser-authentication.md)

## 1. Loopback and daemon authentication
- **Loopback only:** `agentplane serve` binds exclusively to `127.0.0.1` (K4).
- **Host & Origin checks:** reject non-loopback `Host` headers (`127.0.0.1[:port]`, `localhost[:port]`) and cross-origin `Origin` headers on mutating requests with `403 forbidden` to block DNS rebinding.
- **Bearer token:** stored in `~/.config/agentplane/config.toml` with directory mode `0700` and file mode `0600`. Used only by CLI, hooks, and MCP clients.
- **Browser sessions (ADR-0002):** the browser never receives the bearer token. `agentplane serve` prints a one-time `/pair#<code>` link (256-bit code, 10-minute TTL, single-use, in-memory), only at daemon start and only to a terminal. No route mints a code for a running daemon. `/v1/auth/pair` exchanges it for an `HttpOnly; SameSite=Strict` cookie (`ap_session_<port>`, 12-hour TTL) plus `X-AgentPlane-CSRF` header required on all mutating requests.
- **Referrer & secret hygiene:** send `Referrer-Policy: no-referrer` on all responses; mask secret keys (`token`, `secret`, `password`, `api_key`) in `/v1/projects/{p}/settings`.
- **Request limits:** a body over 4 MiB (4 KiB on the unauthenticated `/v1/auth/pair`) is refused with `403 forbidden` without being read, and a socket that stays silent for 30 seconds is dropped.

### Trust model: one token

- One bearer token per user reaches every registered project and can register any directory. The per-project MCP URL and `--project` prevent mistakes, not access: whoever reads the token, which is any process of the same user, has the whole plane.
- When the daemon is down, the CLI still sends the token to whatever listens on the configured port. On a shared machine another user could listen there and receive it; run `agentplane serve --rotate` if that may have happened.

## 2. Public repository hygiene (K10)
- Never commit secrets, API keys, `.env` files, personal usernames, local home paths, or unrelated project data.
- Verify docs and code with a privacy grep before opening any PR.

- Attached task files (`task attach`, the task page) are checked for type, size and name, and a text for common kinds of keys. This catches mistakes only: pictures are not scanned, and the folder is ignored by git.

## 3. Files that come with a repository
- A repository can ship any file or folder name as a symbolic link. Resolve a path before reading or writing it, and use it only when it stays inside its repository or state directory (`storage/repo_paths.py`).
- Scan and index skip every link; a tracked target is listed under its own name.

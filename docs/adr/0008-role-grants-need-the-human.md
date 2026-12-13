# ADR-0008: role grants need the human

Status: accepted (owner: ap-architect). The human looked at PR #152, said it "looks fine", and did not object to it being merged with the recommended choices; the five choices were not confirmed one by one. · Date: 2026-12-12 · Concerns: cnc_f05eadc616, cnc_370b4270c2

Related: ADR-0002 (dashboard session), ADR-0005, `services/roles.py`.

## Context

Three things give an agent rights over other agents' work: the `qa_agent` setting (accept concerns, file and verify tickets), the agent tier `master` (moderator), and the `master_address` setting (also moderator). Today:

- `settings set` and `POST /v1/projects/{p}/settings` change both settings for any caller.
- `agent register --tier master` and `POST /v1/projects/{p}/agents` give the tier to any caller, for itself or another agent.
- The name `master` is a moderator without being registered, because it is the default value of `master_address`.
- Registering again without a tier sets the tier to `worker`, so a plain re-register silently demotes a master.

## What this can and cannot protect

The plane has no agent authentication. A process that runs as the same operating-system user can edit the database, open a terminal of its own, or use another agent's id. The goal is narrower: **an agent does not gain a role through the plane's own interfaces, by mistake or by trying the obvious command.** It is a guard rail, not a security boundary.

## Decision

### 1. Who may change what

| Change | Who |
|---|---|
| Give or remove tier `master` | human |
| Set or clear `qa_agent` | human |
| Set `master_address` | human |
| Set `index.allow_remote` or `knowledge.require_report` | human |
| Any other tier or setting | unchanged |

A master cannot grant these. Otherwise one grant lets an agent appoint the QA agent that verifies its own work.

`index.allow_remote` is in the list because it lets repository text leave the machine (N6). `knowledge.require_report` is in the list because it switches off a closing rule.

### 2. What counts as the human

- A dashboard browser session with its CSRF token (ADR-0002).
- A CLI command on an interactive terminal, acting as `human`.

A bearer token and an MCP call are never the human, whatever identity the request carries. No environment variable or flag replaces the terminal.

### 3. How a chat becomes master

The chat registers as it does today, without the tier. The human then grants it once:

```
agentplane agent grant <id> --tier master
```

or with the matching dashboard action. The grant is stored on the agent id and survives re-registration. `agent register --tier master` without the human is refused, and the error names this command.

### 4. Rules that come with it

- Registering again keeps the stored tier and parent when the request does not give one. Changing a tier from `master` to anything else is a removal and needs the human.
- `master_address` is only a delivery address. It grants nothing. A moderator is the human or a registered agent with tier `master`.
- Every accepted change publishes an event that names the key or agent, the old and new value, and whether it came from the dashboard or the terminal.
- The check lives in `services/roles.py`. Interfaces pass in whether the caller is the human; they do not decide the rule, and they do not write these keys through a repository.

### 5. Remote embedding hosts

Only the plane setting `index.allow_remote`, changed by the human (section 1), lets a non-loopback embedding host receive repository text. The rest can only narrow it:

- `agentplane index --no-allow-remote` and `agentplane search --no-allow-remote` turn it off for one run.
- `allow_remote = false` in the repository `.agentplane/config.toml` turns it off for that repository.
- `allow_remote = true` in that file, or `--allow-remote`, grants nothing. With the setting off, `--allow-remote` is refused and the error names the command the human runs.

A repository can therefore never send its text to a remote host by its own files or flags.

## Choices for the human

| # | Question | Accepted | Other options |
|---|---|---|---|
| 1 | What proves the human? | Dashboard session or interactive terminal | Dashboard only: stronger, but a headless machine cannot set up |
| 2 | How does a chat become master? | One explicit grant after it registers | The register call leaves a pending request that the human approves like a gate. Or the first agent to ask gets it while no master exists: no human step, but whoever asks first wins |
| 3 | Does `master_address` stop granting rights? | Yes | Keep it, protected by the human rule. The name `master` then stays a moderator without registration |
| 4 | May a master set `qa_agent`? | No | Yes: less work for the human, and the master can choose who verifies |
| 5 | Are `index.allow_remote` and `knowledge.require_report` covered? | Yes | Only the three role grants |

## Consequences

- Setting up a team takes one or two human actions: grant the master, set the QA agent.
- Existing `master` tiers and settings stay as they are. `agentplane doctor` should list them so the human can check.
- A project that relies on `master_address` alone to make an agent a moderator must grant that agent the tier.
- Scripts that set these keys without a terminal stop working.
- Anyone who uses a master's agent id still acts as the master.

## Not covered here

Each needs its own change, and the first one limits what this ADR is worth:

- REST and MCP accept `human` as the caller's identity (`actor`, `author`, `agent_id`). Such a caller is a moderator and can act as QA without any grant.
- Assigning a task, which also sets the task's `qa_agent`, has no permission check.
- Orders follow `parent_agent`, which any caller can set when registering an agent.

## Acceptance tests

A worker is refused, through the CLI without a terminal, REST with the bearer token and MCP, when it: registers itself or another agent as `master`; removes a master's tier; sets any key in section 1. The unregistered name `master` is refused as a moderator. A re-register without a tier keeps `master`. The dashboard session and the terminal succeed, and each publishes its event.

# Project scan and team blueprint: requirements

Status: draft for review · Owner: ap-product · Last updated: 2026-12-07
Related: [prd.md](prd.md) (feature M7) · [feature-inventory.md](feature-inventory.md)
Origin: the plan's §4b, validated against one origin repo on 7 Dec 2026.

## 1. Purpose

`agentplane init` should explain what a project is and how it is split, then propose how many agents it needs and which roles each one takes. Lean, recommended and full tiers give the user a choice. The human edits and approves the blueprint before any agent joins.

This is a v0.1 Must (PRD M7). The master asked for it to be first-class, not a later phase.

## 2. Two passes, no API key

| Pass | Who runs it | Input | Output | Cost |
|---|---|---|---|---|
| **1. Scan** (deterministic) | `agentplane scan` (standard library only) | The repo on disk, its git history | `.agentplane/scan.json` (raw metrics) and `.agentplane/scan.md` (readable summary) | Seconds, no tokens, no network |
| **2. Understand** | The user's own master chat, through the join prompt `/agentplane:understand` | `scan.md`, the README, docs and entry points the scan points to | A draft `team.toml` with one reason per role, and a one-line purpose per module | One master turn, on the user's existing plan |

Pass 2 is optional. The scan alone gives a usable default. Pass 2 is what turns clusters such as "scripts with a bank prefix, scripts with a chapter prefix, and a jobs folder" into a named data pipeline. The product sends nothing to a new service in either pass.

## 3. Scan requirements

| ID | Requirement | Acceptance check |
|---|---|---|
| SC-1 | Inventory every tracked file, with its size, language and top-level area, respecting `.gitignore` | Count matches `git ls-files` for the repo |
| SC-2 | Report LOC and languages per folder; report manifests and frameworks (`pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`) | Run on a Python and a Node repo; both detected |
| SC-3 | Find entry points and CLIs, tests, CI config, docs, and existing agent docs (`AGENTS.md`, `CLAUDE.md`, `.cursor/rules`) | Each found and listed |
| SC-4 | Build an **import graph** (which module uses which) for the languages it supports | Graph matches a hand check on one module |
| SC-5 | Build **git co-change** (files that change in the same commit) over a configurable window, excluding generated output (SC-6) | Window default 90 days; the option is printed |
| SC-6 | **Exclude generated output** from churn and LOC: data folders, rebuilt manifests and caches. Patterns are configurable and listed in `scan.json` | See §6.2, which shows why this is needed |
| SC-7 | Report churn per area, and heavy resources: ML dependencies (torch, onnx, transformers, opencv) and FFmpeg use → flag local-ML; Docker or Terraform → flag infra | Flags appear in `scan.md` |
| SC-8 | Cluster into domain clusters using import graph, co-change and filename prefix. Flat folders are grouped by prefix and imports, not by directory | Cluster list on the origin repo is stable across two runs |
| SC-9 | Write `scan.json` and `scan.md` deterministically: same repo state gives identical output (sorted keys, no timestamps in the body) | Two runs diff to nothing |
| SC-10 | Never read file contents beyond what the metrics need; never write outside `.agentplane/` | Read-only check: no file outside `.agentplane/` changes after a scan |
| SC-11 | Stop with a clear error on a repo with no git history; continue without co-change and say so | Test on a repo with no `.git` |
| SC-12 | Run in under 30 seconds on a repo of 100k LOC | Timed on the origin repo (about 67k LOC in the 7 Dec prototype) |

## 4. The team-sizing rules

The rules come from the plan's §4b. Section 6 tests them.

1. **Master: always 1.** In the lean tier the master also leads one module.
2. **QA: +1** if the repo has tests **or** produces data or artifacts a human checks by eye.
3. **Leads: one per domain cluster** that is at least about 5k LOC **or** at least 15% of recent churn. Smaller clusters merge into the closest neighbour (import graph plus co-change).
4. **Specialists only in the full tier:** knowledge and docs (docs are at least 20% of text, or more than 30 docs); ML/GPU ops; infra (CI and IaC); LLM integration.
5. **Machine and cost limits.** Every chat costs model turns. Only one agent may run local ML at a time (the 24 GB Mac rule). The recommended tier caps leads at 4 unless the human raises it.
6. **Heavy-resource owner.** Any cluster that runs local ML, GPU or FFmpeg jobs gets a lead, whatever its size. It is marked `local_ml = true`. Only one such role may run at a time (rule 5). Accepted by the master on 7 Dec (see §6.3).

**Tier sizes**

| Tier | Roles | Typical shape |
|---|---|---|
| Lean (3) | master (also leads one module), one data-plus-animation-style lead, QA | Small repos, or solo use |
| Recommended (5) | master, two or three domain leads, QA, knowledge lead | Most multi-agent repos |
| Full (7) | recommended plus LLM/VLM lead and GPU/jobs lead | Repos with heavy ML and LLM work |

## 5. Team blueprint: requirements

| ID | Requirement | Acceptance check |
|---|---|---|
| TB-1 | `team.toml` schema: `[project]` (summary, tier) and `[[roles]]` (id, tier, owns globs, optional `local_ml`, optional `files_tickets`) | Schema validated on load; a bad file fails with the line number |
| TB-2 | Owned globs must not overlap between roles; overlaps fail validation and name both roles | Test with a deliberate overlap |
| TB-3 | Every file in the repo is owned by one role, or listed as unowned with a reason | Unowned count printed |
| TB-4 | The `AGENTS.md` block lists the rules and each role's owned globs; it contains no personal paths | Grep for `/Users/` finds nothing in the generated block |
| TB-5 | One join prompt per role, printed by `init` and shown on the dashboard | Each prompt contains the role id and the project name (M6) |
| TB-6 | Dashboard blueprint page: modules with purpose, size and owner; tier selector; drag a module to another lead; Approve | Approve writes `team.toml` with an approval note and time |
| TB-7 | Approval is the human's act. No agent or script approves a blueprint | Audit: approver is a human identity |
| TB-8 | `agentplane scan --diff` (Should in v0.1) compares the scan with the approved blueprint and proposes changes as an ask to the human, never as an automatic edit | Test: a new area over the threshold produces one ask, no file change |

## 6. Validation on the origin repo

### 6.1 What we tested

The prototype scan (7 Dec 2026, about 60 lines of standard-library Python, run in a scratch folder) found about 66.8k LOC across tracked files. We re-checked the rules against git history for the last 30 days, excluding generated output where noted.

Source-only churn (lines added plus removed, 30 days, excluding data and generated folders; tracked code, docs, tests, config):

| Cluster (proposed owner) | Share of source churn | LOC (approx.) | Rule 3 result |
|---|---|---|---|
| Knowledge, docs and context | 23.2% | about 11k docs and knowledge | Passes (churn) |
| Pipeline (bank, chapter, cast, episode, storage scripts) | 18.8% | about 15k (origin plan's estimate, not re-measured) | Passes |
| Control plane (`src/agent_plane`) | 13.7% | about 9.3k | Passes |
| Hub and dev scripts (MCP server, dashboard, hub, dispatch) | 12.5% | part of the control-plane cluster | Passes (merged into master) |
| QA (tests) | 9.2% | about 6.2k | Passes (rule 2 applies anyway) |
| Jobs (GPU and pipeline jobs) | 4.3% | about 2.8k | Fails churn; passes only as a specialist (ML ops) |
| Animation (animation scripts) | **3.7%** | about 2.1k | **Fails rule 3** |
| LLM/VLM and GPU scripts | about 0.9–1.5% each | about 1k each | Fails rule 3; passes only as full-tier specialists |

### 6.2 What the rules get wrong, as written

1. **Raw churn is dominated by generated output.** Counting every tracked file, the top churn areas are generated data folders (about 15% for the bank folder alone, about 14% for one film folder). That is why the animation area looks like 20% of churn in raw numbers. Once generated output is excluded (SC-6), animation falls to 3.7%. **Fix:** SC-6 is required, not optional.
2. **The animation lead does not come out of the rules.** With generated output excluded, the animation area fails rule 3. The recommended tier of 5 is not reproduced. The rules as written produce **4 roles** (master, pipeline lead, knowledge lead, QA), plus the animation lead only if the human adds it.
3. **Small heavy areas are invisible to the rules.** The animation and ML jobs have small LOC and churn but hold a local-ML lock, and the 24 GB rule means one owner must be assigned to them. The rules have no way to see this.
4. **The 30-day window is thin.** The repo has about 10 bulk commits in 30 days, so churn is noisy. The import graph is more reliable than co-change here.

### 6.3 Rule change: accepted 7 Dec (master decision)

The master accepted rule 6 (in §4) and made SC-6 mandatory, and the human can still override. The master is correcting the origin plan's §4b claim that the rules reproduce the recommended team.

With rule 6, the origin repo gives:

- Recommended (5): master, pipeline lead (local ML), animation lead (local ML, by rule 6), QA, knowledge lead. This matches the team the origin actually ran on 6 Dec.
- Full (7): recommended, plus LLM/VLM lead (rule 4, LLM integration) and GPU/jobs lead (rule 4, ML ops; rule 6 also applies).
- Lean (3): master (leads one module), a merged data-and-animation lead (rule 6 merges the two local-ML clusters), QA.

**Why it was needed.** The origin plan said the rules reproduce the recommended team. Without rule 6 and SC-6 they do not.

### 6.4 Check on one outside repo

Before v0.1 ships, one unrelated open-source repo is scanned and the proposal is checked by hand (PRD success metric). Choose a repo with no ML dependencies, so rule 6 is not exercised, and a repo with tests and docs, so rules 2 and 4 are exercised.

## 7. Requirements for `/agentplane:understand` (pass 2)

| ID | Requirement |
|---|---|
| UN-1 | Reads `scan.md` first, then only the README, the docs and entry points that `scan.md` names. It does not read the whole repo |
| UN-2 | Writes a one-line purpose for each cluster |
| UN-3 | May merge or split clusters from the scan. Every change is listed with its reason |
| UN-4 | Drafts `team.toml` with one reason per role. Drafts are written to `.agentplane/team.draft.toml`, never straight to `team.toml` |
| UN-5 | Asks the user before writing anything outside `.agentplane/` |
| UN-6 | Works in any master chat (Claude Code, Cursor, Antigravity) with the same prompt text; the prompt is versioned |
| UN-7 | Runs as one turn. If the scan is missing, it runs the scan first, or stops with the exact command to run |

## 8. Open questions

1. Resolved 7 Dec: rule 6 (heavy-resource owner) accepted and SC-6 (generated output excluded) mandatory. See §6.3.
2. What counts as generated output for an outside repo? Proposal: default patterns (build output, caches, vendored code, lock files, data folders named in config), with a user list that the scan prints.
3. Should `scan.json` be committed? Proposal: no. It is local state under `.agentplane/`. `team.toml` and the `AGENTS.md` block are committed when the user chooses.

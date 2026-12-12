import type { KnowledgeModel } from "../types";

const AS_OF = "2026-12-12T07:00:00.000Z";

export function mockKnowledgeEmpty(projectId: string, projectName = "Demo"): KnowledgeModel {
  return {
    as_of: AS_OF,
    seq: 1,
    project_id: projectId,
    project_name: projectName,
    entries: [],
    candidates: [],
  };
}

/** Fixtures matching domain/knowledge.py KnowledgeEntry / KnowledgeCandidate. */
export function mockKnowledge(projectId: string, projectName = "Demo"): KnowledgeModel {
  return {
    as_of: AS_OF,
    seq: 4,
    project_id: projectId,
    project_name: projectName,
    entries: [
      {
        id: "ux.tokens.contrast",
        kind: "invariant",
        scopes: ["ui"],
        title: "Token text pairs meet WCAG AA",
        summary: "All text token pairs in design-system.md §2.1 stay at or above 4.5:1 on surface.",
        evidence: [
          { path: "docs/ux/design-system.md", start_line: 40, end_line: 55, line_hash: null },
        ],
        author: "ap-ux",
        status: "active",
        verified_at: "2026-12-07T10:00:00.000Z",
        subject: null,
        supersedes: null,
      },
      {
        id: "api.v1.health.project",
        kind: "contract",
        scopes: ["api", "ui"],
        title: "Project health is not daemon /v1/health",
        summary: "GET /v1/projects/{p}/health is the Health page; GET /v1/health stays daemon liveness only.",
        evidence: [{ path: "docs/ux/data-contract.md", start_line: 104, end_line: 120, line_hash: null }],
        author: "ap-core",
        status: "active",
        verified_at: "2026-12-12T06:02:00.000Z",
        subject: "api.v1.health",
        supersedes: null,
      },
      {
        id: "ui.tickets.module-live",
        kind: "decision",
        scopes: ["ui"],
        title: "Ticket module is live-only",
        summary: "The tickets list never overlays module from fixtures; null module groups as unassigned.",
        evidence: [{ path: "ui/src/api/mocks/tickets.ts", start_line: 14, end_line: 38, line_hash: null }],
        author: "ap-ux",
        status: "proposed",
        verified_at: null,
        subject: null,
        supersedes: null,
      },
      {
        id: "knowledge.summary.max",
        kind: "gotcha",
        scopes: ["knowledge"],
        title: "Summary max 600 characters",
        summary: "KnowledgeEntry.summary is capped at 600 characters; longer text is refused by validate_entry.",
        evidence: [{ path: "src/agentplane/domain/knowledge.py", start_line: 1, end_line: 40, line_hash: null }],
        author: "ap-context",
        status: "needs_review",
        verified_at: "2026-12-10T12:00:00.000Z",
        subject: null,
        supersedes: null,
      },
      {
        id: "ui.inline-styles.banned",
        kind: "invariant",
        scopes: ["ui"],
        title: "No inline styles under CSP",
        summary: "Replaced by class-only tokens rule in design-system.md §8.",
        evidence: [{ path: "docs/ux/design-system.md", start_line: 228, end_line: 232, line_hash: null }],
        author: "ap-ux",
        status: "superseded",
        verified_at: "2026-12-06T20:00:00.000Z",
        subject: null,
        supersedes: null,
      },
    ],
    candidates: [
      {
        kind: "gotcha",
        scopes: ["ui"],
        title: "Knowledge page has no HTTP route yet",
        summary: "Mock domain/knowledge.py shapes until GET /v1/projects/{p}/knowledge ships.",
        evidence: [{ path: "docs/ux/data-contract.md", start_line: null, end_line: null, line_hash: null }],
      },
      {
        kind: "decision",
        scopes: ["ui", "knowledge"],
        title: "Group entries by first scope then status",
        summary: "UI module column uses scopes[0] or unscoped; status order proposed → active → needs_review → superseded.",
        evidence: [],
      },
    ],
  };
}

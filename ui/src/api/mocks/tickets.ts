import type { TicketSummary } from "../types";

const AS_OF = "2026-12-12T06:00:00.000Z";

export function mockTicketsEmpty(): TicketSummary[] {
  return [];
}

type OverlayExtras = Pick<
  TicketSummary,
  "short_id" | "stale" | "task_id" | "pr_numbers" | "knowledge_ids"
>;

/**
 * Overlay only fields the API does not return yet (short_id, stale, task/PR/knowledge links).
 * Never replaces the live list. Never overlays `module` — that comes from the live ticket only.
 */
export function enrichTicketsWithMockFields(tickets: TicketSummary[]): TicketSummary[] {
  const byId = new Map(mockTickets().map((ticket) => [ticket.ticket_id, ticket]));
  return tickets.map((ticket) => {
    const extra = byId.get(ticket.ticket_id);
    if (!extra) return ticket;
    return mergeOverlayExtras(ticket, extra);
  });
}

function mergeOverlayExtras(ticket: TicketSummary, extra: TicketSummary): TicketSummary {
  const patch: OverlayExtras = {
    short_id: ticket.short_id ?? extra.short_id,
    stale: ticket.stale || extra.stale,
    task_id: ticket.task_id ?? extra.task_id,
    pr_numbers: ticket.pr_numbers.length > 0 ? ticket.pr_numbers : extra.pr_numbers,
    knowledge_ids: ticket.knowledge_ids.length > 0 ? ticket.knowledge_ids : extra.knowledge_ids,
  };
  // Keep live module (including null → unassigned). Do not take module from fixtures.
  return { ...ticket, ...patch, module: ticket.module };
}

/** Tickets with module, short id, ETA, stale, and link fields for U2. */
export function mockTickets(): TicketSummary[] {
  return [
    {
      ticket_id: "ticket_ui_health",
      short_id: "T-12",
      severity: "major",
      title: "Health page missing knowledge debt panel",
      owner: "ap-ux",
      state: "fixing",
      qa_agent: "ap-qa",
      updated_at: "2026-12-12T04:00:00.000Z",
      module: "ui",
      eta_at: "2026-12-12T07:00:00.000Z",
      stale: false,
      task_id: "task_c13aaf57ff",
      pr_numbers: [42],
      knowledge_ids: [],
    },
    {
      ticket_id: "ticket_ui_tokens",
      short_id: "T-8",
      severity: "minor",
      title: "Token contrast check on surface-2",
      owner: "human",
      state: "assigned",
      qa_agent: "ap-qa",
      updated_at: "2026-12-11T12:00:00.000Z",
      module: "ui",
      eta_at: null,
      stale: true,
      task_id: null,
      pr_numbers: [],
      knowledge_ids: ["knowledge.ux.tokens"],
    },
    {
      ticket_id: "ticket_core_health",
      short_id: "T-15",
      severity: "blocker",
      title: "E1 /health route not wired",
      owner: "ap-core",
      state: "fixed",
      qa_agent: "ap-qa",
      updated_at: "2026-12-12T05:00:00.000Z",
      module: "api",
      eta_at: "2026-12-12T05:30:00.000Z",
      stale: false,
      task_id: "task_e1_health",
      pr_numbers: [50],
      knowledge_ids: ["api.v1.health"],
    },
    {
      ticket_id: "ticket_api_csrf",
      short_id: "T-3",
      severity: "major",
      title: "CSRF token missing on controller actions",
      owner: "ap-core",
      state: "reported",
      qa_agent: "ap-qa",
      updated_at: "2026-12-10T09:00:00.000Z",
      module: "api",
      eta_at: null,
      stale: true,
      task_id: null,
      pr_numbers: [],
      knowledge_ids: [],
    },
    {
      ticket_id: "ticket_orphan",
      short_id: "T-1",
      severity: "trivial",
      title: "Unscoped concern from early kickoff",
      owner: "ap-master",
      state: "closed",
      qa_agent: "ap-qa",
      updated_at: "2026-12-06T19:00:00.000Z",
      module: null,
      eta_at: null,
      stale: false,
      task_id: null,
      pr_numbers: [],
      knowledge_ids: [],
    },
  ];
}

export function mockTicketsAsOf(): string {
  return AS_OF;
}

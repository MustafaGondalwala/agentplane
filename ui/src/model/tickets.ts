import type { TicketState, TicketSummary } from "../api/types";
import { ticketGroup } from "./board";

export const UNASSIGNED_MODULE = "unassigned";

export function ticketModule(ticket: TicketSummary): string {
  const value = ticket.module?.trim();
  return value && value.length > 0 ? value : UNASSIGNED_MODULE;
}

export function ticketShortId(ticket: TicketSummary): string {
  if (ticket.short_id && ticket.short_id.trim().length > 0) return ticket.short_id;
  return ticket.ticket_id;
}

export function filterTickets(
  tickets: TicketSummary[],
  opts: { group: ReturnType<typeof ticketGroup> | "all"; mine: boolean; stale: boolean; viewerId: string },
): TicketSummary[] {
  return tickets.filter((ticket) => {
    if (opts.group !== "all" && ticketGroup(ticket.state) !== opts.group) return false;
    if (opts.mine && ticket.owner !== opts.viewerId) return false;
    if (opts.stale && !ticket.stale) return false;
    return true;
  });
}

export interface TicketStateGroup {
  state: TicketState;
  tickets: TicketSummary[];
}

export interface TicketModuleGroup {
  module: string;
  states: TicketStateGroup[];
}

/** Group by module, then by ticket state (stable module order, state order by first appearance). */
export function groupTicketsByModule(tickets: TicketSummary[]): TicketModuleGroup[] {
  const modules = new Map<string, Map<TicketState, TicketSummary[]>>();
  const moduleOrder: string[] = [];

  for (const ticket of tickets) {
    const mod = ticketModule(ticket);
    if (!modules.has(mod)) {
      modules.set(mod, new Map());
      moduleOrder.push(mod);
    }
    const byState = modules.get(mod)!;
    const list = byState.get(ticket.state) ?? [];
    if (!byState.has(ticket.state)) byState.set(ticket.state, list);
    list.push(ticket);
  }

  return moduleOrder.map((module) => {
    const byState = modules.get(module)!;
    return {
      module,
      states: [...byState.entries()].map(([state, rows]) => ({ state, tickets: rows })),
    };
  });
}

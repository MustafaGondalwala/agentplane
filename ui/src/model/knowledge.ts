import type { KnowledgeEntry, KnowledgeStatus } from "../api/types";

export const UNSCOPED_MODULE = "unscoped";

export const STATUS_ORDER: KnowledgeStatus[] = [
  "proposed",
  "active",
  "needs_review",
  "superseded",
];

export function entryModule(entry: KnowledgeEntry): string {
  const scope = entry.scopes[0]?.trim();
  return scope && scope.length > 0 ? scope : UNSCOPED_MODULE;
}

export function evidenceLabel(path: string, start: number | null, end: number | null): string {
  if (start != null && end != null) return `${path}:${start}-${end}`;
  return path;
}

export interface KnowledgeStatusGroup {
  status: string;
  entries: KnowledgeEntry[];
}

export interface KnowledgeModuleGroup {
  module: string;
  statuses: KnowledgeStatusGroup[];
}

/** Group by first scope (module), then by status in STATUS_ORDER. */
export function groupEntriesByModule(entries: KnowledgeEntry[]): KnowledgeModuleGroup[] {
  const modules = new Map<string, Map<string, KnowledgeEntry[]>>();
  const moduleOrder: string[] = [];

  for (const entry of entries) {
    const mod = entryModule(entry);
    if (!modules.has(mod)) {
      modules.set(mod, new Map());
      moduleOrder.push(mod);
    }
    const byStatus = modules.get(mod)!;
    const status = entry.status || "proposed";
    const list = byStatus.get(status) ?? [];
    if (!byStatus.has(status)) byStatus.set(status, list);
    list.push(entry);
  }

  return moduleOrder.map((module) => {
    const byStatus = modules.get(module)!;
    const statuses: KnowledgeStatusGroup[] = [];
    for (const status of STATUS_ORDER) {
      const rows = byStatus.get(status);
      if (rows && rows.length > 0) statuses.push({ status, entries: rows });
    }
    for (const [status, rows] of byStatus) {
      if (!STATUS_ORDER.includes(status as KnowledgeStatus)) {
        statuses.push({ status, entries: rows });
      }
    }
    return { module, statuses };
  });
}

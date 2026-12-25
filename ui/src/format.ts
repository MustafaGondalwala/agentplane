export function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(date);
}

export function formatDuration(seconds: number): string {
  const abs = Math.max(0, Math.round(seconds));
  if (abs < 60) return `${abs} s`;
  const minutes = Math.round(abs / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

export function ageBetween(iso: string | null, now = Date.now()): string {
  if (!iso) return "—";
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return iso;
  return formatDuration((now - then) / 1000);
}

function count(value: number, unit: string): string {
  return `${value} ${unit}${value === 1 ? "" : "s"}`;
}

/** How long a decision has waited, in plain words: "waiting 4 days". Whole units, rounded down. */
export function waitingFor(iso: string | null | undefined, now = Date.now()): string | null {
  if (!iso) return null;
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return null;
  const minutes = Math.floor(Math.max(0, now - then) / 60_000);
  if (minutes < 1) return "waiting less than a minute";
  if (minutes < 60) return `waiting ${count(minutes, "minute")}`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `waiting ${count(hours, "hour")}`;
  return `waiting ${count(Math.floor(hours / 24), "day")}`;
}

/** A copy sorted oldest first by `when`; a missing or bad time goes last, ties keep their order. */
export function oldestFirst<T>(items: readonly T[], when: (item: T) => string | null | undefined): T[] {
  const time = (item: T) => {
    const value = Date.parse(when(item) ?? "");
    return Number.isNaN(value) ? Number.POSITIVE_INFINITY : value;
  };
  return items
    .map((item, index) => ({ item, index, at: time(item) }))
    .sort((a, b) => (a.at === b.at ? a.index - b.index : a.at < b.at ? -1 : 1))
    .map((row) => row.item);
}

export function shortSha(sha: string): string {
  if (sha.length <= 7) return sha;
  return sha.slice(0, 7);
}

export function projectHref(project: string, section: string, id?: string): string {
  const base = `/p/${encodeURIComponent(project)}/${section}`;
  return id ? `${base}/${encodeURIComponent(id)}` : base;
}

export function requestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req_${Date.now().toString(36)}`;
}

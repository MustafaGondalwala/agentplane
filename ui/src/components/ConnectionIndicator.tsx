export type ConnectionState =
  | "connected"
  | "reconnecting"
  | "offline"
  | "paused"
  | "stale";

export interface ConnectionIndicatorProps {
  state: ConnectionState;
  lastSeen?: string;
  bufferedCount?: number;
}

function labelFor(props: ConnectionIndicatorProps): {
  text: string;
  dot: boolean;
  tone: "ok" | "info" | "warn" | "danger" | "neutral";
} {
  switch (props.state) {
    case "connected":
      return { text: "Connected", dot: true, tone: "ok" };
    case "reconnecting":
      return { text: "Reconnecting…", dot: false, tone: "info" };
    case "offline":
      return {
        text: props.lastSeen ? `Offline, data from ${props.lastSeen}` : "Offline",
        dot: false,
        tone: "danger",
      };
    case "paused":
      return {
        text: `Paused, ${props.bufferedCount ?? 0} new`,
        dot: false,
        tone: "neutral",
      };
    case "stale":
      return { text: "No updates for 60 s", dot: false, tone: "warn" };
  }
}

export function ConnectionIndicator(props: ConnectionIndicatorProps) {
  const { text, dot, tone } = labelFor(props);
  return (
    <span class={`conn-pill conn-pill--${tone}`} role="status">
      <span>{text}</span>
      {dot ? <span aria-hidden="true">●</span> : null}
    </span>
  );
}

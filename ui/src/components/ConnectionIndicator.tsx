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
  tone: "ok" | "info" | "warn" | "danger" | "neutral";
} {
  switch (props.state) {
    case "connected":
      return { text: "Connected", tone: "ok" };
    case "reconnecting":
      return { text: "Reconnecting…", tone: "info" };
    case "offline":
      return {
        text: props.lastSeen ? `Offline, data from ${props.lastSeen}` : "Offline",
        tone: "danger",
      };
    case "paused":
      return {
        text: `Paused, ${props.bufferedCount ?? 0} new`,
        tone: "neutral",
      };
    case "stale":
      return { text: "No updates for 60 s", tone: "warn" };
  }
}

export function ConnectionIndicator(props: ConnectionIndicatorProps) {
  const { text, tone } = labelFor(props);
  return (
    <span class={`conn-pill conn-pill--${tone}`} role="status">
      <span>{text}</span>
    </span>
  );
}

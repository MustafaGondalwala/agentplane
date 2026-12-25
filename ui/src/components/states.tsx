import type { ComponentChildren } from "preact";
import { SIGNED_OUT } from "../api/client";

export function LoadingState({ label }: { label: string }) {
  return (
    <div class="state-loading" aria-busy="true">
      <p role="status">{label}</p>
      <div class="skeleton" aria-hidden="true" />
      <div class="skeleton" aria-hidden="true" />
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ComponentChildren }) {
  return (
    <div class="state-empty">
      <p>{title}</p>
      {children}
    </div>
  );
}

export function ErrorState({
  title,
  message,
  asOf = null,
  onRetry,
}: {
  title: string;
  message: string | null;
  asOf?: string | null;
  onRetry?: () => void;
}) {
  if (message === SIGNED_OUT) {
    return (
      <div class="signed-out" role="alert">
        <h2>▲ You are signed out.</h2>
        <p>
          In a terminal, run <code>agentplane serve --detach --restart</code>, then open the dashboard
          link it prints.
        </p>
        {asOf ? <p class="muted">Showing the last good data from {asOf}.</p> : null}
      </div>
    );
  }
  return (
    <div class="state-error" role="alert">
      <p>
        ▲ {title}
        {message ? ` ${message}` : ""}
      </p>
      {asOf ? <p class="muted">Showing the last good data from {asOf}.</p> : null}
      {onRetry ? (
        <button type="button" class="btn" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function StatusPill({
  tone,
  children,
}: {
  tone: "ok" | "warn" | "danger" | "info" | "neutral";
  children: ComponentChildren;
}) {
  return <span class={`pill pill--${tone}`}>{children}</span>;
}

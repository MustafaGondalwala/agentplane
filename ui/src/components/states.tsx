import { createContext, type ComponentChildren } from "preact";
import { useContext, useLayoutEffect } from "preact/hooks";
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

/** The frame's one signed-out box. Each failed read reports here; the page header draws it once. */
export const SignedOutContext = createContext<{
  signedOut: { asOf: string | null } | null;
  /** Returns how to take the report back. */
  report: (asOf: string | null) => () => void;
} | null>(null);

export function SignedOutBox({ asOf }: { asOf: string | null }) {
  return (
    <div class="signed-out" role="alert">
      <h2>▲ You are signed out.</h2>
      <p>
        In a terminal, run <code>agentplane dashboard</code> and open the new link.
      </p>
      {asOf ? (
        <p class="muted">
          What you see is from {asOf} and does not update. Nothing you press is saved until you sign in again.
        </p>
      ) : null}
    </div>
  );
}

function SignedOut({ asOf }: { asOf: string | null }) {
  const report = useContext(SignedOutContext)?.report;
  useLayoutEffect(() => report?.(asOf), [report, asOf]);
  return report ? null : <SignedOutBox asOf={asOf} />;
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
  if (message === SIGNED_OUT) return <SignedOut asOf={asOf} />;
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

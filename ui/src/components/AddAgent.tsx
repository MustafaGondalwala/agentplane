import { useState } from "preact/hooks";
import { loadJoin } from "../api/client";
import type { JoinView, LoadPhase } from "../api/types";
import { useRead } from "../api/useRead";
import { useProject } from "../project-context";
import { ErrorState, LoadingState } from "./states";

export const ADD_ROLES: ReadonlyArray<readonly [string, string]> = [
  ["worker", "Worker: writes code"],
  ["qa", "Tester"],
  ["research", "Research"],
  ["master", "Master"],
];

export function joinLine(view: JoinView): string {
  return `agentplane join --role ${view.role} --id ${view.agent_id}`;
}

/** One line to paste into a new chat, with a name that is not used yet. */
export function AddAgentView({
  role,
  phase,
  view,
  error,
  onRole,
  onRetry,
}: {
  role: string;
  phase: LoadPhase;
  view: JoinView | null;
  error: string | null;
  onRole: (role: string) => void;
  onRetry: () => void;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <section class="agents-card" aria-labelledby="add-agent-heading">
      <h2 id="add-agent-heading">Add an agent</h2>
      <p>Pick what it does, open a new chat in this project, and paste the line.</p>
      <div class="agents-roles" role="group" aria-label="Role">
        {ADD_ROLES.map(([value, label]) => (
          <button
            key={value}
            type="button"
            class="btn"
            aria-pressed={value === role}
            onClick={() => {
              setCopied(false);
              onRole(value);
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {phase === "loading" && !view ? <LoadingState label="Finding a free name…" /> : null}
      {phase === "error" ? <ErrorState title="Could not get the line." message={error} onRetry={onRetry} /> : null}
      {view ? (
        <>
          {view.warning ? (
            <p class="banner banner--warn" role="status">
              ▲ {view.warning}
            </p>
          ) : null}
          <p class="agents-line">
            <code class="mono">{joinLine(view)}</code>
            <button
              type="button"
              class="btn btn--primary"
              onClick={() => {
                void navigator.clipboard?.writeText(joinLine(view));
                setCopied(true);
              }}
            >
              {copied ? "Copied" : "Copy"}
            </button>
          </p>
          <details>
            <summary>Details: the full setup text</summary>
            <pre class="mono agents-setup">{view.prompt}</pre>
            <pre class="mono agents-setup">{view.context.text}</pre>
          </details>
        </>
      ) : null}
    </section>
  );
}

export function AddAgent() {
  const { id } = useProject();
  const [role, setRole] = useState("worker");
  const read = useRead(`join:${id}:${role}`, () => loadJoin(id, role));
  return (
    <AddAgentView role={role} phase={read.phase} view={read.data} error={read.error} onRole={setRole} onRetry={read.retry} />
  );
}

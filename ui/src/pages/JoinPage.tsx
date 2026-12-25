import { useState } from "preact/hooks";
import { loadJoin } from "../api/client";
import type { JoinView } from "../api/types";
import { useRead } from "../api/useRead";
import { ErrorState, LoadingState } from "../components/states";
import { useProject } from "../project-context";
import { PageHeader } from "../components/PageHeader";

// Wrap long lines so the page never grows past the screen.
const WRAP = { whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxWidth: "100%", overflowX: "auto" } as const;

export const JOIN_ROLES = ["master", "worker", "qa", "research"] as const;

/** One loaded text: the prompt with a copy button, and the context pack under it. */
export function JoinText({ view }: { view: JoinView }) {
  return (
    <>
      <section aria-labelledby="prompt-heading">
        <h2 id="prompt-heading">
          Prompt for {view.role} as {view.agent_id}
        </h2>
        {view.warning ? (
          <p class="banner banner--warn" role="status">
            ▲ {view.warning}
          </p>
        ) : null}
        <p>
          <button
            type="button"
            onClick={() => {
              void navigator.clipboard?.writeText(view.prompt);
            }}
          >
            Copy prompt
          </button>
        </p>
        <pre class="mono join-text" style={WRAP}>{view.prompt}</pre>
      </section>
      <section aria-labelledby="pack-heading">
        <h2 id="pack-heading">Context pack ({view.context.tokens} tokens)</h2>
        <pre class="mono join-text" style={WRAP}>{view.context.text}</pre>
      </section>
    </>
  );
}

export function JoinPage() {
  const { id, name } = useProject();
  const [role, setRole] = useState<string>("worker");
  const read = useRead(`join:${id}:${role}`, () => loadJoin(id, role));
  return (
    <>
      <PageHeader
        title="Join"
        sentence="Add an agent by pasting one text into a new chat."
        hint="Pick its role, then copy the text below."
      />
      <label>
        Role{" "}
        <select value={role} onChange={(event) => setRole((event.target as HTMLSelectElement).value)}>
          {JOIN_ROLES.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
      </label>
      {read.phase === "loading" && !read.data ? <LoadingState label="Loading the text…" /> : null}
      {read.phase === "error" ? (
        <ErrorState title="Could not load the text." message={read.error} asOf={null} onRetry={read.retry} />
      ) : null}
      {read.data ? <JoinText view={read.data} /> : null}
    </>
  );
}

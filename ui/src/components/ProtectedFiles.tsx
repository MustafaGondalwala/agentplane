import { useState } from "preact/hooks";
import { loadProtected, setProtectedPaths } from "../api/client";
import type { LoadPhase, ProtectedList } from "../api/types";
import { useRead } from "../api/useRead";
import { useProject } from "../project-context";
import { ErrorState, LoadingState } from "./states";

/** Everyone reads the list; only the human's dashboard session can change it. */
export function ProtectedFilesView({
  projectName,
  phase,
  list,
  error,
  onRetry,
  onSave,
}: {
  projectName: string;
  phase: LoadPhase;
  list: ProtectedList | null;
  error: string | null;
  onRetry: () => void;
  onSave: (paths: string[]) => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [refused, setRefused] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function save(paths: string[], done: () => void) {
    setRefused(null);
    setSaving(true);
    try {
      await onSave(paths);
      done();
    } catch (err) {
      setRefused(err instanceof Error ? err.message : "The list was not changed.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section class="agents-card" aria-labelledby="protected-heading">
      <h2 id="protected-heading">Protected files</h2>
      <p>Work that changes one of these is always big, so only you approve it.</p>
      {phase === "loading" && !list ? <LoadingState label="Loading the list…" /> : null}
      {phase === "error" ? <ErrorState title="Could not load the list." message={error} onRetry={onRetry} /> : null}
      {list ? (
        <>
          <details>
            <summary>Built in, always protected (you cannot remove these)</summary>
            <p class="muted">{list.built_in.join(" · ")}</p>
          </details>
          <h3>Your list for {projectName}</h3>
          {list.paths.length === 0 ? <p class="muted">Nothing added.</p> : null}
          <ul class="agents-paths">
            {list.paths.map((path) => (
              <li key={path}>
                <code class="mono">{path}</code>
                <button
                  type="button"
                  class="btn btn--ghost"
                  disabled={saving}
                  aria-label={`Remove ${path}`}
                  onClick={() => void save(list.paths.filter((item) => item !== path), () => {})}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
          <form
            class="agents-add-path"
            onSubmit={(event) => {
              event.preventDefault();
              const path = text.trim();
              if (path) void save([...list.paths, path], () => setText(""));
            }}
          >
            <input
              aria-label="A file or folder to protect"
              placeholder="A file or folder, for example docs/decisions/**"
              value={text}
              onInput={(event) => setText(event.currentTarget.value)}
            />
            <button type="submit" class="btn" disabled={saving}>
              Add
            </button>
          </form>
          {refused ? (
            <p class="banner banner--danger" role="alert">
              ▲ {refused}
            </p>
          ) : null}
          <p class="muted">Only you can change this list, from the dashboard.</p>
        </>
      ) : null}
    </section>
  );
}

export function ProtectedFiles() {
  const { id, name } = useProject();
  const read = useRead(`protected:${id}`, () => loadProtected(id));
  return (
    <ProtectedFilesView
      projectName={name}
      phase={read.phase}
      list={read.data}
      error={read.error}
      onRetry={read.retry}
      onSave={async (paths) => {
        await setProtectedPaths(id, paths);
        read.retry();
      }}
    />
  );
}

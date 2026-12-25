import { useState } from "preact/hooks";
import { setMasterPermission } from "../api/client";
import type { MasterPermissionLevel, ProjectSummary } from "../api/types";

function sentence(level: MasterPermissionLevel, name: string): string {
  if (level === "approve") return `The master may approve small work in ${name}. You merge.`;
  if (level === "approve_and_merge") return `The master may approve and merge small work in ${name}.`;
  return `${name}: off. You decide everything.`;
}

function Line({ project, onDone }: { project: ProjectSummary; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const level = project.master_permission;
  if (!level) return null;

  async function set(value: MasterPermissionLevel) {
    setBusy(true);
    setFailed(null);
    try {
      await setMasterPermission(project.id, value);
      onDone();
    } catch (err) {
      setFailed(err instanceof Error ? err.message : "Request failed");
    }
    setBusy(false);
  }

  const button = (label: string, value: MasterPermissionLevel) => (
    <button type="button" class="btn btn--ghost" disabled={busy} onClick={() => set(value)}>
      {label}
    </button>
  );

  return (
    <li>
      <span>{sentence(level, project.name)}</span>{" "}
      {level === "off" ? (
        <>
          {button("Let the master approve", "approve")} {button("Approve and merge", "approve_and_merge")}
        </>
      ) : (
        button("Switch off", "off")
      )}
      {failed ? <span role="alert"> Not changed: {failed}</span> : null}
    </li>
  );
}

/** One line per project: what the master may do there, and the switch. */
export function MasterPermissions({ projects, onDone }: { projects: ProjectSummary[]; onDone: () => void }) {
  const known = projects.filter((project) => project.master_permission);
  if (known.length === 0) return null;
  return (
    <section aria-labelledby="permission-heading">
      <h2 id="permission-heading">Master permission</h2>
      <p>With the permission on, the master approves small work that passes every check. The rest comes to you.</p>
      <ul class="stack">
        {known.map((project) => (
          <Line key={project.id} project={project} onDone={onDone} />
        ))}
      </ul>
    </section>
  );
}

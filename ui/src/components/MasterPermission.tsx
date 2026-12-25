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
    <li class="home-permission">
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
  const on = known.filter((project) => project.master_permission !== "off").length;
  return (
    <>
    <details class="home-fold">
      <summary id="permission-heading">
        Master permission: {on === 0 ? "off" : `on in ${on} of ${known.length} projects`}
        {on === 0 && known.length > 1 ? ` in all ${known.length} projects` : ""}
      </summary>
      <p>With the permission on, the master approves small work that passes every check. The rest comes to you.</p>
      <ul class="home-list">
        {known.map((project) => (
          <Line key={project.id} project={project} onDone={onDone} />
        ))}
      </ul>
    </details>
    {on > 0 ? (
      <p class="home-limit">
        A program running as you on this computer could switch this on without you, so switch it off if you see a
        decision by the master that you did not expect.
      </p>
    ) : null}
    </>
  );
}

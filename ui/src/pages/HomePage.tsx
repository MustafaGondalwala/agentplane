import { useState } from "preact/hooks";
import { grantMaster, loadHome } from "../api/client";
import type { AttentionItem, HomeModel, LoadPhase, ProjectSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { AppShell } from "../components/AppShell";
import { MasterDid } from "../components/MasterDid";
import { MasterPermissions } from "../components/MasterPermission";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatTime, projectHref, waitingFor } from "../format";
import { PageHeader } from "../components/PageHeader";

function count(value: number | null): string {
  return value === null ? "—" : String(value);
}

// The daemon's checks, or, when it reports none, one database check per project. Say which.
function checksSummary(checks: { check: string; ok: boolean }[]): string {
  const databases = checks.length > 0 && checks.every((check) => check.check.startsWith("database of "));
  const ok = checks.filter((check) => check.ok).length;
  return databases
    ? ` · ${ok} of ${checks.length} project databases ok`
    : ` · ${ok} of ${checks.length} checks ok`;
}

// Hidden agents are never active or listening, so showing them only raises the totals.
function agentCell(project: ProjectSummary, showAll: boolean): string {
  if (project.agents_active === null || project.agents_total === null) return "—";
  return `${project.agents_active}/${project.agents_total + (showAll ? (project.agents_hidden ?? 0) : 0)}`;
}

function listenerCell(project: ProjectSummary, showAll: boolean): string {
  if (project.listeners_up === null || project.listeners_total === null) return "—";
  const total = project.listeners_total + (showAll ? (project.agents_hidden ?? 0) : 0);
  if (total === 0) return "— none";
  return `${project.listeners_up} up / ${total}`;
}

function AllowButton({ item, onDone }: { item: AttentionItem; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const agent = item.agent_id ?? "";
  async function allow() {
    setBusy(true);
    setFailed(null);
    try {
      await grantMaster(item.project, agent);
      onDone();
    } catch (err) {
      setFailed(err instanceof Error ? err.message : "Request failed");
    }
    setBusy(false);
  }
  return (
    <>
      <button type="button" class="btn btn--primary" disabled={busy} onClick={allow}>
        Allow {agent} to lead
      </button>{" "}
      <span>It can then assign work, order agents and review.</span>
      {failed ? <span role="alert"> Not allowed: {failed}</span> : null}
    </>
  );
}

/** What waits, in one sentence, and what to do about it. */
function homeSentence(model: HomeModel | null): { sentence: string; hint?: string } {
  if (!model || model.attention === null) return { sentence: "This is what needs you, across your work." };
  const count = model.attention.length;
  if (count === 0) {
    return model.projects.some((project) => project.readable === false)
      ? { sentence: "A project could not be read, so this list may be incomplete." }
      : { sentence: "Nothing needs you right now." };
  }
  return {
    sentence: count === 1 ? "1 thing waits for you." : `${count} things wait for you.`,
    hint: "Open one to read it and decide.",
  };
}

/** Only the rows of one project, when the address names one. */
function onlyProject(model: HomeModel | null, projectId: string | null): HomeModel | null {
  if (!model || !projectId) return model;
  return {
    ...model,
    attention: model.attention?.filter((item) => item.project === projectId) ?? null,
    in_progress: model.in_progress.filter((item) => item.project === projectId),
    projects: model.projects.filter((project) => project.id === projectId),
  };
}

export function HomeView({
  phase,
  model,
  error,
  onRetry,
  now = Date.now(),
}: {
  phase: LoadPhase;
  model: HomeModel | null;
  error: string | null;
  onRetry: () => void;
  /** The clock the waiting times count from; tests pass one. */
  now?: number;
}) {
  const projects = model?.projects ?? [];
  const [showAll, setShowAll] = useState(false);
  const hidden = projects.reduce((sum, project) => sum + (project.agents_hidden ?? 0), 0);
  return (
    <>
      <PageHeader title="Home" {...homeSentence(model)} />
      {phase === "loading" && !model ? <LoadingState label="Loading projects…" /> : null}
      {phase === "error" ? (
        <ErrorState
          title="Could not load projects."
          message={error}
          asOf={model?.as_of ? formatTime(model.as_of) : null}
          onRetry={onRetry}
        />
      ) : null}
      {model ? (
        <div class="stack">
          <MasterPermissions projects={projects} onDone={onRetry} />
          <MasterDid projects={projects} onDone={onRetry} />
          <section aria-labelledby="attention-heading">
            <h2 id="attention-heading">Attention{model.attention ? ` (${model.attention.length})` : ""}</h2>
            {projects
              .filter((project) => project.readable === false)
              .map((project) => (
                <p key={`unreadable-${project.id}`}>
                  Project {project.name} could not be read, its decisions are missing here.
                </p>
              ))}
            {model.attention === null ? (
              <p>The waiting decisions could not be loaded.</p>
            ) : model.attention.length === 0 ? (
              projects.some((project) => project.readable === false) ? null : <p>Nothing needs you right now.</p>
            ) : (
              <ul class="stack">
                {/* The server's order: what you can decide now first, then what waits on others, oldest first in each. */}
                {model.attention.map((item) => {
                  const waiting = waitingFor(item.since, now);
                  return (
                    <li key={item.id}>
                      <span>
                        {item.severity === "info" ? "·" : "▲"} {item.kind} · {item.title} · project {item.project}
                        {waiting ? ` · ${waiting}` : ""}
                        {item.master_refusal ? ` · yours because: ${item.master_refusal}` : ""}
                      </span>{" "}
                      {item.link ? <a href={item.link}>Open</a> : null}
                      {item.kind === "permission" && item.agent_id ? (
                        <AllowButton item={item} onDone={onRetry} />
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
          <section aria-labelledby="progress-heading">
            <h2 id="progress-heading">Approved / in work ({model.in_progress.length})</h2>
            {model.in_progress.length === 0 ? (
              <p>No task is approved or in work.</p>
            ) : (
              <ul class="stack">
                {model.in_progress.map((item) => (
                  <li key={`${item.project}/${item.id}`}>
                    <a href={item.link}>{item.title}</a> · project {item.project}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section aria-labelledby="projects-heading">
            <h2 id="projects-heading">Projects ({projects.length})</h2>
            {projects.length === 0 ? (
              <EmptyState title="No projects yet. Add a repository to start.">
                <p>Run agentplane init in a repository, then open that project from the header.</p>
              </EmptyState>
            ) : (
              <div class="table-wrap">
                <table class="data-table">
                  <caption>Registered projects</caption>
                  <thead>
                    <tr>
                      <th scope="col">Name</th>
                      <th scope="col">Id</th>
                      <th scope="col">Open tasks</th>
                      <th scope="col">Gates</th>
                      <th scope="col">Agents</th>
                      <th scope="col">Listeners</th>
                      <th scope="col">Last activity</th>
                    </tr>
                  </thead>
                  <tbody>
                    {projects.map((project) => (
                      <tr key={project.id}>
                        <th scope="row">
                          <a href={projectHref(project.id, "")}>{project.name}</a>
                        </th>
                        <td data-label="Id" class="mono">{project.id}</td>
                        <td data-label="Open tasks">{count(project.open_tasks)}</td>
                        <td data-label="Gates">{count(project.pending_gates)}</td>
                        <td data-label="Agents">{agentCell(project, showAll)}</td>
                        <td data-label="Listeners">{listenerCell(project, showAll)}</td>
                        <td data-label="Last activity">
                          {project.readable === false ? "could not be read" : formatTime(project.last_activity_at)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {hidden > 0 ? (
              <button type="button" class="btn btn--ghost" aria-pressed={showAll} onClick={() => setShowAll(!showAll)}>
                {showAll ? `Hide old agents (${hidden})` : `Show all (${hidden} hidden)`}
              </button>
            ) : null}
          </section>
          <section aria-labelledby="coordination-heading">
            <h2 id="coordination-heading">Coordination</h2>
            {model.coordination ? (
              <p>
                Agents working {count(model.coordination.agents_active)} · Tickets open{" "}
                {count(model.coordination.tickets_open)} · Threads open {count(model.coordination.threads_open)}
              </p>
            ) : (
              <p>No coordination counts yet.</p>
            )}
          </section>
          <section aria-labelledby="daemon-heading">
            <h2 id="daemon-heading">Daemon</h2>
            {model.daemon ? (
              <p>
                {model.daemon.state} · {model.daemon.version}
                {model.daemon.port === null ? "" : ` · port ${model.daemon.port}`}
                {model.daemon.schema_version === null ? "" : ` · schema ${model.daemon.schema_version}`}
                {model.daemon.doctor.length === 0 ? "" : checksSummary(model.daemon.doctor)}
              </p>
            ) : (
              <p>Daemon status was not returned.</p>
            )}
          </section>
        </div>
      ) : null}
    </>
  );
}

export function HomePage({ projectId = null }: { projectId?: string | null }) {
  const read = useRead("home", () => loadHome(), (model) => model.as_of || null);
  const projects = (read.data?.projects ?? []).map((project) => ({ id: project.id, name: project.name }));
  // The list names every registered project, so a name that is not in it does not exist.
  const unknown = projectId !== null && read.data !== null && !projects.some((project) => project.id === projectId);
  return (
    <AppShell
      page="Home"
      section={null}
      projectId={projectId}
      projectName={
        projectId ? (projects.find((project) => project.id === projectId)?.name ?? projectId) : "All projects"
      }
      namePending={false}
      projects={projects}
    >
      {unknown ? (
        <ErrorState
          title={`Unknown project ${projectId}.`}
          message="This page does not show another project's data."
        />
      ) : (
        <HomeView
          phase={read.phase}
          model={onlyProject(read.data, projectId)}
          error={read.error}
          onRetry={read.retry}
        />
      )}
    </AppShell>
  );
}

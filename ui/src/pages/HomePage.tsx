import { useState } from "preact/hooks";
import { decideLesson, grantMaster, loadHome, loadLessons } from "../api/client";
import type { AttentionItem, HomeModel, LessonDecision, LoadPhase, ProjectSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { AppShell } from "../components/AppShell";
import {
  FirstRun,
  homeSentence,
  NoIndex,
  NotStarted,
  StuckList,
  WaitingRow,
  waitingItems,
} from "../components/HomeRows";
import { LessonsDone } from "../components/LessonsDone";
import { MasterDid } from "../components/MasterDid";
import { MasterPermissions } from "../components/MasterPermission";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatTime, projectHref } from "../format";
import { PageHeader } from "../components/PageHeader";
import "../styles/home.css";
import "../styles/lessons.css";

export type HomeLessonDone = LessonDecision & { project: string };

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

/** Only the rows of one project, when the address names one. */
export function onlyProject(model: HomeModel | null, projectId: string | null): HomeModel | null {
  if (!model || !projectId) return model;
  const own = model.projects.find((project) => project.id === projectId);
  return {
    ...model,
    attention: model.attention?.filter((item) => item.project === projectId) ?? null,
    in_progress: model.in_progress.filter((item) => item.project === projectId),
    stuck: (model.stuck ?? []).filter((item) => item.project === projectId),
    not_started: (model.not_started ?? []).filter((item) => item.project === projectId),
    projects: model.projects.filter((project) => project.id === projectId),
    // The totals are across every project; a project's Home shows its own row.
    coordination:
      model.coordination && own
        ? {
            agents_active: own.agents_active,
            tickets_open: own.tickets_open ?? null,
            threads_open: own.threads_open ?? null,
          }
        : null,
  };
}

export function HomeView({
  phase,
  model,
  error,
  onRetry,
  now = Date.now(),
  masterDid,
  lessonsBusy = false,
  lessonsFailed = null,
  showLessonProject = false,
  onUndoLesson,
}: {
  phase: LoadPhase;
  model: HomeModel | null;
  error: string | null;
  onRetry: () => void;
  /** The clock the waiting times count from; tests pass one. */
  now?: number;
  masterDid?: HomeLessonDone[];
  lessonsBusy?: boolean;
  lessonsFailed?: string | null;
  showLessonProject?: boolean;
  onUndoLesson?: (item: HomeLessonDone) => void;
}) {
  const projects = model?.projects ?? [];
  const [showAll, setShowAll] = useState(false);
  const hidden = projects.reduce((sum, project) => sum + (project.agents_hidden ?? 0), 0);
  const waiting = model ? waitingItems(model) : [];
  const nameOf = (id: string) => projects.find((project) => project.id === id)?.name ?? id;
  const firstRun =
    model !== null &&
    projects.length > 0 &&
    model.attention?.length === 0 &&
    model.in_progress.length === 0 &&
    // An unreadable project is unknown, not new.
    projects.every((project) => project.readable !== false && project.has_master === false && !project.open_tasks);
  return (
    <>
      <PageHeader title="Home" tone={model?.attention?.length ? "decide" : "calm"} {...homeSentence(model, now, firstRun)} />
      {phase === "loading" && !model ? <LoadingState label="Loading projects…" /> : null}
      {phase === "error" ? (
        <ErrorState
          title="Could not load what waits for you. Nothing you decided was lost."
          message={error}
          asOf={model?.as_of ? formatTime(model.as_of) : null}
          onRetry={onRetry}
        />
      ) : null}
      {model ? (
        <div class="stack">
          {firstRun ? <FirstRun /> : null}
          {firstRun ? null : (
            <section aria-labelledby="attention-heading" class="home-block">
              <h2 id="attention-heading">Waits for you{model.attention ? ` (${waiting.length})` : ""}</h2>
              <p class="home-note">Oldest first. Read and decide opens the page where you decide.</p>
              {projects
                .filter((project) => project.readable === false)
                .map((project) => (
                  <p key={`unreadable-${project.id}`}>
                    Project {project.name} could not be read, its decisions are missing here.{" "}
                    {project.unreadable_step || "Reload in a moment. If it stays, the daemon log says why."}
                  </p>
                ))}
              {model.attention === null ? (
                <p>The waiting decisions could not be loaded.</p>
              ) : waiting.length === 0 ? (
                projects.some((project) => project.readable === false) ? null : <p>Nothing needs you right now.</p>
              ) : (
                <ul class="home-list">
                  {/* The server's order: what you can decide now first, then what waits on others, oldest first in each. */}
                  {waiting.map((item, index) => (
                    <WaitingRow
                      key={item.id}
                      item={item}
                      project={nameOf(item.project)}
                      first={index === 0}
                      now={now}
                      extra={
                        item.kind === "permission" && item.agent_id ? (
                          <AllowButton item={item} onDone={onRetry} />
                        ) : null
                      }
                    />
                  ))}
                </ul>
              )}
            </section>
          )}
          <MasterPermissions projects={projects} onDone={onRetry} />
          <MasterDid projects={projects} onDone={onRetry} />
          {lessonsFailed ? <p role="alert">Not changed: {lessonsFailed}</p> : null}
          {masterDid && masterDid.some((row) => row.by !== "human") ? (
            <LessonsDone
              title="Master did"
              done={masterDid
                .filter((row) => row.by !== "human")
                .map((row) =>
                  showLessonProject ? { ...row, title: `${nameOf(row.project)} · ${row.title || "A lesson"}` } : row,
                )}
              busy={lessonsBusy}
              onUndo={(actionId) => {
                const item = masterDid.find((row) => row.id === actionId);
                if (item) onUndoLesson?.(item);
              }}
            />
          ) : null}
          <StuckList items={model.stuck ?? []} projects={projects} now={now} />
          <NotStarted items={model.not_started ?? []} projects={projects} />
          <NoIndex projects={projects} />
          <details class="home-fold">
            <summary>Projects and daemon</summary>
            <div class="stack">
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
                <table class="data-table" aria-label="Registered projects">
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
          </details>
        </div>
      ) : null}
    </>
  );
}

export async function loadMasterDid(projectIds: string[]): Promise<HomeLessonDone[]> {
  const pages = await Promise.all(
    projectIds.map(async (id) => {
      try {
        const page = await loadLessons(id);
        return page.done.filter((row) => row.by !== "human").map((row) => ({ ...row, project: id }));
      } catch {
        return [];
      }
    }),
  );
  return pages.flat();
}

export function HomePage({ projectId = null }: { projectId?: string | null }) {
  const read = useRead("home", () => loadHome(), (model) => model.as_of || null);
  const projects = (read.data?.projects ?? []).map((project) => ({ id: project.id, name: project.name }));
  const lessonIds = (projectId ? projects.filter((project) => project.id === projectId) : projects).map(
    (project) => project.id,
  );
  const lessons = useRead(`home-lessons:${lessonIds.join(",")}`, () =>
    lessonIds.length ? loadMasterDid(lessonIds) : Promise.resolve([]),
  );
  const [lessonsBusy, setLessonsBusy] = useState(false);
  const [lessonsFailed, setLessonsFailed] = useState<string | null>(null);
  // The list names every registered project, so a name that is not in it does not exist.
  const unknown = projectId !== null && read.data !== null && !projects.some((project) => project.id === projectId);

  async function undoLesson(item: HomeLessonDone) {
    setLessonsBusy(true);
    setLessonsFailed(null);
    try {
      await decideLesson(item.project, "undo", { action_id: item.id, reason: "Undone on the dashboard." });
    } catch (err) {
      setLessonsFailed(err instanceof Error ? err.message : "Request failed");
    }
    setLessonsBusy(false);
    lessons.retry();
  }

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
        <PageHeader
          title="Unknown project"
          sentence={`Unknown project ${projectId}. This page does not show another project's data.`}
        />
      ) : (
        <HomeView
          phase={read.phase}
          model={onlyProject(read.data, projectId)}
          error={read.error}
          onRetry={read.retry}
          masterDid={lessons.error ? [] : (lessons.data ?? [])}
          lessonsBusy={lessonsBusy}
          lessonsFailed={lessonsFailed}
          showLessonProject={projectId === null}
          onUndoLesson={undoLesson}
        />
      )}
    </AppShell>
  );
}

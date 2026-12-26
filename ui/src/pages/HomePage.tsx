import { useState } from "preact/hooks";
import { decideLesson, grantMaster, loadHome, loadLessons } from "../api/client";
import type { AttentionItem, HomeModel, LessonDecision, LoadPhase, ProjectSummary } from "../api/types";
import { useRead } from "../api/useRead";
import { AppShell } from "../components/AppShell";
import {
  FirstRun,
  homeSentence,
  NotForYou,
  NotStarted,
  StuckList,
  WaitingRow,
  waitingItems,
} from "../components/HomeRows";
import { LessonsDone } from "../components/LessonsDone";
import { MasterDid } from "../components/MasterDid";
import { MasterPermissions } from "../components/MasterPermission";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatTime } from "../format";
import { PageHeader } from "../components/PageHeader";
import "../styles/home.css";
import "../styles/lessons.css";

export type HomeLessonDone = LessonDecision & { project: string };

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
    not_for_you: (model.not_for_you ?? []).filter((item) => item.project === projectId),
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
  const waiting = model ? waitingItems(model) : [];
  const unreadable = projects.filter((project) => project.readable === false);
  const lessons = (masterDid ?? []).filter((row) => row.by !== "human");
  const did = lessons.length + projects.reduce((sum, project) => sum + (project.master_did?.length ?? 0), 0);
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
      <PageHeader title="Home" tone={waiting.length ? "decide" : "calm"} {...homeSentence(model, now, firstRun)} />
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
          {firstRun || (model.attention !== null && waiting.length === 0 && unreadable.length === 0) ? null : (
            <section aria-labelledby="attention-heading" class="home-block">
              <h2 id="attention-heading">Waits for you{model.attention ? ` (${waiting.length})` : ""}</h2>
              <p class="home-note">Oldest first. Read and decide opens the page where you decide.</p>
              {unreadable.map((project) => (
                <p key={`unreadable-${project.id}`}>
                  Project {project.name} could not be read, its decisions are missing here.{" "}
                  {project.unreadable_step || "Reload in a moment. If it stays, the daemon log says why."}
                </p>
              ))}
              {model.attention === null ? (
                <p>The waiting decisions could not be loaded.</p>
              ) : (
                <ul class="home-list">
                  {/* The server's order: oldest first. */}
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
          <NotForYou items={model.not_for_you ?? []} projects={projects} now={now} />
          <MasterPermissions projects={projects} onDone={onRetry} />
          {lessonsFailed ? <p role="alert">Not changed: {lessonsFailed}</p> : null}
          {did === 0 ? null : (
            <details class="home-fold">
              <summary>
                Master did: {did} {did === 1 ? "thing" : "things"} in the last 7 days
              </summary>
              <div class="stack">
                <MasterDid projects={projects} onDone={onRetry} />
                {lessons.length ? (
                  <LessonsDone
                    title="Lessons"
                    done={lessons.map((row) =>
                      showLessonProject ? { ...row, title: `${nameOf(row.project)} · ${row.title || "A lesson"}` } : row,
                    )}
                    busy={lessonsBusy}
                    onUndo={(actionId) => {
                      const item = lessons.find((row) => row.id === actionId);
                      if (item) onUndoLesson?.(item);
                    }}
                  />
                ) : null}
              </div>
            </details>
          )}
          <StuckList items={model.stuck ?? []} projects={projects} now={now} />
          <NotStarted items={model.not_started ?? []} projects={projects} />
          {projects.length === 0 ? (
            <EmptyState title="No projects yet. Add a repository to start.">
              <p>Run agentplane init in a repository, then open that project from the header.</p>
            </EmptyState>
          ) : null}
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

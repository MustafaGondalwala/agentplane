import { LocationProvider, useLocation } from "preact-iso";
import { loadProject, loadProjects, SIGNED_OUT } from "./api/client";
import { useRead } from "./api/useRead";
import { AppShell } from "./components/AppShell";
import { PageHeader } from "./components/PageHeader";
import { ErrorState } from "./components/states";
import { GatesPage } from "./pages/GatesPage";
import { HealthPage } from "./pages/HealthPage";
import { HomePage } from "./pages/HomePage";
import { JoinPage } from "./pages/JoinPage";
import { KnowledgePage } from "./pages/KnowledgePage";
import { ListenersPage } from "./pages/ListenersPage";
import { SearchPage } from "./pages/SearchPage";
import { TaskPage } from "./pages/TaskPage";
import { TalkPage, ThreadPage } from "./pages/TalkPage";
import { TasksPage } from "./pages/TasksPage";
import { TicketPage } from "./pages/TicketsPage";
import { ProjectProvider } from "./project-context";

export const PAGE_TITLES: Record<string, string> = {
  gates: "Gate centre",
  tasks: "Tasks",
  talk: "Messages",
  tickets: "Problems",
  knowledge: "Lessons",
  search: "Search",
  health: "Health",
  listeners: "Listeners",
  join: "Join",
};

function NotFound() {
  return (
    <AppShell
      page="Not found"
      section={null}
      projectId={null}
      projectName="All projects"
      namePending={false}
      projects={[]}
    >
      <PageHeader title="Page not found" sentence="That address is not part of this dashboard." />
    </AppShell>
  );
}

function ProjectSection({ section, detail }: { section: string; detail: string }) {
  if (section === "gates") return <GatesPage />;
  if (section === "tasks" && detail) return <TaskPage taskId={detail} />;
  if (section === "tasks") return <TasksPage />;
  if (section === "talk" && detail) return <ThreadPage threadId={detail} />;
  if (section === "talk") return <TalkPage />;
  if (section === "tickets" && detail) return <TicketPage ticketId={detail} />;
  if (section === "tickets") return <TasksPage tab="problems" />;
  if (section === "knowledge") return <KnowledgePage />;
  if (section === "search") return <SearchPage />;
  if (section === "health") return <HealthPage />;
  if (section === "listeners") return <ListenersPage />;
  if (section === "join") return <JoinPage />;
  return (
    <>
      <PageHeader title="Page not found" sentence="That address is not part of this dashboard." />
    </>
  );
}

function ProjectFrame({
  projectId,
  section,
  detail,
}: {
  projectId: string;
  section: string;
  detail: string;
}) {
  const project = useRead(`project:${projectId}`, () => loadProject(projectId));
  const list = useRead("project-list", () => loadProjects());
  const unknown = project.phase === "error" && (project.status === 404 || project.errorCode === "not_found");
  // With no answer at all the pages would only repeat the error. Signed out keeps them: their header draws the box.
  const down = project.phase === "error" && !project.data && project.error !== SIGNED_OUT;
  const page = PAGE_TITLES[section] ?? "Not found";
  return (
    <AppShell
      page={page}
      section={PAGE_TITLES[section] ? section : null}
      projectId={projectId}
      projectName={project.data?.name ?? projectId}
      namePending={project.phase === "loading"}
      projects={(list.data ?? []).map((item) => ({ id: item.id, name: item.name }))}
    >
      {unknown ? (
        <PageHeader
          title="Unknown project"
          sentence={`Unknown project ${projectId}. This page does not show another project's data.`}
        />
      ) : (
        <ProjectProvider id={projectId} name={project.data?.name ?? projectId}>
          {down ? (
            <ErrorState
              title="Could not load the project."
              message={project.error}
              onRetry={() => {
                project.retry();
                list.retry();
              }}
            />
          ) : (
            <>
              {project.phase === "error" ? (
                <ErrorState
                  title="Could not load the project name."
                  message={project.error}
                  onRetry={project.retry}
                />
              ) : null}
              <ProjectSection section={section} detail={detail} />
            </>
          )}
        </ProjectProvider>
      )}
    </AppShell>
  );
}

function Dashboard() {
  const { path } = useLocation();
  const pathname = path.split("?")[0] || "/";
  const match = /^\/p\/([^/]+)(?:\/([^/]+)(?:\/([^/]+))?)?\/?$/.exec(pathname);

  if (!match) {
    if (pathname === "/") return <HomePage />;
    return <NotFound />;
  }
  const projectId = decodeURIComponent(match[1] ?? "");
  const section = match[2] ? decodeURIComponent(match[2]) : "";
  const detail = match[3] ? decodeURIComponent(match[3]) : "";
  if (!section) return <HomePage projectId={projectId} />;
  return <ProjectFrame projectId={projectId} section={section} detail={detail} />;
}

export function App() {
  return (
    <LocationProvider>
      <Dashboard />
    </LocationProvider>
  );
}

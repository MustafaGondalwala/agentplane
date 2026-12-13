import { useEffect, useRef } from "preact/hooks";
import { LocationProvider, useLocation } from "preact-iso";
import { loadProject, loadProjects } from "./api/client";
import { useRead } from "./api/useRead";
import { AppShell } from "./components/AppShell";
import { ErrorState, LoadingState } from "./components/states";
import { BoardPage } from "./pages/BoardPage";
import { GatesPage } from "./pages/GatesPage";
import { HealthPage } from "./pages/HealthPage";
import { HomePage } from "./pages/HomePage";
import { JoinPage } from "./pages/JoinPage";
import { KnowledgePage } from "./pages/KnowledgePage";
import { ListenersPage } from "./pages/ListenersPage";
import { SearchPage } from "./pages/SearchPage";
import { TaskPage } from "./pages/TaskPage";
import { TalkPage, ThreadPage } from "./pages/TalkPage";
import { TicketPage, TicketsPage } from "./pages/TicketsPage";
import { ProjectProvider } from "./project-context";

export const PAGE_TITLES: Record<string, string> = {
  gates: "Gate centre",
  tasks: "Board",
  talk: "Talk",
  tickets: "Tickets",
  knowledge: "Knowledge",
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
      <h1 class="page-title">Page not found</h1>
      <p>That address is not part of the v0.1 dashboard.</p>
    </AppShell>
  );
}

function ProjectSection({ section, detail }: { section: string; detail: string }) {
  if (section === "gates") return <GatesPage />;
  if (section === "tasks" && detail) return <TaskPage taskId={detail} />;
  if (section === "tasks") return <BoardPage />;
  if (section === "talk" && detail) return <ThreadPage threadId={detail} />;
  if (section === "talk") return <TalkPage />;
  if (section === "tickets" && detail) return <TicketPage ticketId={detail} />;
  if (section === "tickets") return <TicketsPage />;
  if (section === "knowledge") return <KnowledgePage />;
  if (section === "search") return <SearchPage />;
  if (section === "health") return <HealthPage />;
  if (section === "listeners") return <ListenersPage />;
  if (section === "join") return <JoinPage />;
  return (
    <>
      <h1 class="page-title">Page not found</h1>
      <p>That address is not part of the v0.1 dashboard.</p>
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
        <ErrorState
          title={`Unknown project ${projectId}.`}
          message="This page does not show another project's data."
        />
      ) : (
        <ProjectProvider id={projectId} name={project.data?.name ?? projectId}>
          {project.phase === "error" ? (
            <ErrorState
              title="Could not load the project name."
              message={project.error}
              onRetry={project.retry}
            />
          ) : null}
          <ProjectSection section={section} detail={detail} />
        </ProjectProvider>
      )}
    </AppShell>
  );
}

function Dashboard() {
  const { path, route } = useLocation();
  const pathname = path.split("?")[0] || "/";
  const routeRef = useRef(route);
  routeRef.current = route;
  const match = /^\/p\/([^/]+)(?:\/([^/]+)(?:\/([^/]+))?)?\/?$/.exec(pathname);

  useEffect(() => {
    const bare = /^\/p\/([^/]+)\/?$/.exec(pathname);
    const projectId = bare?.[1];
    if (!projectId) return;
    routeRef.current(`/p/${encodeURIComponent(decodeURIComponent(projectId))}/gates`, true);
  }, [pathname]);

  if (!match) {
    if (pathname === "/") return <HomePage />;
    return <NotFound />;
  }
  const projectId = decodeURIComponent(match[1] ?? "");
  const section = match[2] ? decodeURIComponent(match[2]) : "";
  const detail = match[3] ? decodeURIComponent(match[3]) : "";
  if (!section) return <LoadingState label="Opening the gate centre…" />;
  return <ProjectFrame projectId={projectId} section={section} detail={detail} />;
}

export function App() {
  return (
    <LocationProvider>
      <Dashboard />
    </LocationProvider>
  );
}

import type { ComponentChildren } from "preact";
import { useEffect, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
import { subscribeConnection } from "../api/useRead";
import { formatTime, projectHref } from "../format";
import { ConnectionIndicator, type ConnectionState } from "./ConnectionIndicator";

const NAV = [
  ["gates", "Gate centre"],
  ["tasks", "Board"],
  ["talk", "Talk"],
  ["tickets", "Tickets"],
  ["knowledge", "Knowledge"],
  ["health", "Health"],
  ["listeners", "Listeners"],
  ["join", "Join"],
] as const;

export function AppShell({
  page,
  section,
  projectId,
  projectName,
  namePending,
  projects,
  children,
}: {
  page: string;
  section: string | null;
  projectId: string | null;
  projectName: string;
  namePending: boolean;
  projects: Array<{ id: string; name: string }>;
  children: ComponentChildren;
}) {
  const { route } = useLocation();
  const [connection, setConnection] = useState<ConnectionState>("connected");
  const [lastSeen, setLastSeen] = useState<string | null>(null);
  document.title = projectId ? `${page} · ${projectName} · agentplane` : `${page} · agentplane`;

  useEffect(() => {
    return subscribeConnection((state, asOf) => {
      setConnection(state === "offline" ? "offline" : "connected");
      if (asOf) setLastSeen(formatTime(asOf));
    });
  }, []);

  const options = projects.filter((project) => project.id !== projectId);
  const shownName = namePending ? "Loading project name…" : projectId ? projectName : "All projects";

  return (
    <>
      <header class="shell-header">
        <div class="shell-header-inner">
          <a class="shell-brand" href="/">
            agentplane
          </a>
          <p class="shell-project">
            <span>Project</span>
            <strong class="shell-project-name">{shownName}</strong>
            {projectId ? <span class="mono shell-project-id">{projectId}</span> : null}
          </p>
          <label class="shell-switch">
            <span class="muted">Switch</span>
            <select
              aria-label="Switch project"
              value={projectId ?? ""}
              onChange={(event) => {
                const next = event.currentTarget.value;
                if (!next) {
                  route("/");
                  return;
                }
                route(projectHref(next, section ?? "gates"));
              }}
            >
              <option value="">All projects</option>
              {projectId ? <option value={projectId}>{projectName}</option> : null}
              {options.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          <ConnectionIndicator
            state={connection}
            {...(lastSeen ? { lastSeen } : {})}
          />
          {projectId ? (
            <a
              class={section === "search" ? "shell-header-link is-current" : "shell-header-link"}
              href={projectHref(projectId, "search")}
              {...(section === "search" ? { "aria-current": "page" as const } : {})}
            >
              Search
            </a>
          ) : null}
        </div>
      </header>
      <div class="shell-layout">
        {projectId ? (
          <nav class="shell-side" aria-label="Project">
            {NAV.map(([id, label]) => (
              <a
                key={id}
                class={section === id ? "shell-nav-link is-current" : "shell-nav-link"}
                href={projectHref(projectId, id)}
                {...(section === id ? { "aria-current": "page" as const } : {})}
              >
                {label}
              </a>
            ))}
          </nav>
        ) : null}
        <main class="shell-main">{children}</main>
      </div>
    </>
  );
}

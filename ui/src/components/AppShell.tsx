import type { ComponentChildren } from "preact";
import { useCallback, useEffect, useState } from "preact/hooks";
import { useLocation } from "preact-iso";
import { loadHome } from "../api/client";
import type { HomeModel } from "../api/types";
import { noteSignedInAgain, noteSignedOut, readAgain, subscribeConnection } from "../api/useRead";
import { formatTime, projectHref } from "../format";
import { ConnectionIndicator, type ConnectionState } from "./ConnectionIndicator";
import { waitingItems } from "./HomeRows";
import { Icon, type IconName } from "./Icon";
import { SignedOutContext } from "./states";

function scopedHome(model: HomeModel | null, projectId: string | null): HomeModel | null {
  if (!model || !projectId) return model;
  return {
    ...model,
    attention: model.attention?.filter((item) => item.project === projectId) ?? null,
    stuck: (model.stuck ?? []).filter((item) => item.project === projectId),
    not_started: (model.not_started ?? []).filter((item) => item.project === projectId),
  };
}

/** The five pages of the menu. A page with more than one section shows them as tabs. */
const NAV: ReadonlyArray<{
  id: IconName;
  label: string;
  tabs: ReadonlyArray<readonly [section: string, label: string]>;
}> = [
  { id: "home", label: "Home", tabs: [["", "Home"]] },
  { id: "tasks", label: "Tasks", tabs: [["tasks", "Tasks"], ["tickets", "Problems"]] },
  { id: "agents", label: "Agents", tabs: [["agents", "Agents"]] },
  { id: "lessons", label: "Lessons", tabs: [["knowledge", "Lessons"]] },
  { id: "messages", label: "Messages", tabs: [["messages", "Messages"]] },
];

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
  // When the shell's own read last worked: what the page shows after the session ends is from then.
  // Another read may succeed without any answer, so it says nothing about that.
  const [answeredAt, setAnsweredAt] = useState<string | null>(null);
  // One entry per failed read that is on screen now, so the box leaves with the last of them.
  const [reports, setReports] = useState<ReadonlyArray<{ asOf: string | null }>>([]);
  const report = useCallback((asOf: string | null) => {
    const entry = { asOf };
    setReports((current) => [...current, entry]);
    return () => setReports((current) => current.filter((item) => item !== entry));
  }, []);
  // The first read to be refused pauses the others, so a page may show its data and report nothing.
  const signedOut =
    reports.length || connection === "signed_out"
      ? { asOf: reports.find((item) => item.asOf)?.asOf ?? answeredAt }
      : null;
  const [waiting, setWaiting] = useState(0);
  const baseTitle = projectId ? `${page} · ${projectName} · agentplane` : `${page} · agentplane`;
  document.title = waiting > 0 ? `(${waiting}) ${baseTitle}` : baseTitle;

  useEffect(() => {
    return subscribeConnection((state, asOf) => {
      setConnection(state);
      if (asOf) setLastSeen(formatTime(asOf));
    });
  }, []);

  useEffect(() => {
    let cancelled = false;
    const read = () => {
      loadHome()
        .then((model) => {
          if (cancelled) return;
          noteSignedInAgain();
          setAnsweredAt(formatTime(new Date().toISOString()));
          const scoped = scopedHome(model, projectId);
          setWaiting(scoped ? waitingItems(scoped).length : 0);
        })
        .catch((err: unknown) => {
          // Keep the last count: a failed read must not flash the number away.
          if (!cancelled) noteSignedOut(err, null);
        });
    };
    read();
    const stop = readAgain(read);
    return () => {
      cancelled = true;
      stop();
    };
  }, [projectId]);

  const options = projects.filter((project) => project.id !== projectId);
  const shownName = namePending ? "Loading project name…" : projectId ? projectName : "All projects";

  // With no project chosen, the other pages open for the first one; the header then names it.
  const target = projectId ?? projects[0]?.id ?? null;
  const active =
    section === null && page === "Home"
      ? NAV[0]
      : NAV.find((item) => section !== null && item.tabs.some(([id]) => id === section));

  return (
    <>
      <header class="shell-header">
        <div class="shell-header-inner">
          <a class="shell-brand" href="/">
            agentplane
          </a>
          <label class="shell-switch">
            <span class="muted">Project:</span>
            <strong class="shell-project-name">{shownName}</strong>
            {projectId && projectId !== shownName ? <span class="mono shell-project-id">{projectId}</span> : null}
            <Icon name="chevron" />
            <select
              aria-label="Switch project"
              value={projectId ?? ""}
              onChange={(event) => {
                const next = event.currentTarget.value;
                if (!next) {
                  route("/");
                  return;
                }
                route(projectHref(next, section ?? ""));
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
        </div>
      </header>
      <div class="shell-layout">
        <nav class="shell-side" aria-label="Pages">
          {NAV.map((item) => {
            const current = item === active;
            const first = item.tabs[0]?.[0] ?? "";
            const href =
              item.id === "home"
                ? projectId
                  ? projectHref(projectId, "")
                  : "/"
                : target
                  ? projectHref(target, first)
                  : null;
            const count = item.id === "home" && waiting > 0 ? waiting : 0;
            const inner = (
              <>
                <Icon name={item.id} />
                {item.label}
                {count ? <span class="muted">{count}</span> : null}
              </>
            );
            const homeLabel = count ? `Home, ${count} waiting` : undefined;
            return href ? (
              <a
                key={item.id}
                class={current ? "shell-nav-link is-current" : "shell-nav-link"}
                href={href}
                {...(current ? { "aria-current": "page" as const } : {})}
                {...(homeLabel ? { "aria-label": homeLabel } : {})}
              >
                {inner}
              </a>
            ) : (
              <span key={item.id} class="shell-nav-link is-off">
                {inner}
              </span>
            );
          })}
        </nav>
        <main class="shell-main">
          {projectId && active && active.tabs.length > 1 ? (
            <nav class="tabs" aria-label={active.label}>
              {active.tabs.map(([id, label]) => (
                <a
                  key={id}
                  class={section === id ? "tab is-current" : "tab"}
                  href={projectHref(projectId, id)}
                  {...(section === id ? { "aria-current": "page" as const } : {})}
                >
                  {label}
                </a>
              ))}
            </nav>
          ) : null}
          <SignedOutContext.Provider value={{ signedOut, report }}>{children}</SignedOutContext.Provider>
        </main>
      </div>
    </>
  );
}

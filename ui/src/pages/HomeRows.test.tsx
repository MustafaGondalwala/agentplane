import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeHome } from "../api/normalize";
import { HomeView, onlyProject } from "./HomePage";

const NOW = Date.parse("2026-12-24T12:00:00Z");
const ago = (days: number) => new Date(NOW - days * 86_400_000).toISOString();

function show(body: Record<string, unknown>): HTMLElement {
  const container = document.body.appendChild(document.createElement("div"));
  const model = normalizeHome(body, null);
  render(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} now={NOW} />, container);
  return container;
}

const gate = (id: string, days: number, more: Record<string, unknown>) => ({
  id,
  project: "demo",
  kind: "gate",
  severity: "warn",
  title: `Plan to approve: ${id}`,
  since: ago(days),
  link: `/p/demo/tasks/${id}`,
  ...more,
});

const projects = [{ id: "demo", name: "Demo", open_tasks: 3, has_master: true }];

describe("Home rows", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("lists what the master did with lessons, and hides what you did", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <HomeView
        phase="ready"
        model={normalizeHome({ projects, attention: [] }, null)}
        error={null}
        onRetry={() => {}}
        now={NOW}
        masterDid={[
          {
            id: "act_m",
            action: "keep",
            rule: "useful",
            reason: "It stops a known mistake.",
            by: "boss",
            at: "",
            title: "Kept by the master",
            undone: false,
            project: "demo",
          },
          {
            id: "act_h",
            action: "drop",
            rule: "outdated",
            reason: "Old.",
            by: "human",
            at: "",
            title: "Dropped by you",
            undone: false,
            project: "demo",
          },
        ]}
      />,
      container,
    );
    expect(container.textContent).toContain("Master did");
    expect(container.textContent).toContain("Kept by the master");
    expect(container.textContent).toContain("Kept by boss");
    expect(container.textContent).not.toContain("Dropped by you");
    expect(container.textContent).not.toContain("by you");
  });

  it("shows an undo error above the Master did block", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <HomeView
        phase="ready"
        model={normalizeHome({ projects, attention: [] }, null)}
        error={null}
        onRetry={() => {}}
        now={NOW}
        masterDid={[
          {
            id: "act_m",
            action: "keep",
            rule: "useful",
            reason: "It stops a known mistake.",
            by: "boss",
            at: "",
            title: "Kept by the master",
            undone: false,
            project: "demo",
          },
        ]}
        lessonsFailed="too late"
      />,
      container,
    );
    expect(container.textContent).toContain("Not changed: too late");
  });

  it("hides the Master did block when the master did nothing", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <HomeView
        phase="ready"
        model={normalizeHome({ projects, attention: [] }, null)}
        error={null}
        onRetry={() => {}}
        now={NOW}
        masterDid={[]}
      />,
      container,
    );
    expect(container.textContent).not.toContain("Master did");
    expect(container.textContent).not.toContain("Nothing in the last seven days.");
  });

  it("names the project on each Master did row when Home shows every project", () => {
    const container = document.body.appendChild(document.createElement("div"));
    render(
      <HomeView
        phase="ready"
        model={normalizeHome({ projects, attention: [] }, null)}
        error={null}
        onRetry={() => {}}
        now={NOW}
        showLessonProject
        masterDid={[
          {
            id: "act_m",
            action: "keep",
            rule: "useful",
            reason: "It stops a known mistake.",
            by: "boss",
            at: "",
            title: "Kept by the master",
            undone: false,
            project: "demo",
          },
        ]}
      />,
      container,
    );
    expect(container.textContent).toContain("Demo · Kept by the master");
  });

  it("says one sentence first, then each row with its project, what, who, age and size", () => {
    const view = show({
      projects,
      attention: [
        gate("Old one", 4, { task_title: "Old one", what: "plan", from: "dev-1", size: "Big" }),
        gate("New one", 1, { task_title: "New one", what: "result", from: "dev-2", held: true }),
      ],
      stuck: [{ id: "s", project: "demo", title: "Quiet", why: "In work by dev-3", since: ago(5), link: "/p/demo/tasks/s" }],
      not_started: [{ id: "f", project: "demo", title: "Free", link: "/p/demo/tasks/f" }],
    });

    expect(view.querySelector(".page-sentence")!.textContent).toBe(
      "2 decisions wait for you; the oldest has waited 4 days.",
    );
    expect(view.querySelector(".page-hint")!.textContent).toBe(
      "1 task is stuck and 1 has not started. Start with the oldest decision below.",
    );
    const [first, second] = [...view.querySelectorAll("[aria-labelledby=attention-heading] li")];
    expect(first!.textContent).toBe("DemoBigPlan: Old onefrom dev-1 · waiting 4 daysRead and decide");
    expect(second!.textContent).toBe("DemoResult: New onefrom dev-2 · waiting 1 day · not ready yetRead and decide");
    expect(view.querySelectorAll(".home-action--first")).toHaveLength(1);
    expect(first!.querySelector(".home-action--first")).not.toBeNull();
    expect(view.querySelector("[aria-labelledby=stuck-heading] li")!.textContent).toBe(
      "DemoQuietIn work by dev-3 · no change for 5 days",
    );
    expect(view.textContent).toContain("Not started (1): no owner yet");
  });

  it("does not list a task twice when it is already under Not started", () => {
    const alert = { id: "task:demo:f", project: "demo", kind: "alert", title: "Task without an owner: Free", link: "/p/demo/tasks/f" };
    const view = show({
      projects,
      attention: [alert],
      not_started: [{ id: "f", project: "demo", title: "Free", link: "/p/demo/tasks/f" }],
    });

    expect(view.textContent).toContain("Nothing waits for you.");
    expect(view.textContent).not.toContain("Task without an owner");
  });

  it("tells a new project how to start", () => {
    const view = show({ projects: [{ id: "demo", name: "Demo", open_tasks: null, has_master: false }], attention: [] });

    expect(view.textContent).toContain("Nothing has started yet.");
    expect(view.querySelector("code")!.textContent).toBe("agentplane join --role master");
    expect(view.querySelector("[aria-labelledby=attention-heading]")).toBeNull();
  });

  it("says the limit of the master permission only while it is on", () => {
    const project = (level: string) => [{ ...projects[0], master_permission: level }];
    const on = show({ projects: project("approve"), attention: [] });
    const off = show({ projects: project("off"), attention: [] });

    expect(on.querySelector(".home-limit")!.textContent).toContain("could switch this on without you");
    expect(on.querySelector("details .home-limit")).toBeNull();
    expect(off.querySelector(".home-limit")).toBeNull();
  });

  it("names the projects with no search index in one sentence", () => {
    const view = show({
      projects: [
        { ...projects[0], indexed: false },
        { id: "two", name: "Two", open_tasks: 1, has_master: true, indexed: true },
      ],
      attention: [],
    });

    expect(view.querySelector(".home-index")!.textContent).toBe(
      "No search index yet for Demo: run agentplane index in its folder, so agents find code faster.",
    );
  });

  it("keeps a project Home to its own lists and counts", () => {
    const row = (project: string) => ({ id: project, project, title: project, why: "quiet", since: ago(5), link: `/p/${project}` });
    const model = normalizeHome(
      {
        projects: [
          { id: "demo", name: "Demo", agents_active: 1, tickets_open: 2, threads_open: 3 },
          { id: "two", name: "Two", agents_active: 5, tickets_open: 6, threads_open: 7 },
        ],
        coordination: { agents_active: 6, tickets_open: 8, threads_open: 10 },
        stuck: [row("demo"), row("two")],
        not_started: [row("demo"), row("two")],
      },
      null,
    );

    const own = onlyProject(model, "demo")!;

    expect(own.stuck!.map((item) => item.project)).toEqual(["demo"]);
    expect(own.not_started!.map((item) => item.project)).toEqual(["demo"]);
    expect(own.coordination).toEqual({ agents_active: 1, tickets_open: 2, threads_open: 3 });
  });

  it("still shows the rows of a daemon that sends no new fields", () => {
    const view = show({ projects: [{ id: "demo", name: "Demo" }], attention: [gate("Plain", 2, {})] });

    expect(view.querySelector("[aria-labelledby=attention-heading] li")!.textContent).toBe(
      "DemoPlan to approve: Plainwaiting 2 daysRead and decide",
    );
    expect(view.textContent).not.toContain("Nothing has started yet.");
  });
});

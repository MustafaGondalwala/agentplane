import { render } from "preact";
import { afterEach, describe, expect, it } from "vitest";
import { normalizeHome } from "../api/normalize";
import { HomeView } from "./HomePage";

function mount(node: preact.VNode): HTMLElement {
  const el = document.createElement("div");
  document.body.appendChild(el);
  render(node, el);
  return el;
}

afterEach(() => {
  document.body.innerHTML = "";
});

// The body the API sends from GET /v1/projects (src/agentplane/api/routes.py).
const apiBody = {
  projects: [
    {
      id: "demo",
      name: "Demo",
      repo_path: "/work/demo",
      state_dir: "/work/demo/.agentplane",
      db_path: "/work/demo/.agentplane/plane.db",
      open_tasks: 2,
      pending_gates: 1,
      agents_active: 1,
      agents_total: 2,
      listeners_up: 1,
      listeners_total: 2,
      last_activity_at: "2026-12-06T10:00:00Z",
    },
  ],
  project: null,
  attention: [
    {
      id: "gate_plan",
      project: "demo",
      kind: "gate",
      severity: "warn",
      title: "plan_approval waits for you: Plan the next thing",
      since: "2026-12-06T10:00:00Z",
      link: "/p/demo/gates",
    },
  ],
  in_progress: [
    {
      id: "task_build",
      project: "demo",
      title: "Build the thing",
      link: "/p/demo/tasks/task_build",
    },
  ],
  coordination: { agents_active: 1, tickets_open: 0, threads_open: 0 },
  as_of: "2026-12-06T10:00:00Z",
};

describe("Home with the API's overview", () => {
  it("shows the waiting gate and the task in progress, each with a link", () => {
    const model = normalizeHome(apiBody, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    const links = [...el.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(links).toContain("/p/demo/gates");
    expect(links).toContain("/p/demo/tasks/task_build");
    expect(el.textContent).toContain("In progress (1)");
    expect(el.textContent).toContain("Build the thing");
  });

  it("shows the counts as numbers, not dashes, when the data exists", () => {
    const model = normalizeHome(apiBody, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    const cell = (label: string) =>
      el.querySelector(`td[data-label="${label}"]`)?.textContent ?? "";
    expect(cell("Open tasks")).toBe("2");
    expect(cell("Gates")).toBe("1");
    expect(cell("Agents")).toBe("1/2");
    expect(cell("Listeners")).toBe("1 up / 2");
  });

  it("uses plain words, not the developer texts the ticket names", () => {
    const model = normalizeHome(apiBody, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    expect(el.textContent).not.toContain("No attention list was returned");
    expect(el.textContent).not.toContain("were not included");
    expect(el.textContent).toContain("Coordination");
    expect(el.textContent).toContain("Agents active 1");
  });

  it("says plainly when nothing is in progress", () => {
    const model = normalizeHome({ ...apiBody, in_progress: [] }, null);
    const el = mount(<HomeView phase="ready" model={model} error={null} onRetry={() => {}} />);

    expect(el.textContent).toContain("No task is in progress.");
  });
});
